import hashlib, hmac, secrets, sqlite3
from pathlib import Path
import pandas as pd
import plotly.express as px
import streamlit as st
from agent import run_agent, run_query, strip_limit

st.set_page_config(page_title="Campus Intelligence", page_icon="🎓", layout="wide")
PAL = ["#2F3E9E", "#C98A00", "#1B8A7A", "#B23A5A", "#6B7A8F"]
st.markdown("""<style>
.block-container{padding-top:2rem;max-width:1300px}
h1,h2,h3{letter-spacing:-.01em}
[data-testid="stMetric"]{background:#fff;border:1px solid #D5DCE4;border-left:4px solid #2F3E9E;padding:14px 16px;border-radius:6px}
[data-testid="stSidebar"]{border-right:1px solid #D5DCE4}
.step{padding:4px 0;border-bottom:1px dashed #D5DCE4;font-size:.9rem}
</style>""", unsafe_allow_html=True)

# ---------- auth (local users.db, salted PBKDF2; separate from the university DB) ----------
USERS = Path(__file__).parent / "users.db"
def _udb():
    c = sqlite3.connect(USERS)
    c.execute("create table if not exists users(username text primary key, salt text, pwd text)")
    return c
def _hash(pw, salt): return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 120_000).hex()
def signup(u, pw):
    if len(u) < 3 or len(pw) < 6: return "Username needs 3+ characters and password 6+."
    salt = secrets.token_hex(16)
    try:
        with _udb() as c: c.execute("insert into users values(?,?,?)", (u, salt, _hash(pw, salt)))
    except sqlite3.IntegrityError: return "That username is taken."
def login(u, pw):
    r = _udb().execute("select salt,pwd from users where username=?", (u,)).fetchone()
    return bool(r) and hmac.compare_digest(r[1], _hash(pw, r[0]))

def auth_page():
    st.title("Campus Intelligence")
    st.caption("Ask questions about students, courses, attendance, marks and fees in plain English.")
    _, mid, _ = st.columns([1, 1.2, 1])
    with mid:
        t1, t2 = st.tabs(["Log in", "Sign up"])
        with t1:
            u = st.text_input("Username", key="lu"); p = st.text_input("Password", type="password", key="lp")
            if st.button("Log in", type="primary", width='stretch'):
                if login(u, p): st.session_state.user = u; st.rerun()
                else: st.error("Wrong username or password.")
        with t2:
            u = st.text_input("Choose a username", key="su"); p = st.text_input("Choose a password", type="password", key="sp")
            if st.button("Create account", width='stretch'):
                err = signup(u, p)
                if err: st.error(err)
                else: st.session_state.user = u; st.rerun()

# ---------- charts ----------
def auto_chart(df: pd.DataFrame):
    if df is None or len(df) < 2 or len(df) > 200: return None
    num = df.select_dtypes("number").columns.tolist()
    cat = [c for c in df.columns if c not in num]
    if cat and num:
        x, y = cat[0], num[0]
        if any(k in x.lower() for k in ("year", "date", "month")):
            return px.line(df, x=x, y=num[:3], markers=True, color_discrete_sequence=PAL)
        share = any(k in y.lower() for k in ("count", "total", "students", "number", "records")) and not any(k in y.lower() for k in ("avg", "average", "mean", "pct", "percent", "marks", "score"))
        if len(df) <= 6 and len(num) == 1 and share:
            return px.pie(df, names=x, values=y, hole=.45, color_discrete_sequence=PAL)
        if len(df) <= 40:
            return px.bar(df, x=x, y=(num[:3] if len(num) > 1 else y), barmode="group", text_auto=True, color_discrete_sequence=PAL)
    if len(num) >= 2: return px.scatter(df, x=num[0], y=num[1], color_discrete_sequence=PAL)
    if len(num) == 1: return px.histogram(df, x=num[0], color_discrete_sequence=PAL)

def style(fig):
    fig.update_layout(margin=dict(l=10, r=10, t=40, b=10), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", legend_title_text="")
    return fig

# ---------- dashboard ----------
@st.cache_data(ttl=300)
def q(sql): return run_query(sql)

def dashboard():
    st.header("Dashboard")
    st.caption("Every figure below is queried live from the university database.")
    k = q("""select (select count(*) from students) s, (select count(*) from courses) c,
        (select round(100.0*sum(classes_attended)/sum(total_classes),1) from attendance) att,
        (select round(100.0*sum(amount_paid)/sum(total_fees),1) from fee_payments) fee,
        (select count(*) from (select student_id from attendance group by student_id having 100.0*sum(classes_attended)/sum(total_classes)<75)) low,
        (select count(*) from fee_payments where payment_status<>'Paid') due""").iloc[0]
    a = st.columns(5)
    a[0].metric("Students", int(k.s)); a[1].metric("Courses", int(k.c)); a[2].metric("Avg attendance", f"{k.att}%")
    a[3].metric("Fees collected", f"{k.fee}%"); a[4].metric("Below 75% attendance", int(k.low), help="Students whose overall attendance is under 75%")
    c1, c2 = st.columns(2)
    d = q("select department, count(*) students from students group by department")
    c1.plotly_chart(style(px.bar(d, x="department", y="students", title="Students by department", color_discrete_sequence=PAL)), width='stretch')
    f = q("select payment_status status, count(*) students from fee_payments group by payment_status")
    c2.plotly_chart(style(px.pie(f, names="status", values="students", hole=.5, title="Fee payment status", color_discrete_sequence=PAL)), width='stretch')
    c3, c4 = st.columns(2)
    m = q("""select c.course_name course, round(avg(a.exam_marks),2) avg_exam, round(avg(a.internal_marks),2) avg_internal
             from assessments a join courses c using(course_id) group by c.course_name order by avg_exam desc""")
    c3.plotly_chart(style(px.bar(m, x="course", y=["avg_exam", "avg_internal"], barmode="group", title="Average marks by course", color_discrete_sequence=PAL)), width='stretch')
    t = q("""select c.course_name course, round(100.0*sum(t.classes_attended)/sum(t.total_classes),1) attendance_pct
             from attendance t join courses c using(course_id) group by c.course_name order by attendance_pct""")
    c4.plotly_chart(style(px.bar(t, x="attendance_pct", y="course", orientation="h", title="Attendance % by course", color_discrete_sequence=PAL[2:])), width='stretch')

# ---------- workspace ----------
def render(item, key):
    st.markdown(item["answer"])
    df = item.get("df")
    if df is not None and not df.empty:
        fig = auto_chart(df)
        if fig: st.plotly_chart(style(fig), width='stretch', key=f"ch{key}")
        tot = item.get("total")
        full = st.session_state.get(f"full{key}")
        shown = df if full is None else full
        label = f"Results table (first {len(df)} of {tot} matching rows)" if tot and tot > len(df) and full is None else f"Results table ({len(shown)} rows)"
        with st.expander(label): st.dataframe(shown, width='stretch')
        if tot and tot > len(df) and full is None and item.get("sql"):
            if st.button(f"Show all {tot} rows", key=f"more{key}"):
                st.session_state[f"full{key}"] = run_query(strip_limit(item["sql"]), 5000)
                st.rerun()
    if item.get("sql"):
        with st.expander("View generated SQL"): st.code(item["sql"], language="sql")
    with st.expander("Agent activity"):
        for s, d in item["trace"]: st.markdown(f"<div class='step'><b>{s}</b><br><span style='color:#5b6b7b'>{d}</span></div>", unsafe_allow_html=True)

EXAMPLES = ["Which students have attendance below 75% and fees not fully paid?",
            "Compare average exam marks across departments",
            "Which course has the lowest attendance?",
            "Top 10 students by total marks in Machine Learning",
            "How many students have paid their fees in full, by department?",
            "Which students have the lowest exam marks?"]

def workspace():
    st.header("Ask the agent")
    hist = st.session_state.setdefault("history", [])
    with st.expander("Suggested questions", expanded=not hist):
        cols = st.columns(2)
        for i, e in enumerate(EXAMPLES):
            cols[i % 2].button(e, key=f"ex{i}", width='stretch', on_click=lambda e=e: st.session_state.update(pending=e))
    for i, h in enumerate(hist):
        with st.chat_message("user"): st.write(h["q"])
        with st.chat_message("assistant"): render(h, i)
    question = st.chat_input("Ask about students, courses, attendance, marks or fees") or st.session_state.pop("pending", None)
    if question:
        with st.chat_message("user"): st.write(question)
        with st.chat_message("assistant"):
            box = st.status("Agent working...", expanded=True)
            result = None
            for e in run_agent(question, hist):
                if e["stage"] == "done": result = e["result"]
                else: box.markdown(f"**{e['stage']}**  \n{e['detail'][:300]}")
            box.update(label="Done" if result["status"] == "ok" else "Needs attention", state="complete" if result["status"] == "ok" else "error", expanded=False)
            render(result, len(hist))
        hist.append({"q": question, **result})

def history_page():
    st.header("Query history")
    hist = st.session_state.get("history", [])
    if not hist: st.info("No questions yet. Ask something in the workspace and it will appear here."); return
    for i, h in reversed(list(enumerate(hist))):
        with st.expander(f"{i+1}. {h['q']}"):
            st.markdown(h["answer"])
            if h.get("sql"): st.code(h["sql"], language="sql")
            if h.get("df") is not None: st.dataframe(h["df"], width='stretch')

# ---------- router ----------
if "user" not in st.session_state:
    auth_page(); st.stop()
with st.sidebar:
    st.subheader("Campus Intelligence")
    page = st.radio("Go to", ["Dashboard", "Ask the agent", "Query history"], label_visibility="collapsed")
    st.caption(f"Signed in as {st.session_state.user}")
    if st.button("Log out"): st.session_state.clear(); st.rerun()
{"Dashboard": dashboard, "Ask the agent": workspace, "Query history": history_page}[page]()
