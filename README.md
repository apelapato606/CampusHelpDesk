# Campus Helpdesk Assistant - Multi-Agent System with RAG

Assignment 2, **Problem 1: Campus Helpdesk Assistant.**
Students ask about **attendance, examinations, fees and library rules**. A team of agents retrieves the relevant rules from college
documents, consults a remote **Policy Specialist over A2A**, flags **conflicting circulars**, and holds every reply for **staff approval**.
Only approved replies are emailed (through **n8n**), and receipt is verified in the test inbox over IMAP.

![workflow](docs/workflow_diagram.png)

*(Mermaid source: [docs/workflow.mmd](docs/workflow.mmd))*

## Agent roles

| Agent | Framework | Job |
|---|---|---|
| **Enquiry Agent** | CrewAI (LLM mode) / rule-based (offline mode) | Understands the question, classifies the topic, detects *exceptional* requests (waivers, medical, make-up exams, deferrals). |
| **Policy Specialist** | A2A server in a **separate process** (`:9001`) + CrewAI drafting role | Owns its own RAG index. Returns ranked evidence with section/page, key sentences and detected conflicts. The orchestrator drafts the cited reply from this. |
| **Response Reviewer** | CrewAI (LLM mode) / deterministic (offline) + programmatic `ground_check` | Verifies every bullet has a valid citation and that every figure appears in the cited passage; rewrites over-promises ("will be waived"); re-derives conflicts independently; adds exception disclaimers. |
| **Staff (human)** | Streamlit approval desk | Edits the reply, **rules on each conflict**, approves or rejects. Escalated tickets require a written note. |

### How the requirements are met

| Requirement | Where |
|---|---|
| CrewAI for collaborating agents | `helpdesk/agents.py` - `run_crew_llm()` builds a sequential `Crew` of Enquiry -> Policy Specialist -> Response Reviewer |
| LangGraph routing + shared state | `helpdesk/graph.py` - 8 nodes, conditional edges (retry loop on unsupported claims, route to `escalate_to_staff` / `queue_for_approval`) |
| A2A to a specialist in a separate process | `specialist/server.py` (Agent Card at `/.well-known/agent-card.json`, JSON-RPC `message/send`, `tasks/get`) and `helpdesk/a2a_client.py`. Every exchange is logged to `data/a2a_log.jsonl` |
| n8n triggers, records, and sends email | `n8n/01_enquiry_intake.json` (webhook -> backend -> log outcome) and `n8n/02_approved_delivery.json` (webhook -> SMTP Send Email -> status callback) |
| Verify receipt (not just "send OK") | `helpdesk/emailer.py::check_receipt` - IMAP search of the test inbox for the ticket id; dashboard button and `scripts/verify_email.py` |
| RAG with citations (source + page/section) | `helpdesk/rag.py` - section-level chunking with page tracking, BM25; answers end with `[n] Title (DOC-ID), Section X.Y Heading, p.N` |
| >= 3 distinct agents | Enquiry, Policy Specialist (remote), Response Reviewer |
| Escalate missing evidence / conflicts | Router escalates on: no/weak evidence, conflicting sources, unverifiable claims, exceptional requests, specialist outage |
| Conflicting circulars flagged | `find_conflicts()` - same-topic sentences in different documents with different figures; latest-dated source *proposed* as governing, staff must confirm |
| GUI (Streamlit) | `dashboard/app.py` |
| Local LLM or API | Any model supported by CrewAI/LiteLLM via `LLM_MODEL` (OpenAI, Anthropic, Gemini, `ollama/...`) |

## Two operating modes (important)

* **Offline mode (default, no API key):** all three agent roles run as deterministic code. Answers are extractive - they quote the
  college documents. Everything (A2A, LangGraph, conflict detection, approval, n8n hooks) works exactly the same.
* **LLM mode:** set `LLM_MODEL` (+ `LLM_API_KEY`, or use `ollama/<model>`) in `.env`. The three agents then run as a real CrewAI crew and
  write fluent, cited answers. The **same programmatic `ground_check` still verifies the output**, so a hallucinated figure
  sends the draft back once and then escalates. If the LLM call fails, the system falls back to offline agents and says so in the trace.

## Setup

```bash
python -m venv .venv && source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                      # edit as needed (never commit .env)
python run_all.py                                         # starts specialist :9001, API :8000, dashboard :8501
# Optional flags: --seed (populate 6 demo tickets), --api-port 8010, --specialist-port 9010, --dashboard-port 8510, --reload, --check, --no-dashboard
```

Open **http://localhost:8501**. You can click **Load 6 demo enquiries** in the dashboard or run `python run_all.py --seed` / `python scripts/seed_demo.py` to create six sample tickets (routine, conflicts, exception, missing evidence).

Other useful URLs: API docs `http://localhost:8000/docs` · Agent Card `http://localhost:9001/.well-known/agent-card.json`.

### Dependencies
Python 3.10+. `crewai`, `langgraph`, `fastapi`, `uvicorn`, `httpx`, `streamlit`, `altair`, `pandas`, `pypdf` (optional PDF ingest), `matplotlib` (diagram script only). No vector DB or embedding model is required (BM25 is pure Python).

### Configuration (`.env`)
See `.env.example`. Key settings: `LLM_MODEL`, `LLM_API_KEY`, `SPECIALIST_URL`, `BACKEND_URL`, `N8N_APPROVED_WEBHOOK_URL`, `N8N_CALLBACK_BASE`, `IMAP_*`, `MIN_COVERAGE` (escalation threshold for weak evidence).

## n8n setup (real email)

```bash
docker run -it --rm -p 5678:5678 -v n8n_data:/home/node/.n8n --add-host=host.docker.internal:host-gateway n8nio/n8n
```
1. In n8n: **Import from file** -> `n8n/01_enquiry_intake.json` and `n8n/02_approved_delivery.json`.
2. Workflow 2 -> *Send email to student* -> create an **SMTP credential** (Gmail: `smtp.gmail.com`, port 465, SSL, your address + an **App Password**). Set the *From* address.
3. If n8n is **not** in Docker, change `host.docker.internal:8000` in workflow 1 to `127.0.0.1:8000`.
4. **Activate both workflows** (production webhook URLs only work when active).
5. In `.env`: `N8N_APPROVED_WEBHOOK_URL=http://localhost:5678/webhook/campus-approved`, `N8N_CALLBACK_BASE=http://host.docker.internal:8000` (or the same as `BACKEND_URL` without Docker), and the `IMAP_*` settings for the **test inbox**. Restart `run_all.py`.
6. Trigger an enquiry through n8n: `curl -X POST http://localhost:5678/webhook/campus-enquiry -H 'Content-Type: application/json' -d '{"student_name":"Asha","student_email":"<TEST INBOX>","question":"What is the fine for an overdue library book?"}'`

## Run the demo (what to show)

1. **Routine + RAG citations** - ask *"How do I get a refund if I withdraw?"* -> one cited bullet; approve.
2. **Conflict** - ask *"What is the fine for an overdue library book?"* -> Rs 2 (Library Rules 2024) vs Rs 5 (Circular 2025/14). The approve button is **refused** until you choose a governing source; your ruling is written into the reply.
3. **Exception** - *"Will my late fee be waived? ... medical emergency"* -> escalated, disclaimer added (agents never grant exceptions).
4. **Missing evidence** - *"canteen menu timings"* -> nothing fabricated, escalated; **reject** it with a reason.
5. **A2A** - *System* page shows each JSON-RPC exchange with the specialist's pid. Stop the specialist and ask again to see the escalation "A2A specialist unavailable".
6. **Email** - after approval, check the test inbox, then click **Verify receipt in test inbox** (or `python scripts/verify_email.py TKT-0001`).

## Evidence for submission

`evidence/` holds **real outputs from a local run** of `scripts/collect_evidence.py`: RAG citations (01), a raw A2A exchange with Agent Card (02),
conflict handling incl. the refused approval (03), and approval/rejection (04). **Not included - you must add it:** the *received email*
(`05_email_receipt`). It requires your SMTP/IMAP credentials. After step 6 above, add a screenshot of the received email, and the output of
`verify_email.py` (it prints the Message-ID, From and Date). Also screenshot the n8n execution list for both workflows.
Without `N8N_APPROVED_WEBHOOK_URL` the system only writes a *dry-run* file to `data/outbox/` and clearly reports `dry_run` - this is never counted as delivered.

## Tests
`pytest -q` - conflict detector, reviewer corrections (over-promises, ungrounded figures), and an end-to-end run with the **real specialist process** (started automatically).

## Project layout
```
helpdesk/   config, rag (BM25, conflicts), agents (CrewAI + offline), graph (LangGraph), a2a_client, store (SQLite), emailer, api (FastAPI)
specialist/ A2A server (separate process)
dashboard/  Streamlit app
n8n/        exported workflows
data/documents/  sample college documents (handbook, regulations, fee policy, library rules, 2 circulars with deliberate conflicts)
scripts/    seed_demo, verify_email, collect_evidence, make_diagram
docs/       workflow diagram (png + mermaid)    evidence/   run outputs    tests/
```

## Adding your own documents
Drop `.txt` files into `data/documents/` with a header (`DOC-ID`, `TITLE`, `TYPE`, `DATE`, `TOPICS`), `=== PAGE n ===` markers and `Section X.Y Heading` lines - see the samples. PDFs with `Section X.Y` headings also load. Restart the services.

## Known limitations
* Conflict detection compares **numeric figures** (%, Rs, days, books) in near-identical sentences; qualitative contradictions are not detected.
* Offline mode is extractive, so answers read like policy quotes rather than prose.
* The dashboard has no login; run it on a trusted network. API keys and passwords live only in `.env`.
"# CampusHelpDesk" 
