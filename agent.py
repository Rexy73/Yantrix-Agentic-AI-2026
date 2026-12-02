"""Autonomous University Intelligence Agent: plan -> SQL -> execute -> validate -> answer."""
import json, os, re, sqlite3, time
from functools import lru_cache
from pathlib import Path
import pandas as pd

DB_PATH = Path(__file__).parent / "university_intelligence.db"
MAX_ATTEMPTS = 3
BLOCKED = re.compile(r"\b(insert|update|delete|drop|alter|create|replace|attach|detach|pragma|vacuum|reindex)\b", re.I)


def _secret(name, default=None):
    try:
        import streamlit as st
        if name in st.secrets:
            return st.secrets[name]
    except Exception:
        pass
    return os.environ.get(name, default)


def connect():
    # Read-only at the SQLite level: writes are impossible even if validation were bypassed.
    return sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True, check_same_thread=False)


def validate_sql(sql: str) -> str:
    s = (sql or "").strip().rstrip(";").strip()
    if not s:
        raise ValueError("Empty query.")
    if ";" in s:
        raise ValueError("Only a single statement is allowed.")
    if not re.match(r"^(select|with)\b", s, re.I):
        raise ValueError("Only SELECT queries are allowed.")
    if BLOCKED.search(s):
        raise ValueError("Query contains a non-read-only keyword.")
    return s


def run_query(sql: str, limit: int = 1000) -> pd.DataFrame:
    sql = validate_sql(sql)
    con = connect()
    try:
        return pd.read_sql_query(sql, con).head(limit)
    finally:
        con.close()


def strip_limit(sql: str) -> str:
    return re.sub(r"\s+LIMIT\s+\d+(\s+OFFSET\s+\d+)?\s*$", "", validate_sql(sql), flags=re.I)


def count_rows(sql: str):
    """True number of matching rows, ignoring any LIMIT the model added."""
    try:
        s = strip_limit(sql)
        con = connect()
        try:
            return con.execute(f"SELECT COUNT(*) FROM ({s})").fetchone()[0]
        finally:
            con.close()
    except Exception:
        return None


@lru_cache(maxsize=1)
def get_schema() -> str:
    con = connect()
    out = []
    for (t,) in con.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'").fetchall():
        n = con.execute(f'select count(*) from "{t}"').fetchone()[0]
        lines = [f"TABLE {t} ({n} rows)"]
        for _, col, typ, *_ in con.execute(f'pragma table_info("{t}")').fetchall():
            note = ""
            if typ.upper() == "TEXT":
                vals = [r[0] for r in con.execute(f'select distinct "{col}" from "{t}" limit 13')]
                if len(vals) <= 12 and col not in ("email", "full_name"):
                    note = f"  values: {vals}"
            lines.append(f"  {col} {typ}{note}")
        for r in con.execute(f'pragma foreign_key_list("{t}")').fetchall():
            lines.append(f"  FK {r[3]} -> {r[2]}.{r[4]}")
        out.append("\n".join(lines))
    con.close()
    return "\n\n".join(out)


def llm(system: str, prompt: str, json_mode=False) -> str:
    from google import genai
    from google.genai import types
    key = _secret("GEMINI_API_KEY")
    if not key:
        raise RuntimeError("GEMINI_API_KEY is not set. Add it to .streamlit/secrets.toml.")
    client = genai.Client(api_key=key)
    cfg = types.GenerateContentConfig(
        system_instruction=system, temperature=0.1,
        response_mime_type="application/json" if json_mode else None)
    for i in range(3):
        try:
            return client.models.generate_content(model=_secret("GEMINI_MODEL", "gemini-2.5-flash"), contents=prompt, config=cfg).text
        except Exception as e:
            if i == 2 or not any(k in str(e) for k in ("429", "503", "overloaded", "quota")):
                raise
            time.sleep(4 * (i + 1))


PLAN_SYSTEM = """You are the planning brain of a university data agent. You query a SQLite database through SQL only.
Return ONLY JSON: {"status":"ok"|"clarify"|"insufficient","message":"","plan":["short step",...],"sql":""}
- status "ok": write one read-only SQLite SELECT (or WITH...SELECT) answering the question. Use ONLY tables/columns in the schema.
- status "clarify": ONLY when the request cannot be interpreted at all (e.g. 'show me the bad ones', 'tell me about students'). Put one specific question in message.
  If a reasonable default exists, ANSWER instead and state the assumption in the plan: for lowest/highest/top/bottom with no number use 10; with no course or subject use all records overall.
- status "insufficient": the data needed does not exist in the schema (e.g. placements, hostel, salaries). Say what is missing in message. Never invent data.
Rules: attendance % = 100.0*classes_attended/total_classes (aggregate with SUM when grouping). Join via student_id / course_id.
Do not assume maximum marks or pass marks; if a threshold is not given by the user, state the one you used in the plan.
Use readable aliases, round decimals to 2, include names (not only IDs) in results, ORDER BY meaningfully, Do NOT add a LIMIT unless the user asks for 'top N', 'first N' or similar: return every matching row (the app shows up to 1000).
Use earlier conversation turns to resolve follow-ups like 'and for MCA?' or 'show only those'."""

REWRITE_SYSTEM = """Rewrite the user's LATEST MESSAGE as one complete, standalone question about the university database, using the conversation.
Merge it with the most recent answered question ONLY when it clearly refines or refers back to it: 'show only MCA', 'and for BCA?', 'sort by marks', 'top 5 instead', 'what about those students', 'why is that'.
Keep all earlier conditions unless the user changes them. If the message is already a full question, or is vague with no clear link to the previous result (e.g. 'show me the bad ones'), return it unchanged.
If the last agent turn was a clarifying question, the user's message is the ANSWER to it: combine it with the question that triggered it, and do not merge it with any older question.
Output only the question text, nothing else."""

ANSWER_SYSTEM = """You write the final answer for a university administrator. Use ONLY the rows provided; never add facts, names, or numbers not in them.
Be concise: a direct answer first, then 2-4 key insights (comparisons, extremes, patterns). If rows are empty, say no matching records exist.
The user sees a results table with ALL rows listed under ROWS IN TABLE. You get exact FULL-DATA STATISTICS over those rows plus a sample: use the statistics for minimums, maximums, averages and breakdowns, and never describe them as based on a sample.
Do not say the table shows only the first rows unless ROWS IN TABLE is smaller than TOTAL MATCHING ROWS. Mention the total only when it is larger than 1.
Name at most 8 individuals; for longer lists summarise by department or ranges instead.
If a threshold or assumption was used, mention it. Plain text with light markdown."""


def profile(df: pd.DataFrame) -> str:
    """Exact statistics over ALL rows, so the written insights are not limited to a sample."""
    out = []
    txt = [c for c in df.columns if not pd.api.types.is_numeric_dtype(df[c])]
    label = txt[0] if txt else None
    who = lambda i: f" ({df.loc[i, label]})" if label else ""
    for c in df.select_dtypes("number").columns:
        s = df[c].dropna()
        if not s.empty:
            out.append(f"{c}: min {s.min()}{who(s.idxmin())}, max {s.max()}{who(s.idxmax())}, mean {round(float(s.mean()), 2)}")
    for c in txt:
        if 1 < df[c].nunique() <= 8:
            out.append(f"{c} counts: {df[c].value_counts().to_dict()}")
    return "\n".join(out)


def _history_text(history):
    turns = [h for h in history if h.get("sql") or h.get("status") == "clarify"][-3:]
    return "\n".join(
        f"Q: {h.get('resolved') or h['q']}\n" + (f"SQL: {h['sql']}" if h.get("sql") else f"AGENT ASKED FOR CLARIFICATION: {h.get('answer', '')}")
        for h in turns) or "(none)"


def run_agent(question: str, history: list):
    """Generator: yields {'stage','detail'} events, then a final {'stage':'done','result':{...}}."""
    trace = []
    def ev(stage, detail=""):
        trace.append((stage, detail))
        return {"stage": stage, "detail": detail}

    yield ev("Understanding request", question)
    schema = get_schema()
    yield ev("Reading database schema", f"{schema.count('TABLE ')} tables, relationships via student_id and course_id")

    q_full = question
    if any(h.get("sql") or h.get("status") == "clarify" for h in history):
        try:
            r = llm(REWRITE_SYSTEM, f"CONVERSATION:\n{_history_text(history)}\n\nLATEST MESSAGE: {question}").strip().strip('"')
            if r and len(r) < 500 and r.lower() != question.lower():
                q_full = r
                yield ev("Resolved follow-up using context", f'"{question}"  ->  "{q_full}"')
        except Exception:
            pass

    feedback, sql, plan = "", "", []
    df, total = None, None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        yield ev("Planning" if attempt == 1 else f"Re-planning (attempt {attempt})", feedback or "Choosing tables and operations")
        try:
            raw = llm(PLAN_SYSTEM, f"SCHEMA:\n{schema}\n\nCONVERSATION:\n{_history_text(history)}\n\nQUESTION: {q_full}\n{feedback}", json_mode=True)
            d = json.loads(re.sub(r"^```(?:json)?|```$", "", raw.strip()).strip())
        except Exception as e:
            yield {"stage": "done", "result": {"status": "error", "answer": f"The agent could not reach the AI model: {e}", "sql": sql, "df": None, "plan": plan, "trace": trace}}
            return
        plan = d.get("plan") or plan
        if plan:
            yield ev("Plan ready", " -> ".join(plan))
        if d.get("status") in ("clarify", "insufficient"):
            yield ev("Cannot answer yet" if d["status"] == "clarify" else "Insufficient data", d.get("message", ""))
            yield {"stage": "done", "result": {"status": d["status"], "answer": d.get("message", ""), "sql": "", "df": None, "plan": plan, "trace": trace}}
            return
        sql = d.get("sql", "")
        yield ev("Generated SQL", sql)
        try:
            df = run_query(sql)
            total = count_rows(sql)
            more = f" (showing {len(df)} of {total} matching)" if total and total > len(df) else ""
            yield ev("Executed query", f"{len(df.columns)} columns, {total if total is not None else len(df)} matching rows{more}")
        except Exception as e:
            feedback = f"PREVIOUS SQL FAILED: {sql}\nERROR: {e}\nFix it."
            yield ev("Query error, self-correcting", str(e))
            df = None
            continue
        if df.empty and attempt < MAX_ATTEMPTS:
            feedback = f"PREVIOUS SQL RETURNED 0 ROWS: {sql}\nCheck filter values against the schema's listed values and joins, then retry."
            yield ev("Validation: empty result, re-checking filters", "")
            continue
        yield ev("Validated result", "Rows are real database output" if not df.empty else "Query is valid but nothing matches")
        break

    if df is None:
        yield {"stage": "done", "result": {"status": "error", "answer": "I could not produce a working query after several attempts. Try rephrasing the question.", "sql": sql, "df": None, "plan": plan, "trace": trace}}
        return

    yield ev("Writing answer", "Summarising only what the rows show")
    try:
        ans = llm(ANSWER_SYSTEM, f"QUESTION: {q_full}\nSQL: {sql}\nTOTAL MATCHING ROWS: {total if total is not None else len(df)}\nROWS IN TABLE: {len(df)}\nFULL-DATA STATISTICS:\n{profile(df)}\nSAMPLE ROWS (first 25):\n{df.head(25).to_csv(index=False)}")
    except Exception as e:
        ans = f"Query succeeded ({len(df)} rows) but the summary failed: {e}"
    yield {"stage": "done", "result": {"status": "ok", "answer": ans, "sql": sql, "df": df, "plan": plan, "trace": trace, "total": total, "resolved": q_full}}
