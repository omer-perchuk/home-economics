# Home Economics

A WhatsApp bot and web dashboard for tracking a household's income and expenses.
Family members send short Hebrew messages like `סופר 120` ("supermarket 120") to the bot, it parses and categorizes them, and the dashboard shows monthly summaries, reports and trip budgets.

It is a real product in daily use by my family, deployed on AWS with a PostgreSQL database on Neon.

**Live dashboard:** https://main.d11fqx2zyfwk68.amplifyapp.com (login is via a one-time link sent by the bot)

## Features

- **Natural-language entry over WhatsApp.** Free-text Hebrew messages (`שילמתי 80 על וולט`, `משכורת 9000`) are turned into transactions with amount, description, type (income or expense) and category.
- **Layered categorization.** Rule-based keyword matching first, then a per-family *merchant memory* that learns from the user's corrections, and an OpenAI (`gpt-4o-mini`) fallback only for what the first two can't resolve. This keeps most messages fast and free.
- **Conversational flows.** Confirm, edit a field, cancel, pick a category from interactive WhatsApp buttons, and onboarding for new users.
- **Multi-tenant.** Each phone number belongs to a family, and every query is scoped to the family, so families only see their own data.
- **Passwordless login.** The bot sends a single-use magic link (hashed token, 15-minute TTL) that opens a session on the dashboard.
- **Recurring payments.** Standing orders (rent, insurance, subscriptions) are added automatically every month by a scheduled job.
- **Trips and events.** A separate budget per trip, with live spending against the budget, by category.
- **Dashboard and reports.** Monthly balance, category breakdowns, yearly charts and quick text entry from the web.

## Architecture

```
WhatsApp user ──► Meta WhatsApp Cloud API ──► FastAPI webhook (/webhook/whatsapp)
                                                   │
                         parser → rule-based categorizer → merchant memory → OpenAI fallback
                                                   │
Next.js dashboard (static export) ──REST + session token──► FastAPI API ──► PostgreSQL (Neon)
                                                   │
                                       APScheduler: monthly recurring payments
```

| Layer | Tech |
|---|---|
| Backend | Python 3.11, FastAPI, SQLAlchemy 2.0, APScheduler |
| Bot | Meta WhatsApp Cloud API (webhooks, interactive buttons) |
| AI | OpenAI API (`gpt-4o-mini`) for intent detection and categorization fallback |
| Database | PostgreSQL (Neon in production, SQLite for local runs) |
| Frontend | Next.js 15 (static export), React 19, TypeScript, Tailwind CSS 4, Recharts |
| Infrastructure | Docker, AWS App Runner (backend), AWS Amplify (frontend) |

## Project structure

```
app/
  main.py            FastAPI app, CORS, startup (schema + scheduler)
  routes/            whatsapp webhook, dashboard, auth, settings and trips APIs
  services/          parsing, categorization, merchant memory, onboarding, recurring payments, trips, reports
  db/                SQLAlchemy models and session handling
  utils/             token hashing and session auth
frontend/            Next.js dashboard (home, reports, events, guide)
docker/              Dockerfiles and docker-compose
scripts/try_bot.py   chat with the bot locally in the terminal, without WhatsApp
docs/                user guide (Hebrew)
```

## Running locally

**Try the bot in the terminal** (no WhatsApp or database needed; uses local SQLite):

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python scripts/try_bot.py
```

Set `OPENAI_API_KEY` to enable the AI fallback. Without it, the rule-based categorizer and merchant memory still work.

**Run the API and dashboard:**

```bash
cp .env.example .env   # fill in the values you need
uvicorn app.main:app --reload --port 8000

cd frontend
npm install
NEXT_PUBLIC_API_URL=http://localhost:8000 npm run dev
```

Environment variables are documented in [`.env.example`](.env.example).

## User guide

The full guide for using the bot (in Hebrew) is in [docs/USER_GUIDE.he.md](docs/USER_GUIDE.he.md).
