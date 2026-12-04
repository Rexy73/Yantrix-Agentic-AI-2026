# Campus Intelligence: The Autonomous University Intelligence System
# Alliance University - Department of Computer Application's WinterSprint '26 - Agentic AI - App Building Contest
# Contest Results : Champions(1st Prize)
**Yantrix 2026 | Agentic AI Challenge | Alliance University, Bangalore**
**Team: nEW_devs** (Reyen Lourdes, Mohammed Arsh, Mohammed Afnan A)

**Live app:** https://yantrix-agentic-ai-2026-university-intelligence.streamlit.app

Campus Intelligence lets anyone question a university database in plain English. It is not a chatbot that
answers from memory. It is an agent that investigates the data: it reads the schema, plans, writes SQL,
runs it, checks the result, corrects itself when something fails, and explains the answer using only the rows
it actually retrieved. Users never write SQL, and every query the agent runs is visible.

---

## The problem

University data is spread across several linked tables (students, courses, attendance, marks, fees).
Answering a real question, such as *"Which students have attendance below 75% and fees not fully paid?"*,
needs joins, filters and aggregations across three tables. That puts insight out of reach for most staff, and
fixed reports cannot answer the next question someone thinks of.

## Our solution

An autonomous agent on top of the supplied SQLite database, wrapped in a complete application: login,
live dashboard, natural-language workspace with follow-up questions, visible agent activity, automatic charts,
query inspection and session history.

---

## Features

| Area | What it does |
|---|---|
| **Dashboard** | KPIs (students, courses, average attendance, fees collected, students below 75% attendance) and charts: students by department, fee payment status, average marks by course, attendance by course. Every figure is queried live from the database. |
| **Ask the agent** | Natural-language workspace. Structured answers with key insights, an automatically chosen chart, a results table and suggested questions. |
| **Follow-up context** | Short follow-ups such as *"Show only MCA"* are rewritten into complete standalone questions using the conversation. Replies to the agent's own clarifying questions are handled too. |
| **Agent activity** | Shows each stage of a run: understanding, schema reading, follow-up resolution, planning, SQL generation, execution, validation, self-correction, answer writing. |
| **Query inspection** | "View generated SQL" and a full results table for every answer, plus "Show all N rows" when a result was cut short. |
| **Query history** | Every question, answer, SQL and result from the session. |
| **Login / sign-up** | Simple account system with salted PBKDF2 password hashing. |
| **Responsive design** | Consistent theme and layout; usable on different screen sizes. |

---

## How the agent works

```
Question
   |
   v
1. Understand       read the question and recent conversation
2. Read schema      tables, columns, relationships, valid category values
3. Resolve context  rewrite follow-ups into a standalone question
4. Plan             choose tables, joins and operations
5. Generate SQL     one read-only SELECT
6. Execute          run it on a read-only connection
7. Validate         error or empty result? re-plan with the error as feedback (up to 3 attempts)
8. Answer           summarise using only returned rows and exact statistics
```

**Reliability behaviours**

- **Vague request** (for example *"Show me the bad ones"*): the agent asks one specific clarifying question.
- **Reasonable default available** (for example *"lowest exam marks"*): it answers with a stated assumption
  (10 rows, all records overall) instead of asking.
- **Data not in the database** (for example *"placement packages"*): it says what is missing and invents nothing.
- **Honest counts:** the true number of matching rows is computed separately, so a capped list is never presented as the total.
- **Grounded insights:** minimums, maximums, averages and breakdowns are computed over all rows with pandas and given to the model,
  so the written summary is not based on a sample.

---

## Architecture

```
 Browser
    |
    v
 app.py  (Streamlit UI: login, dashboard, workspace, history, charts)
    |
    v
 agent.py  (schema reader, planner, SQL guard, executor, validator, answer writer)
    |                         \
    v                          v
 SQLite (read-only)        Gemini API (plans, writes SQL, summarises rows)
```

The model never touches the database directly. The agent validates every query first.

## Safety and security

- SQLite is opened with `mode=ro`, so writes are impossible at the database level.
- Only a **single `SELECT`** (or `WITH ... SELECT`) is allowed. Multiple statements and
  `INSERT / UPDATE / DELETE / DROP / ALTER / CREATE / PRAGMA / ATTACH` and similar keywords are rejected.
- The API key lives in Streamlit secrets or environment variables and is **never committed**
  (`.streamlit/secrets.toml` is gitignored).
- User accounts are stored in a separate `users.db`, never in the university database.
- No hardcoded answers: every result comes from a live query.

---

## The database

Supplied SQLite database `university_intelligence.db`, six linked tables:

| Table | Rows | Contents |
|---|---|---|
| `students` | 250 | student id, name, department, semester, email, admission year |
| `courses` | 9 | course id and name, faculty, department |
| `enrollments` | 750 | which student takes which course, by academic year |
| `attendance` | 750 | classes attended vs total classes, per student and course |
| `assessments` | 750 | internal marks, exam marks and assignment score |
| `fee_payments` | 250 | total fees, amount paid, balance, due date, payment status |

Tables join through `student_id` and `course_id`. Departments: BCA, BSc Data Science, MCA.

## Example questions

- Which students have attendance below 75% and fees not fully paid?
- Compare average exam marks across departments
- Which course has the lowest attendance?
- Top 10 students by total marks in Machine Learning
- How many students have paid their fees in full, by department?
- *(follow-up)* Show only MCA
- *(unsupported, handled gracefully)* What are the placement packages?

---

## Tech stack

Python, Streamlit, Plotly, pandas, SQLite, Google Gemini API (`google-genai`). The agent loop is custom Python
(no heavy framework), which keeps every step transparent.

## Project structure

```
app.py                         Streamlit interface (login, dashboard, workspace, history)
agent.py                       Agent: schema, planning, SQL guard, execution, validation, answers
university_intelligence.db     Supplied database (used read-only)
requirements.txt               Python dependencies
.streamlit/config.toml         Theme
.streamlit/secrets.toml.example  Template for the API key (copy to secrets.toml)
.gitignore                     Keeps secrets and user accounts out of the repo
```

---

## Run locally

1. Install dependencies: `pip install -r requirements.txt`
2. Create a free API key at https://aistudio.google.com ("Create API key").
3. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and fill it in:
   ```toml
   GEMINI_API_KEY = "your-key"
   GEMINI_MODEL = "gemini-3.5-flash-lite"
   ```
   Set `GEMINI_MODEL` to a current Gemini Flash model name from AI Studio. Older model names may be retired.
4. Start the app: `streamlit run app.py`
5. Sign up with any username and password, then open **Ask the agent**.

## Deploy (Streamlit Community Cloud)

1. Push this folder to a public GitHub repository (the database is included; the secrets file is not).
2. On https://share.streamlit.io choose **Create app**, select the repository, branch `main`, main file `app.py`.
3. Under **Advanced settings > Secrets** paste the same two lines as above and deploy.

---

## Limitations and future scope

- Answers depend on the language model: unusual phrasings may need rewording. Every query is shown so results can be checked.
- The free Gemini tier is rate-limited; heavy use may slow responses.
- Accounts on the hosted app live in a local file and may reset when the app restarts.
- Marks have no stated maximum in the data, so the agent does not assume pass marks unless the user gives a threshold.

Future work: role-based access for staff and faculty, exportable reports, alerts for at-risk students and additional data sources.
