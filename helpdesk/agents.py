"""The three collaborating agents:

  * Enquiry Agent          - understands the question, classifies topic, spots exceptional requests
  * Policy Specialist      - drafts a cited answer from evidence (evidence itself arrives over A2A)
  * Response Reviewer      - independently verifies citations/numbers, removes over-promises

With an LLM configured (LLM_MODEL + key, or a local ollama/ model) the three agents run as a real CrewAI
sequential crew. Without one, deterministic offline versions of the SAME three roles run, so the whole
system works with no API key. Any LLM failure falls back to the offline roles and is shown in the trace.
"""
from __future__ import annotations
import json
import os
import re
from . import config as cfg
from .rag import tokens, quantities, find_conflicts

os.environ.setdefault("OTEL_SDK_DISABLED", "true")
os.environ.setdefault("CREWAI_DISABLE_TELEMETRY", "true")

TOPIC_KW = {
    "attendance": "attendance absent absence leave detained detain condonation shortage class medical NCC sports mentor",
    "examinations": "exam examination hall ticket revaluation result supplementary marks malpractice makeup backlog photocopy answer script pass internal",
    "fees": "fee fees tuition refund scholarship payment instalment deposit late deferral waiver receipt withdraw",
    "library": "library book borrow overdue journal renew membership reference digital lost",
}
EXCEPTION_KW = {"waive": "fee/penalty waiver", "waiver": "fee/penalty waiver", "exception": "explicit exception",
                "special permission": "special permission", "extension": "deadline extension", "extend": "deadline extension",
                "condone": "condonation", "condonation": "condonation", "make-up": "make-up exam", "makeup": "make-up exam",
                "bereavement": "bereavement", "emergency": "emergency", "defer": "fee deferral", "deferral": "fee deferral",
                "appeal": "appeal", "after the deadline": "late request", "missed": "missed deadline/exam", "medical": "medical ground"}
PROMISES = [(r"\bwill be waived\b", "may be considered for waiver, subject to staff approval"),
            (r"\bguarantee[sd]?\b", "cannot be guaranteed"),
            (r"\bdefinitely\b", "likely"), (r"\bautomatically approved\b", "decided by staff"),
            (r"\bI promise\b", "we will do our best")]


# ----------------------------------------------------------------- Enquiry Agent
def enquiry_agent(question: str) -> dict:
    toks = set(tokens(question))
    scores = {t: len(toks & set(tokens(kw))) for t, kw in TOPIC_KW.items()}
    topic = max(scores, key=scores.get) if max(scores.values()) > 0 else "other"
    ql = question.lower()
    reasons = sorted({v for k, v in EXCEPTION_KW.items() if k in ql})
    return {"topic": topic, "topic_scores": scores, "exceptional": bool(reasons), "exception_reasons": reasons}


# ----------------------------------------------------------------- grounding / citation helpers
def renumber(body: str, evidence: list[dict]) -> tuple[str, list[dict]]:
    order = []
    for m in re.findall(r"\[(\d+)\]", body):
        if int(m) not in order:
            order.append(int(m))
    by_n = {e["n"]: e for e in evidence}
    order = [n for n in order if n in by_n]
    mp = {old: i + 1 for i, old in enumerate(order)}
    body = re.sub(r"\[(\d+)\]", lambda m: f"[{mp[int(m.group(1))]}]" if int(m.group(1)) in mp else "", body)
    cites = [{"n": mp[o], **{k: by_n[o][k] for k in ("pid", "doc_id", "title", "type", "date", "page", "section", "heading", "text")}}
             for o in order]
    return body, cites


def ground_check(body: str, citations: list[dict]) -> list[dict]:
    """Programmatic verification, independent of any LLM: every bullet needs a citation to a known passage and
    every number it states must occur in the cited passage(s)."""
    by_n = {c["n"]: c for c in citations}
    bad = []
    for line in body.splitlines():
        if not line.startswith("•"):
            continue
        ns = [int(x) for x in re.findall(r"\[(\d+)\]", line)]
        clean = re.sub(r"\[\d+\]", "", line)
        if not ns or any(n not in by_n for n in ns):
            bad.append({"line": line, "why": "no valid citation"}); continue
        have: dict = {}
        for n in ns:
            for u, v in quantities(by_n[n]["text"]).items():
                have.setdefault(u, set()).update(v)
        for u, v in quantities(clean).items():
            if not v <= have.get(u, set()):
                bad.append({"line": line, "why": f"figure(s) {sorted(v - have.get(u, set()))} {u} not found in cited passage"})
                break
    return bad


# ----------------------------------------------------------------- Policy Specialist (drafting)
def policy_agent(question: str, spec: dict, exclude: list[str] | None = None) -> str:
    exclude = exclude or []
    lines = ["Here is what the college documents say about your question:"]
    for b in spec["bullets"]:
        line = f"• {b['text']} [{b['cite']}]"
        if line not in exclude:
            lines.append(line)
    return "\n".join(lines) if len(lines) > 1 else ""


# ----------------------------------------------------------------- Response Reviewer
def sanitize_reply(body: str, exceptional: bool) -> tuple[str, list[str]]:
    """Enforce no over-promises and add exception disclaimer deterministically."""
    corrections, out = [], body
    for rx, repl in PROMISES:
        if re.search(rx, out, flags=re.I):
            out = re.sub(rx, repl, out, flags=re.I)
            corrections.append(f"Removed over-promise: '{rx.strip(chr(92)+'b')}' -> '{repl}'")
    if exceptional and "does not grant" not in out:
        out += ("\nPlease note: your request involves an exception. This reply does not grant it; "
                "it will be decided by college staff.")
        corrections.append("Added exception disclaimer (reply must not grant exceptions).")
    return out, corrections


def reviewer_agent(body: str, citations: list[dict], exceptional: bool) -> dict:
    out, corrections = sanitize_reply(body, exceptional)
    unsupported = ground_check(out, citations)
    return {"final_body": out, "corrections": corrections, "unsupported": unsupported}


# ----------------------------------------------------------------- CrewAI (LLM mode)
def _json_from(text: str) -> dict:
    raw = (text or "").strip()
    if not raw:
        return {}
    # Strip optional markdown code fences
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.I | re.S).strip()
    try:
        obj = json.loads(raw)
        return obj if isinstance(obj, dict) else {}
    except json.JSONDecodeError:
        pass
    decoder = json.JSONDecoder()
    for idx, ch in enumerate(raw):
        if ch == "{":
            try:
                obj, _ = decoder.raw_decode(raw[idx:])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError:
                continue
    return {}


def run_crew_llm(question: str, topic: str, spec: dict, feedback: list[dict] | None = None) -> dict:
    from crewai import Agent, Task, Crew, Process, LLM
    kw = {"model": cfg.LLM_MODEL, "temperature": 0.1}
    if cfg.LLM_API_KEY: kw["api_key"] = cfg.LLM_API_KEY
    if cfg.LLM_BASE_URL: kw["base_url"] = cfg.LLM_BASE_URL
    llm = LLM(**kw)
    ev = "\n".join(f"[{e['n']}] {e['title']} ({e['doc_id']}), Section {e['section']}, p.{e['page']}, dated {e['date']}: {e['text']}"
                   for e in spec["evidence"])
    fb = ("\nA previous draft had these unsupported lines, do not repeat them:\n" +
          "\n".join(f"- {f['line']} ({f['why']})" for f in feedback)) if feedback else ""
    mk = lambda role, goal, back: Agent(role=role, goal=goal, backstory=back, llm=llm, allow_delegation=False, verbose=False)
    enq = mk("Enquiry Agent", "Understand exactly what the student needs answered.", "Front-desk officer who triages student enquiries.")
    pol = mk("Policy Specialist", "Write accurate answers grounded only in the supplied college documents.",
             "Academic-office policy expert who always cites section and page and never invents rules.")
    rev = mk("Response Reviewer", "Make sure the reply is faithful to the evidence and makes no promises.",
             "Compliance reviewer who checks every claim against its citation and removes over-promises.")
    t1 = Task(description=f"Student question: {question}\nTopic: {topic}\nReturn JSON "
                          '{"need": "<one sentence>", "facts_to_answer": ["..."], "exceptional": true|false}.',
              expected_output="JSON object", agent=enq)
    t2 = Task(description="Using ONLY this numbered evidence, answer the student's need as bullet lines. Each bullet must start "
                          "with '• ' and end with its citation like [2]. If sources give different figures, state each figure with "
                          "its source and DO NOT choose between them. Never promise outcomes.\nEVIDENCE:\n" + ev + fb,
              expected_output="Bullet lines with [n] citations", agent=pol, context=[t1])
    t3 = Task(description="Review the draft against the evidence. Fix or delete any bullet whose claim or figure is not in its cited "
                          "evidence, and rewrite any promise ('will be waived', 'guaranteed') as conditional. Return JSON "
                          '{"final_body": "<bullets, one per line, each starting with • and ending with [n]>", '
                          '"corrections": ["..."], "unsupported": ["..."]}.\nEVIDENCE:\n' + ev,
              expected_output="JSON object", agent=rev, context=[t2])
    Crew(agents=[enq, pol, rev], tasks=[t1, t2, t3], process=Process.sequential, verbose=False).kickoff()
    raw1 = getattr(getattr(t1, "output", None), "raw", "") or ""
    raw2 = getattr(getattr(t2, "output", None), "raw", "") or ""
    raw3 = getattr(getattr(t3, "output", None), "raw", "") or ""
    j1, j3 = _json_from(raw1), _json_from(raw3)
    body = j3.get("final_body") or raw2
    if body and not body.lstrip().startswith("Here is"):
        body = "Here is what the college documents say about your question:\n" + body
    return {"final_body": body, "corrections": j3.get("corrections", []), "enquiry_json": j1,
            "draft_raw": raw2, "model": cfg.LLM_MODEL}
