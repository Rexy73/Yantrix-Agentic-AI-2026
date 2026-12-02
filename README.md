# Campus Intelligence: Autonomous University Intelligence Agent (Yantrix 2026)

Natural-language agent over `university_intelligence.db`. It plans, writes SQL, executes it, validates the result,
self-corrects on errors or empty results, and answers only from returned rows.

## Run locally
1. `pip install -r requirements.txt`
2. Get a free key at https://aistudio.google.com (Create API key).
3. Copy `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml` and paste the key. (This file is gitignored: never commit it.)
4. `streamlit run app.py`

## Deploy (Streamlit Community Cloud)
1. Push this folder to a public GitHub repo (the DB file is included, the secrets file is not).
2. Go to share.streamlit.io, New app, pick the repo, main file `app.py`.
3. Advanced settings > Secrets: paste `GEMINI_API_KEY = "your-key"`. Deploy.

## Architecture
`app.py` (UI: login, dashboard, workspace, history) -> `agent.py` (schema reader, planner, SQL guard, executor, validator, answer writer) -> SQLite opened with `mode=ro`.
Safety: single SELECT only, keyword blocklist, read-only connection, key held in secrets.
If Gemini reports an unknown model, set `GEMINI_MODEL` in secrets to a current Gemini Flash model name.
