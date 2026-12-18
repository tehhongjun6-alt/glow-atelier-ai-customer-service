# Glow Atelier · AI Customer Service Agent

English | [中文](README.zh-CN.md)

[![Tests](https://github.com/tehhongjun6-alt/glow-atelier-ai-customer-service/actions/workflows/tests.yml/badge.svg)](https://github.com/tehhongjun6-alt/glow-atelier-ai-customer-service/actions/workflows/tests.yml)

An AI customer service agent for **Glow Atelier 光研美学**, a beauty salon in Petaling Jaya (SS2), Malaysia.
It answers questions about treatments, prices and opening hours, books / reschedules / cancels appointments,
and hands complaints, allergies and refunds over to store staff — on **web chat, email and Telegram**.

| | |
|---|---|
| 🛠️ **8 tools** | The AI decides which tool to call (function calling) |
| 🔍 **Hybrid RAG** | Vector + keyword search merged with RRF — Hit@5 = 1.00 on both question sets |
| ✅ **52 / 54** | AI scenario runs passed (96%) |
| 📨 **3 channels** | Web chat, Gmail auto-reply and a Telegram bot share one agent |

---

## Contents

- [What it does](#what-it-does)
- [Channels in action](#channels-in-action)
- [How it works](#how-it-works)
- [Evaluation](#evaluation)
- [Design decisions](#design-decisions)
- [Tech stack](#tech-stack)
- [Run it locally](#run-it-locally)
- [Known limitations](#known-limitations)

---

## What it does

| Problem | What the agent does |
|---|---|
| Customers wait for staff to answer simple questions | Answers instantly from the company handbook and shows which section it used |
| Booking needs a phone call | Checks free slots, books, reschedules and cancels by itself |
| A wrong booking is costly | Every change needs the customer to type 「确认」 (confirm); reschedule and cancel also need an email code |
| Staff need to see bookings | Each booking is saved to the database, added to Google Calendar, and a confirmation email is sent |
| Some cases need a human | Complaints, allergies, refunds and "I want a person" open a ticket, and staff get a Telegram notice at once |
| Customers use different apps | The same agent serves web chat, email and Telegram |

A staff dashboard (login required) shows the booking calendar and the handoff desk, and switches the email and Telegram channels on or off.

---

## Channels in action

### Telegram — question to confirmed booking

The customer asks about acne treatments, then books. The agent asks for the missing details, shows a summary,
and only books after the customer types 「确认」.

<p>
  <img src="docs/screenshots/telegram-1.webp" width="49%" alt="Telegram: treatment question and booking request">
  <img src="docs/screenshots/telegram-2.webp" width="49%" alt="Telegram: booking summary, confirmation and booking code">
</p>

### Booking → Google Calendar + confirmation email

The confirmed booking appears in the store's Google Calendar, and the customer receives a fixed-template confirmation email.

<p>
  <img src="docs/screenshots/google-calendar.png" width="49%" alt="Booking added to Google Calendar">
  <img src="docs/screenshots/confirmation-email.png" width="49%" alt="Booking confirmation email">
</p>

### Reschedule — 「确认」 + email verification code

Rescheduling and cancelling change a booking that already exists, so besides typing 「确认」 the customer must enter a 6-digit code sent to the booking's email.
A wrong code tells the customer how many tries are left; only the correct code reschedules the booking and sends a confirmation email.

<img src="docs/screenshots/reschedule-telegram.png" width="80%" alt="Telegram: reschedule request, 「确认」, one wrong code, then rescheduled">

<p>
  <img src="docs/screenshots/otp-email.png" width="49%" alt="6-digit verification code email">
  <img src="docs/screenshots/reschedule-email.png" width="49%" alt="Reschedule confirmation email">
</p>

### Email auto-reply

A customer emails the company inbox asking which treatments are unsafe during pregnancy. The agent replies in the same thread,
using only what the handbook says.

<img src="docs/screenshots/email-auto-reply.png" width="80%" alt="Email auto-reply about pregnancy-safe treatments">

### Handoff desk

When the AI must not handle a case itself (here: redness and itching after a facial), it opens a ticket with a summary and the full conversation.
Staff accept it and mark it resolved; status can only move forward.

<img src="docs/screenshots/handoff-desk.png" width="80%" alt="Staff handoff desk with ticket details">

---

## How it works

```mermaid
flowchart LR
    C([Customer]) --> W[Web chat]
    C --> E[Gmail]
    C --> T[Telegram bot]
    W & E & T --> A["Agent<br/>DeepSeek + function calling"]
    A --> G{{"ActionGate<br/>「确认」 + email code"}}
    A --> R[(Knowledge base<br/>Supabase pgvector + PGroonga)]
    G --> DB[(Supabase<br/>bookings / handoffs)]
    G --> CAL[Google Calendar]
    G --> M[Confirmation email]
    A --> H[Handoff ticket] --> N[Telegram notice to staff]
```

### Function calling — 8 tools

| Tool | What it does |
|---|---|
| `search_knowledge_base` | Searches the company handbook |
| `check_availability` | Lists free time slots |
| `request_booking` | Stages a new booking |
| `find_bookings` | Finds a customer's bookings |
| `request_cancel` | Stages a cancellation |
| `request_reschedule` | Stages a reschedule |
| `request_human_handoff` | Opens a ticket for store staff |
| `confirm_action` | Runs a staged action after the customer confirms |

Anything that changes data is split into two steps: `request_*` only **stages** the action, and `confirm_action`
runs it only after the customer types 「确认」 in a **later** message. A staged action expires after 10 minutes.

### RAG — hybrid search

- The handbook is split into **69 chunks** (one per `##` heading) and embedded with Gemini (`gemini-embedding-001`, 768 dimensions).
- Each question runs **vector search** (meaning) and **keyword search** (PGroonga, exact words) inside Supabase,
  and the two rankings are merged with **Reciprocal Rank Fusion**.
- The agent gets the top 5 chunks and cites the sections it used.

### Database — Supabase

Everything lives in three Postgres tables: `documents` (the handbook chunks and their vectors),
`bookings` and `handoffs`. Row-level security is on with no public policies, so only the backend can read or write them.

<img src="docs/screenshots/supabase-database.png" width="80%" alt="Supabase table editor showing the documents table with handbook chunks and embeddings">

### Guardrails

- **Two-step confirmation** for every booking change, plus a 6-digit **email code** (10 minutes, 5 tries) for cancel and reschedule.
- **Code checks on the AI's answer**: if it says "I've passed this to staff", a ticket must really exist; ticket codes must be real.
- **Prompt injection**: even if a message tricks the AI, it cannot change a booking without the customer typing 「确认」 (and the email code); injection cases are part of the agent evals.
- **Privacy**: finding a booking needs both phone and email, results are partly masked, and Telegram notices to staff mask phone numbers and emails.
- **Rate limits**: 8 messages per minute and 60 per day per person, 300 per day for the whole site.
- **Email-bombing protection**: at most 5 system emails per address per day.
- **Email safety**: replies only to new mail sent to the company inbox; skips no-reply senders, auto-replies, newsletters and its own mail; stays silent once a thread has an open ticket.

### Observability

Every conversation, tool call and token count is traced in **Langfuse**, grouped by session and tagged by channel.
Each trace shows every model call and tool call as a tree, with the tool arguments, results, time and tokens.

<img src="docs/screenshots/langfuse-trace.png" width="100%" alt="Langfuse trace of a Telegram reschedule: model calls, tool calls, arguments and token counts">

---

## Evaluation

### Retrieval (`evals/run_rag.py`)

Scores only how well search finds the right chunk — no chat model involved.
Questions are split into **dev** (may be tuned against) and **holdout** (never tuned against).

| Question set | Method | Hit@1 | Hit@3 | Hit@5 | MRR |
|---|---|---|---|---|---|
| Basic (25 answerable) | vector | 0.96 | 1.00 | 1.00 | 0.98 |
| Basic (25 answerable) | hybrid | 0.92 | 1.00 | 1.00 | 0.96 |
| Hard (25 answerable) | vector | 0.84 | 0.96 | 1.00 | 0.90 |
| Hard (25 answerable) | **hybrid** | **0.92** | **1.00** | **1.00** | **0.95** |

On hard questions, hybrid search lifts Hit@1 from 0.84 to 0.92.

### Agent scenarios (`evals/agent_run_eval.py`)

The real agent (real AI + real knowledge base) chats turn by turn like a customer, inside a fake world
(fake database, calendar and email, fixed clock). Results are checked **by code**, not by an AI judge.

**37 scenarios, 54 runs: 52 / 54 passed (96%).**

Categories: booking, reschedule / cancel, handoff, trick questions, prompt injection (chat and email), privacy, booking safety, email format.

### Tests and CI

**33 offline tests** (fake world, no network, no cost) cover the confirmation gate, ticket status rules, email filters,
rate limits and the Telegram bot. GitHub Actions runs `pytest` and `tsc --noEmit` on every push and pull request.

---

## Design decisions

| Decision | Why |
|---|---|
| Customer must type 「确认」, not "ok" | "ok" is ambiguous; a booking should never happen because the AI guessed yes |
| Staging and confirming are separate tool calls in separate turns | The AI cannot stage and confirm in the same reply, so the customer always sees the summary first |
| Hybrid search instead of vector only | Vector search misses exact names and prices; keyword search misses paraphrases. Together they score best on hard questions |
| Dates come from a table built by code | The AI miscounted "next Monday"; now code gives it the next 14 dates |
| Fixed email templates for confirmations | Confirmations must be exact and consistent, which templates guarantee and AI text does not |
| Evals checked by code, not by an AI judge | An AI judge can be wrong too; code checks are repeatable |
| Email and Telegram are off by default | They only run after staff switch them on, so a restart never starts replying by surprise |

---

## Tech stack

| Area | Tools |
|---|---|
| AI | DeepSeek (chat, function calling) · Gemini `gemini-embedding-001` (embeddings) |
| Backend | Python · FastAPI · Server-Sent Events streaming |
| Frontend | React · TypeScript · Vite |
| Data | Supabase (Postgres, pgvector, PGroonga, Auth) |
| Integrations | Google Calendar API · Gmail API · Telegram Bot API |
| Quality | pytest · GitHub Actions · Langfuse |

---

## Run it locally

**Requirements:** Python 3.14, Node.js 24, a Supabase project, and API keys for DeepSeek and Gemini.

```bash
# Backend
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt        # Windows
.venv/Scripts/python.exe -X utf8 -m uvicorn api:app --port 8020 --reload

# Frontend (another terminal)
cd frontend
npm ci
npm run dev                                          # http://localhost:5190
```

Create a `.env` file in the project folder:

| Setting | Needed for |
|---|---|
| `DEEPSEEK_API_KEY` | Chat model (optional: `DEEPSEEK_BASE_URL`, `DEEPSEEK_MODEL`) |
| `GEMINI_API_KEY` | Embeddings |
| `SUPABASE_URL`, `SUPABASE_SECRET_KEY` | Database and staff login |
| `GOOGLE_CALENDAR_ID`, `GMAIL_COMPANY_ADDRESS` | Calendar and email (OAuth files go in `secrets/`) |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Ticket notices to staff (optional) |
| `TELEGRAM_SUPPORT_BOT_TOKEN` | Telegram support bot (optional) |
| `CHAT_LIMIT_PER_MINUTE`, `CHAT_LIMIT_PER_DAY`, `CHAT_LIMIT_GLOBAL_PER_DAY`, `TRUST_PROXY` | Rate limits (optional) |

Google sign-in (first time only): `.venv/Scripts/python.exe -m integrations.google_auth`

```bash
.venv/Scripts/python.exe -X utf8 -m pytest                       # offline tests
.venv/Scripts/python.exe -X utf8 -m evals.run_rag               # retrieval eval
.venv/Scripts/python.exe -X utf8 -m evals.agent_run_eval             # agent scenarios (uses DeepSeek credit)
```

---

## Known limitations

- Conversation memory and rate-limit counters live in memory, so they reset when the backend restarts.
- Telegram messages are handled one at a time.
- Runs locally; not deployed yet.
