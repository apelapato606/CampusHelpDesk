"""Policy Specialist - an independent A2A (Agent2Agent) server running in its OWN process.

Implements the parts of the A2A spec we need:
  * Agent Card at /.well-known/agent-card.json (and legacy /.well-known/agent.json)
  * JSON-RPC 2.0 `message/send` and `tasks/get` on POST /
It owns its own index of the college documents, so the orchestrator must talk to it over HTTP.
Run:  uvicorn specialist.server:app --port 9001
"""
import json
import os
import time
import uuid
from fastapi import FastAPI, Request
from helpdesk import config as cfg
from helpdesk.rag import Index, load_corpus, best_sentences, find_conflicts

app = FastAPI(title="Policy Specialist (A2A)")
PASSAGES = []
INDEX = Index([])
BY_PID: dict = {}
TASKS: dict[str, dict] = {}


def reload_corpus() -> int:
    global PASSAGES, INDEX, BY_PID
    PASSAGES = load_corpus(cfg.DOCS_DIR)
    INDEX = Index(PASSAGES)
    BY_PID = {p.pid: p for p in PASSAGES}
    return len(PASSAGES)


reload_corpus()


def _card() -> dict:
    return {
        "protocolVersion": "0.3.0",
        "name": "Campus Policy Specialist",
        "description": "Looks up attendance, examination, fee and library rules in the official college documents, "
                       "cites section and page, and flags conflicting circulars.",
        "url": cfg.SPECIALIST_URL.rstrip("/") + "/",
        "preferredTransport": "JSONRPC",
        "version": "1.0.0",
        "capabilities": {"streaming": False, "pushNotifications": False},
        "defaultInputModes": ["text/plain", "application/json"],
        "defaultOutputModes": ["application/json"],
        "skills": [{
            "id": "policy_lookup", "name": "Policy lookup with citations",
            "description": "Retrieve rules relevant to a student enquiry; return evidence, key sentences and conflicts.",
            "tags": ["attendance", "examinations", "fees", "library", "rag"],
            "examples": ["What is the late fee for semester fees?"]}],
    }


@app.get("/.well-known/agent-card.json")
@app.get("/.well-known/agent.json")
def card():
    return _card()


@app.get("/health")
def health():
    return {"ok": True, "passages": len(PASSAGES), "documents": len({p.doc_id for p in PASSAGES}), "pid": os.getpid()}


@app.post("/reload")
def reload():
    count = reload_corpus()
    return {"ok": True, "passages": count, "documents": len({p.doc_id for p in PASSAGES}), "pid": os.getpid()}


def analyse(query: str, topic: str | None, top_k: int) -> dict:
    hits = INDEX.search(query, k=top_k, topic=topic)
    evidence, bullets = [], []
    for h in hits:
        p = h["passage"]
        sents = best_sentences(p, query, n=2)
        if not sents:
            continue
        evidence.append({"n": len(evidence) + 1, "pid": p.pid, "doc_id": p.doc_id, "title": p.title, "type": p.doc_type,
                         "date": p.date, "page": p.page, "section": p.section, "heading": p.heading,
                         "score": h["score"], "coverage": h["coverage"], "text": p.text, "key_sentences": sents})
    # key sentences from the strongest 4 passages become the draft bullets
    top = max([e["score"] for e in evidence], default=0)
    for ev in evidence[:4]:
        if ev["score"] >= 0.5 * top and ev["coverage"] >= 0.34:
            bullets.append({"text": ev["key_sentences"][0], "cite": ev["n"]})
    conflicts = find_conflicts([BY_PID[e["pid"]] for e in evidence if e["pid"] in BY_PID])
    best_cov = max([e["coverage"] for e in evidence], default=0.0)
    return {"evidence": evidence, "bullets": bullets, "conflicts": conflicts, "best_coverage": best_cov,
            "specialist_pid": os.getpid(), "indexed_passages": len(PASSAGES)}


def _task(task_id, ctx, state, data=None, text=""):
    t = {"id": task_id, "contextId": ctx, "kind": "task", "status": {"state": state}}
    if data is not None:
        t["artifacts"] = [{"artifactId": str(uuid.uuid4()), "name": "policy_findings",
                           "parts": [{"kind": "text", "text": text}, {"kind": "data", "data": data}]}]
    return t


@app.post("/")
async def rpc(req: Request):
    try:
        body = await req.json()
    except (json.JSONDecodeError, ValueError):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
    if not isinstance(body, dict):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}
    rid, method, params = body.get("id"), body.get("method"), body.get("params") or {}
    if body.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32600, "message": "Invalid Request"}}
    if method == "message/send":
        msg = params.get("message") or {}
        parts = msg.get("parts") or []
        text = " ".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("kind") == "text").strip()
        opts = next((p.get("data") for p in parts if isinstance(p, dict) and p.get("kind") == "data"), None) or {}
        if not text:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32602, "message": "No text part in message"}}
        t0 = time.time()
        data = analyse(text, opts.get("topic"), int(opts.get("top_k") or 6))
        data["elapsed_ms"] = int((time.time() - t0) * 1000)
        summary = (f"Found {len(data['evidence'])} relevant passages, {len(data['conflicts'])} conflict(s); "
                   f"best coverage {data['best_coverage']:.0%}.")
        task = _task(str(uuid.uuid4()), msg.get("contextId") or str(uuid.uuid4()), "completed", data, summary)
        TASKS[task["id"]] = task
        return {"jsonrpc": "2.0", "id": rid, "result": task}
    if method == "tasks/get":
        t = TASKS.get(params.get("id"))
        if not t:
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32001, "message": "Task not found"}}
        return {"jsonrpc": "2.0", "id": rid, "result": t}
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": f"Method not found: {method}"}}
