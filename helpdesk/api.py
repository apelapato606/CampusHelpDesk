"""Backend API (FastAPI). n8n and the Streamlit dashboard both talk to this."""
import re
from collections import Counter
import httpx
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from . import config as cfg, store, emailer, graph
from .a2a_client import read_log, fetch_card
from .rag import fmt_vals

app = FastAPI(title="Campus Helpdesk API")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
store.init()


class Enquiry(BaseModel):
    student_name: str = "Student"
    student_email: str
    question: str
    source: str = "api"


class Decision(BaseModel):
    approver: str
    note: str = ""
    final_answer: str | None = None
    rulings: dict[str, str] = {}      # conflict index -> governing doc id chosen by staff


class EmailStatus(BaseModel):
    status: str                      # sent | failed
    message_id: str | None = None
    detail: str = ""


def _brief(t):
    return {k: t[k] for k in ("id", "status", "priority", "topic", "student_email", "email_status", "receipt_status")} | {
        "escalation": t["escalation"], "conflicts": len(t["conflicts"]), "citations": len(t["citations"])}


@app.get("/api/health")
def health():
    try:
        card = fetch_card(); spec = {"up": True, "name": card["name"], "url": card["url"]}
    except Exception as e:
        spec = {"up": False, "error": str(e)[:120]}
    if cfg.llm_enabled():
        llm_status = cfg.LLM_MODEL if cfg.crewai_available() else f"{cfg.LLM_MODEL} (crewai not installed - using offline fallback)"
    else:
        llm_status = "offline agents (no LLM configured)"
    return {"api": True, "specialist": spec, "llm": llm_status, "crewai_installed": cfg.crewai_available(),
            "n8n_delivery": bool(cfg.N8N_APPROVED_WEBHOOK_URL),
            "imap_configured": bool(cfg.IMAP_HOST and cfg.IMAP_USER and cfg.IMAP_PASSWORD),
            "passages": len(graph._PASSAGES), "documents": len({p.doc_id for p in graph._PASSAGES})}


@app.post("/api/reload")
def reload_documents():
    local_count = graph.reload_corpus()
    spec_reload = {"ok": False}
    try:
        r = httpx.post(cfg.SPECIALIST_URL.rstrip("/") + "/reload", timeout=10)
        r.raise_for_status()
        spec_reload = r.json()
    except Exception as e:
        spec_reload = {"ok": False, "error": str(e)[:120]}
    return {"ok": True, "passages": local_count, "documents": len({p.doc_id for p in graph._PASSAGES}), "specialist": spec_reload}


@app.post("/api/enquiries")
def new_enquiry(e: Enquiry):
    q = e.question.strip()
    if len(q) < 5:
        raise HTTPException(422, "Question is too short (minimum 5 characters)")
    if not e.student_email.strip():
        raise HTTPException(422, "Student email is required")
    tid = store.create_ticket(e.student_name.strip() or "Student", e.student_email.strip(), q, e.source)
    try:
        t = graph.process(tid, q)
    except Exception as exc:
        store.update(tid, status="pending_approval", priority="escalated", requires_note=1,
                     escalation=[f"Pipeline error: {type(exc).__name__}: {exc}"],
                     draft="", final_answer="⚠ Pipeline error while processing this enquiry. Staff must supply the answer.")
        raise HTTPException(500, f"Error processing enquiry {tid}: {exc}") from exc
    return {**_brief(t), "ticket_id": tid, "question": t["question"], "draft": t["draft"]}


@app.get("/api/tickets")
def tickets(status: str | None = None):
    return store.list_tickets(status)


@app.get("/api/tickets/{tid}")
def ticket(tid: str):
    t = store.get(tid)
    if not t: raise HTTPException(404, "Unknown ticket")
    return t


def _need(tid):
    t = store.get(tid)
    if not t: raise HTTPException(404, "Unknown ticket")
    if t["status"] != "pending_approval": raise HTTPException(409, f"Ticket is already {t['status']}")
    return t


@app.post("/api/tickets/{tid}/approve")
def approve(tid: str, d: Decision):
    t = _need(tid)
    if not d.approver.strip(): raise HTTPException(422, "Approver name is required")
    text = (d.final_answer if d.final_answer is not None else (t["final_answer"] or "")).strip()
    if not text:
        raise HTTPException(422, "Final reply text cannot be empty")
    for idx, doc in d.rulings.items():           # staff rulings replace the ⚠ conflict notices
        try:
            ci = int(idx)
            c = t["conflicts"][ci]
        except (ValueError, IndexError):
            raise HTTPException(422, f"Invalid conflict index: {idx}")
        src = next((s for s in c["sources"] if s["doc_id"] == doc), None)
        if not src: raise HTTPException(422, f"{doc} is not one of the sources in conflict #{idx}")
        notice = re.compile(r"^⚠ Our documents conflict on this point:.*$", re.M)
        marker = f"✔ Confirmed by {d.approver}: per {src['title']} ({src['doc_id']}, dated {src['date']}), the figure is {fmt_vals(c['unit'], src['values'])}."
        texts = [m for m in notice.findall(text)
                 if all(x["doc_id"] in m and fmt_vals(c["unit"], x["values"]) in m for x in c["sources"])]
        if not texts:
            texts = [m for m in notice.findall(text) if all(x["doc_id"] in m for x in c["sources"])]
        text = text.replace(texts[0], marker, 1) if texts else text
    if "⚠" in text:
        raise HTTPException(422, "Unresolved warning (⚠) remains in the reply. Choose the governing source for each conflict "
                                 "or edit the text to supply the answer.")
    if t["requires_note"] and not d.note.strip():
        raise HTTPException(422, "This ticket was escalated - a staff note explaining the decision is required")
    store.update(tid, status="approved", approver=d.approver.strip(), approver_note=d.note.strip(), final_answer=text,
                 decided_at=store.now(), governing_doc=",".join(d.rulings.values()))
    out = emailer.deliver(store.get(tid))
    store.update(tid, **out)
    store.append_log(tid, {"event": "approved", "by": d.approver.strip(), **out})
    return store.get(tid)


@app.post("/api/tickets/{tid}/reject")
def reject(tid: str, d: Decision):
    _need(tid)
    if not d.approver.strip() or not d.note.strip(): raise HTTPException(422, "Approver name and a rejection reason are required")
    store.update(tid, status="rejected", approver=d.approver.strip(), approver_note=d.note.strip(), decided_at=store.now())
    store.append_log(tid, {"event": "rejected", "by": d.approver.strip(), "reason": d.note.strip()})
    return store.get(tid)


@app.post("/api/tickets/{tid}/email-status")
def email_status(tid: str, s: EmailStatus):
    """Callback from n8n after its Send Email node has run."""
    if not store.get(tid): raise HTTPException(404, "Unknown ticket")
    store.update(tid, email_status=s.status, email_detail=s.detail or (s.message_id or ""))
    store.append_log(tid, {"event": "n8n_email_" + s.status, "message_id": s.message_id, "detail": s.detail})
    return {"ok": True}


@app.post("/api/tickets/{tid}/n8n-log")
def n8n_log(tid: str, body: dict):
    if not store.get(tid): raise HTTPException(404, "Unknown ticket")
    store.append_log(tid, {"event": "n8n_logged_outcome", **{k: str(v)[:300] for k, v in body.items()}})
    return {"ok": True}


@app.post("/api/tickets/{tid}/verify-receipt")
def verify(tid: str):
    t = store.get(tid)
    if not t: raise HTTPException(404, "Unknown ticket")
    r = emailer.check_receipt(tid)
    store.update(tid, receipt_status="verified" if r["found"] else ("not_found" if r["configured"] else "not_configured"), receipt=r)
    store.append_log(tid, {"event": "receipt_check", "found": r["found"], "detail": r.get("detail", r.get("message_id", ""))})
    return r


@app.get("/api/stats")
def stats():
    ts = store.list_tickets()
    return {"total": len(ts), "by_status": Counter(t["status"] for t in ts), "by_topic": Counter(t["topic"] for t in ts),
            "by_priority": Counter(t["priority"] for t in ts), "conflicts": sum(1 for t in ts if t["conflicts"]),
            "emails_verified": sum(1 for t in ts if t["receipt_status"] == "verified"),
            "emails_sent": sum(1 for t in ts if t["email_status"] in ("sent", "handed_to_n8n"))}


@app.get("/api/a2a-log")
def a2a_log(limit: int = 30):
    return read_log(limit)


@app.get("/api/documents")
def documents():
    docs = {}
    for p in graph._PASSAGES:
        d = docs.setdefault(p.doc_id, {"doc_id": p.doc_id, "title": p.title, "type": p.doc_type, "date": p.date, "topics": p.topics, "sections": []})
        d["sections"].append({"section": p.section, "heading": p.heading, "page": p.page, "text": p.text})
    return list(docs.values())


@app.get("/api/search")
def search(q: str, k: int = 5):
    return [{"score": h["score"], "coverage": h["coverage"], "cite": h["passage"].cite(), "text": h["passage"].text}
            for h in graph._INDEX.search(q, k=k)]
