"""Minimal A2A client: discovers the Agent Card, sends `message/send`, logs the full exchange."""
import json
import time
import uuid
import httpx
from . import config as cfg
from .store import now


class A2AError(RuntimeError):
    pass


def fetch_card(base: str | None = None) -> dict:
    url = (base or cfg.SPECIALIST_URL).rstrip("/")
    r = httpx.get(url + "/.well-known/agent-card.json", timeout=10)
    r.raise_for_status()
    return r.json()


def consult(text: str, topic: str | None = None, ticket_id: str | None = None, top_k: int = 6) -> dict:
    """Returns {'data': <specialist findings>, 'exchange': <request/response record>}."""
    base = cfg.SPECIALIST_URL.rstrip("/")
    try:
        card = fetch_card(base)
        req = {"jsonrpc": "2.0", "id": str(uuid.uuid4()), "method": "message/send", "params": {"message": {
            "kind": "message", "role": "user", "messageId": str(uuid.uuid4()),
            "parts": [{"kind": "text", "text": text}, {"kind": "data", "data": {"topic": topic, "top_k": top_k}}]}}}
        t0 = time.time()
        r = httpx.post(card.get("url") or (base + "/"), json=req, timeout=30)
        r.raise_for_status()
        resp = r.json()
        ms = int((time.time() - t0) * 1000)
    except Exception as e:  # network / process down
        raise A2AError(f"Policy Specialist unreachable at {base}: {e}") from e
    if "error" in resp:
        raise A2AError(f"Specialist error: {resp['error']}")
    task = resp.get("result") or {}
    artifacts = task.get("artifacts") or []
    data = next((p["data"] for a in artifacts for p in a.get("parts", []) if p.get("kind") == "data"), None)
    if data is None:
        raise A2AError("Specialist returned no policy_findings data artifact")
    summary = next((p["text"] for a in artifacts for p in a.get("parts", []) if p.get("kind") == "text"), "")
    exchange = {"ts": now(), "ticket_id": ticket_id, "agent_card": {k: card.get(k) for k in ("name", "url", "protocolVersion", "skills")},
                "request": req, "response_status": task.get("status", {}).get("state"), "task_id": task.get("id"), "latency_ms": ms,
                "response_summary": summary, "specialist_pid": data.get("specialist_pid")}
    cfg.A2A_LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(cfg.A2A_LOG, "a", encoding="utf-8") as f:
        f.write(json.dumps(exchange) + "\n")
    return {"data": data, "exchange": exchange}


def read_log(limit: int = 50) -> list[dict]:
    if not cfg.A2A_LOG.exists():
        return []
    rows = []
    for l in cfg.A2A_LOG.read_text(encoding="utf-8").splitlines():
        if not l.strip():
            continue
        try:
            rows.append(json.loads(l))
        except json.JSONDecodeError:
            continue
    return rows[-limit:][::-1]
