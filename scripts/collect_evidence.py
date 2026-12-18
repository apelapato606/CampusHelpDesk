"""Runs a scripted scenario against the LIVE services and writes evidence/ files.
Requires the stack to be running (python run_all.py). Usage: python scripts/collect_evidence.py"""
import json, os, sys, uuid
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from helpdesk import config as cfg  # noqa: E402

B = cfg.BACKEND_URL
S = cfg.SPECIALIST_URL
OUT = ROOT / "evidence"; OUT.mkdir(exist_ok=True)
post = lambda p, j: httpx.post(B + p, json=j, timeout=120)
enq = lambda n, q: post("/api/enquiries", {"student_name": n, "student_email": "student@example.com", "question": q, "source": "evidence-run"}).json()

# Verify services are reachable before writing evidence
try:
    h = httpx.get(f"{B}/api/health", timeout=5)
    h.raise_for_status()
    httpx.get(f"{S}/health", timeout=5).raise_for_status()
except Exception as exc:
    print(f"Live services not reachable (BACKEND_URL={B}, SPECIALIST_URL={S}): {exc}\nStart with: python run_all.py", file=sys.stderr)
    sys.exit(1)

# 1. RAG citations ------------------------------------------------------------------------------
routine = enq("Meena Iyer", "How do I get a refund if I withdraw from the college?")
t = httpx.get(f"{B}/api/tickets/{routine['ticket_id']}", timeout=30).json()
(OUT / "01_rag_citations.md").write_text(f"# RAG with citations\n\nQuestion: **{t['question']}**\n\n```\n{t['draft']}\n```\n\n"
    "Each `[n]` maps to a source line giving document, section and page. The Response Reviewer re-checks every figure against the cited passage "
    "(`ground_check`), independent of any LLM.\n\nCited passage text:\n\n" + "\n\n".join(f"> **[{c['n']}] {c['doc_id']} §{c['section']} p.{c['page']}**: {c['text']}" for c in t["citations"]) + "\n", encoding="utf-8")

# 2. Real A2A exchange (agent card + raw JSON-RPC, different process) --------------------------
card = httpx.get(S + "/.well-known/agent-card.json", timeout=10).json()
req = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "message/send", "params": {"message": {"kind": "message", "role": "user", "messageId": str(uuid.uuid4()),
       "parts": [{"kind": "text", "text": "What is the late fee for delayed fee payment?"}, {"kind": "data", "data": {"topic": "fees", "top_k": 4}}]}}}
resp = httpx.post(card["url"], json=req, timeout=30).json()
health = httpx.get(S + "/health", timeout=10).json()
(OUT / "02_a2a_exchange.json").write_text(json.dumps({"note": "Specialist runs in its own process (pid shown); orchestrator is a different pid.",
    "specialist_health": health, "orchestrator_pid": os.getpid(), "agent_card": card, "request": req, "response": resp}, indent=2), encoding="utf-8")
log = cfg.A2A_LOG
if log.exists(): (OUT / "02_a2a_log_from_pipeline.jsonl").write_text(log.read_text(encoding="utf-8"), encoding="utf-8")

# 3. Conflict handling ------------------------------------------------------------------------------
conf = enq("Rohit Nair", "What is the fine for an overdue library book?"); c = httpx.get(f"{B}/api/tickets/{conf['ticket_id']}", timeout=30).json()
blocked = post(f"/api/tickets/{c['id']}/approve", {"approver": "Dr. Rao", "note": "n/a"})
approved = post(f"/api/tickets/{c['id']}/approve", {"approver": "Dr. Rao", "note": "Circular 2025/14 is the later Academic Council decision; applies from 1 Nov 2025.",
                "rulings": {"0": "CIR-2025-14"}}).json()
(OUT / "03_conflict_handling.md").write_text(f"# Conflict handling\n\nQuestion: **{c['question']}**\n\n## 1. Agents flag the conflict (escalated)\n\n" +
    "".join(f"- {e}\n" for e in c["escalation"]) + f"\n```json\n{json.dumps(c['conflicts'], indent=2)}\n```\n\n## 2. Draft sent to staff (contains a ⚠ block)\n\n```\n{c['draft']}\n```\n\n"
    f"## 3. Approval attempted WITHOUT a ruling is refused\n\nHTTP {blocked.status_code}: `{blocked.json()['detail']}`\n\n## 4. Staff rule on the conflict and approve\n\n```\n{approved['final_answer']}\n```\n"
    f"\nStaff note: {approved['approver_note']}\n", encoding="utf-8")

# 4. Human approval AND rejection -----------------------------------------------------------------
exc = enq("Divya Rao", "Will my late fee be waived? I was in hospital with a medical emergency.")
missing = enq("Sam Joseph", "What are the canteen menu timings?")
rej = post(f"/api/tickets/{missing['ticket_id']}/reject", {"approver": "Dr. Rao", "note": "Out of scope for the academic helpdesk; redirect to the canteen office."}).json()
ok = post(f"/api/tickets/{routine['ticket_id']}/approve", {"approver": "Dr. Rao", "note": ""}).json()
(OUT / "04_human_approval_and_rejection.md").write_text("# Human-in-the-loop decisions\n\n"
    f"## Approved - {ok['id']} (routine)\n- approver: {ok['approver']} at {ok['decided_at']}\n- email_status: `{ok['email_status']}` - {ok['email_detail']}\n\n"
    f"## Rejected - {rej['id']} (missing evidence)\n- escalation reasons: {rej['escalation']}\n- approver: {rej['approver']} at {rej['decided_at']}\n- reason: {rej['approver_note']}\n- email_status: `{rej['email_status']}` (nothing is sent on rejection)\n\n"
    f"## Exceptional request left pending - {exc['ticket_id']}\n- escalation: {exc['escalation']}\n", encoding="utf-8")
print("evidence written to", OUT)
