"""LangGraph workflow: routing + shared state for the helpdesk pipeline.

classify -> retrieve -> a2a_consult -> crew -> ground --(unsupported & first try)--> crew
                                              \\--> conflict_check --> route --> escalate_to_staff | queue_for_approval -> END
Human approval happens AFTER the graph (API /approve or /reject) - the ticket waits in the queue.
"""
from __future__ import annotations
import time
from typing import TypedDict
from langgraph.graph import StateGraph, END
from . import config as cfg, store
from .a2a_client import consult, A2AError
from .agents import enquiry_agent, policy_agent, reviewer_agent, renumber, ground_check, run_crew_llm, sanitize_reply
from .rag import Index, load_corpus, find_conflicts, fmt_vals

_PASSAGES = []
_INDEX = Index([])
_BY_PID: dict = {}


def reload_corpus() -> int:
    global _PASSAGES, _INDEX, _BY_PID
    _PASSAGES = load_corpus(cfg.DOCS_DIR)
    _INDEX = Index(_PASSAGES)
    _BY_PID = {p.pid: p for p in _PASSAGES}
    return len(_PASSAGES)


reload_corpus()


class State(TypedDict, total=False):
    ticket_id: str
    question: str
    topic: str
    exceptional: bool
    exception_reasons: list
    local_hits: list
    spec: dict
    a2a: dict
    body: str
    citations: list
    corrections: list
    unsupported: list
    loops: int
    conflicts: list
    escalation: list
    trace: list
    final: str
    llm_note: str


def ev(s: State, agent: str, action: str, detail: str, **data):
    s["trace"] = s.get("trace", []) + [{"ts": store.now(), "agent": agent, "action": action, "detail": detail, **({"data": data} if data else {})}]


# ---------------------------------------------------------------- nodes
def classify(s: State) -> State:
    r = enquiry_agent(s["question"])
    s.update(topic=r["topic"], exceptional=r["exceptional"], exception_reasons=r["exception_reasons"], escalation=[], loops=0)
    ev(s, "Enquiry Agent", "classify", f"Topic: {r['topic']}" + (f"; exceptional ({', '.join(r['exception_reasons'])})" if r["exceptional"] else ""),
       scores=r["topic_scores"])
    return s


def retrieve(s: State) -> State:
    hits = _INDEX.search(s["question"], k=cfg.TOP_K, topic=s["topic"] if s["topic"] != "other" else None)
    s["local_hits"] = [{"pid": h["passage"].pid, "score": h["score"], "coverage": h["coverage"]} for h in hits]
    ev(s, "RAG (LangGraph node)", "retrieve", f"{len(hits)} passages retrieved locally for cross-checking",
       top=[{"cite": h["passage"].cite(), "score": h["score"]} for h in hits[:3]])
    return s


def a2a_consult(s: State) -> State:
    try:
        r = consult(s["question"], topic=None if s["topic"] == "other" else s["topic"], ticket_id=s["ticket_id"], top_k=cfg.TOP_K)
        s["spec"], s["a2a"] = r["data"], r["exchange"]
        ev(s, "Policy Specialist (A2A)", "message/send", f"Remote specialist (pid {r['exchange']['specialist_pid']}) replied in "
           f"{r['exchange']['latency_ms']} ms: {r['exchange']['response_summary']}")
    except A2AError as e:
        from specialist.server import analyse   # graceful degradation: use in-process copy, but flag it
        topic = None if s["topic"] == "other" else s["topic"]
        s["spec"], s["a2a"] = analyse(s["question"], topic, cfg.TOP_K), {"error": str(e)}
        s["escalation"] = s["escalation"] + [f"A2A specialist unavailable - answer built from local retrieval only ({e})"]
        ev(s, "Policy Specialist (A2A)", "error", str(e))
    return s


def crew(s: State) -> State:
    spec, feedback = s["spec"], s.get("unsupported") or None
    s["llm_note"] = ""
    if cfg.llm_enabled() and spec["evidence"]:
        try:
            t0 = time.time()
            r = run_crew_llm(s["question"], s["topic"], spec, feedback)
            body, extra_corr = sanitize_reply(r["final_body"], s["exceptional"])
            body, cites = renumber(body, spec["evidence"])
            corrections = list(r.get("corrections") or []) + extra_corr
            s.update(body=body, citations=cites, corrections=corrections, llm_note=f"CrewAI crew ({r['model']})")
            ev(s, "Enquiry Agent", "analyse", f"Need: {r['enquiry_json'].get('need', '')}")
            ev(s, "Policy Specialist", "draft", f"LLM draft written in {time.time()-t0:.1f}s")
            ev(s, "Response Reviewer", "review", f"{len(corrections)} correction(s) by reviewer", corrections=corrections)
            return s
        except Exception as e:  # noqa
            s["llm_note"] = f"LLM crew failed ({type(e).__name__}); used offline agents"
            ev(s, "Crew", "fallback", s["llm_note"])
    excl = [u["line"] for u in feedback] if feedback else []
    raw = policy_agent(s["question"], spec, exclude=excl)
    body, cites = renumber(raw, spec["evidence"]) if raw else ("", [])
    ev(s, "Policy Specialist", "draft", f"Drafted {raw.count(chr(10))} cited statement(s) from {len(spec['evidence'])} evidence passages" +
       (f" (excluded {len(excl)} unsupported line(s) after reviewer feedback)" if excl else ""))
    if raw:
        rv = reviewer_agent(body, cites, s["exceptional"])
        s.update(body=rv["final_body"], citations=cites, corrections=rv["corrections"])
        ev(s, "Response Reviewer", "review", f"{len(rv['corrections'])} correction(s), {len(rv['unsupported'])} unsupported line(s)",
           corrections=rv["corrections"])
    else:
        s.update(body="", citations=[], corrections=[])
        ev(s, "Policy Specialist", "draft", "No answerable evidence - nothing drafted")
    return s


def ground(s: State) -> State:
    bad = ground_check(s["body"], s["citations"]) if s["body"] else []
    s["unsupported"] = bad
    if bad:
        ev(s, "Response Reviewer", "ground_check", f"{len(bad)} unsupported statement(s) - sent back for revision" if s["loops"] < 1
           else f"{len(bad)} unsupported statement(s) remain - escalating", unsupported=bad)
    else:
        ev(s, "Response Reviewer", "ground_check", f"All {len(s['citations'])} citations verified against the document corpus")
    return s


def after_ground(s: State) -> str:
    if s["unsupported"] and s["loops"] < 1:
        s["loops"] += 1
        return "crew"
    return "conflict_check"


def conflict_check(s: State) -> State:
    # The orchestrator re-derives conflicts on its OWN copy of the cited passages (does not just trust the remote agent).
    cited = [_BY_PID[c["pid"]] for c in s["citations"] if c["pid"] in _BY_PID]
    local = find_conflicts(cited)
    remote = len(s["spec"].get("conflicts", []))
    s["conflicts"] = local
    esc = list(s["escalation"])
    cov = s["spec"].get("best_coverage", 0)
    if not s["body"] or cov < cfg.MIN_COVERAGE:
        esc.append(f"Missing evidence: best passage covers only {cov:.0%} of the question terms")
    if s["unsupported"]:
        esc.append(f"{len(s['unsupported'])} statement(s) could not be verified against citations")
    for c in local:
        vals = "; ".join(f"{x['doc_id']} says {fmt_vals(c['unit'], x['values'])}" for x in c["sources"])
        esc.append(f"Conflicting sources ({c['subject']}): {vals}")
    if s["exceptional"]:
        esc.append("Exceptional request: " + ", ".join(s["exception_reasons"]))
    s["escalation"] = esc
    ev(s, "Response Reviewer", "conflict_check", f"Orchestrator found {len(local)} conflict(s) (specialist reported {remote})" +
       ("; proposed governing: " + ", ".join(c["proposed_governing"] or "none" for c in local) if local else ""),
       conflicts=[{"unit": c["unit"], "sources": [x["doc_id"] for x in c["sources"]], "proposed": c["proposed_governing"]} for c in local])
    return s


def route(s: State) -> str:
    return "escalate_to_staff" if s["escalation"] else "queue_for_approval"


def _compose(s: State) -> str:
    parts = [s["body"]] if s["body"] else []
    for c in s["conflicts"]:
        v = "; ".join(f"{x['title']} ({x['doc_id']}, dated {x['date']}) states {fmt_vals(c['unit'], x['values'])}" for x in c["sources"])
        parts.append(f"⚠ Our documents conflict on this point: {v}. Staff must confirm which applies before this is sent.")
    if not s["body"]:
        parts.append("⚠ No supporting passage was found in the college documents for this question. Staff must supply the answer.")
    if s["citations"]:
        parts.append("Sources:\n" + "\n".join(f"[{c['n']}] {c['title']} ({c['doc_id']}), Section {c['section']} {c['heading']}, p.{c['page']}"
                                              for c in s["citations"]))
    return "\n\n".join(parts)


def _finish(s: State, priority: str) -> State:
    s["final"] = _compose(s)
    store.update(s["ticket_id"], topic=s["topic"], status="pending_approval", priority=priority,
                 requires_note=int(priority == "escalated"), draft=s["final"], final_answer=s["final"],
                 citations=s["citations"], conflicts=s["conflicts"], escalation=s["escalation"], a2a=s.get("a2a") or {},
                 flags=[{"exceptional": s["exceptional"], "reasons": s["exception_reasons"], "llm": s.get("llm_note", ""),
                         "corrections": s.get("corrections", [])}])
    ev(s, "LangGraph router", priority, ("Escalated to staff: " + " | ".join(s["escalation"])) if priority == "escalated"
       else "Routine - queued for staff approval")
    store.update(s["ticket_id"], trace=s["trace"])
    return s


def escalate_to_staff(s: State) -> State: return _finish(s, "escalated")
def queue_for_approval(s: State) -> State: return _finish(s, "routine")


def build():
    g = StateGraph(State)
    for n, f in [("classify", classify), ("retrieve", retrieve), ("a2a_consult", a2a_consult), ("crew", crew), ("ground", ground),
                 ("conflict_check", conflict_check), ("escalate_to_staff", escalate_to_staff), ("queue_for_approval", queue_for_approval)]:
        g.add_node(n, f)
    g.set_entry_point("classify")
    g.add_edge("classify", "retrieve"); g.add_edge("retrieve", "a2a_consult"); g.add_edge("a2a_consult", "crew"); g.add_edge("crew", "ground")
    g.add_conditional_edges("ground", after_ground, {"crew": "crew", "conflict_check": "conflict_check"})
    g.add_conditional_edges("conflict_check", route, {"escalate_to_staff": "escalate_to_staff", "queue_for_approval": "queue_for_approval"})
    g.add_edge("escalate_to_staff", END); g.add_edge("queue_for_approval", END)
    return g.compile()


GRAPH = build()


def process(ticket_id: str, question: str) -> dict:
    GRAPH.invoke({"ticket_id": ticket_id, "question": question, "trace": []})
    return store.get(ticket_id)
