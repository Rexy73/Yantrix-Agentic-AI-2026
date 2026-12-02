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


def run_query(sql: str, limit: int = 500) -> pd.DataFrame:
    sql = validate_sql(sql)
    con = connect()
    try:
        return pd.read_sql_query(sql, con).head(limit)
    finally:
        con.close()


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
- status "clarify": the request is too vague to answer (e.g. 'show me the bad ones'). Put one specific question in message.
- status "insufficient": the data needed does not exist in the schema (e.g. placements, hostel, salaries). Say what is missing in message. Never invent data.
Rules: attendance % = 100.0*classes_attended/total_classes (aggregate with SUM when grouping). Join via student_id / course_id.
Do not assume maximum marks or pass marks; if a threshold is not given by the user, state the one you used in the plan.
Use readable aliases, round decimals to 2, include names (not only IDs) in results, ORDER BY meaningfully, LIMIT 100 for row lists.
Use earlier conversation turns to resolve follow-ups like 'and for MCA?' or 'show only those'."""

ANSWER_SYSTEM = """You write the final answer for a university administrator. Use ONLY the rows provided; never add facts, names, or numbers not in them.
Be concise: a direct answer first, then 2-4 key insights (comparisons, extremes, patterns). If rows are empty, say no matching records exist.
If a threshold or assumption was used, mention it. Plain text with light markdown."""


def _history_text(history):
    return "\n".join(f"Q: {h['q']}\nSQL: {h.get('sql') or '-'}" for h in history[-4:]) or "(none)"


def run_agent(question: str, history: list):
    """Generator: yields {'stage','detail'} events, then a final {'stage':'done','result':{...}}."""
    trace = []
    def ev(stage, detail=""):
        trace.append((stage, detail))
        return {"stage": stage, "detail": detail}

    yield ev("Understanding request", question)
    schema = get_schema()
    yield ev("Reading database schema", f"{schema.count('TABLE ')} tables, relationships via student_id and course_id")

    feedback, sql, plan = "", "", []
    df = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        yield ev("Planning" if attempt == 1 else f"Re-planning (attempt {attempt})", feedback or "Choosing tables and operations")
        try:
            raw = llm(PLAN_SYSTEM, f"SCHEMA:\n{schema}\n\nCONVERSATION:\n{_history_text(history)}\n\nQUESTION: {question}\n{feedback}", json_mode=True)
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
            yield ev("Executed query", f"{len(df)} rows, {len(df.columns)} columns")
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
        ans = llm(ANSWER_SYSTEM, f"QUESTION: {question}\nSQL: {sql}\nROWS ({len(df)} total, first 40 shown):\n{df.head(40).to_csv(index=False)}")
    except Exception as e:
        ans = f"Query succeeded ({len(df)} rows) but the summary failed: {e}"
    yield {"stage": "done", "result": {"status": "ok", "answer": ans, "sql": sql, "df": df, "plan": plan, "trace": trace}}
