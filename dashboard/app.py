"""Campus Helpdesk - staff dashboard (Streamlit). Talks to the same REST API that n8n uses."""
import html
import json
import os
import sys
from pathlib import Path

import altair as alt
import httpx
import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from helpdesk.config import BACKEND_URL, DOCS_DIR, TEST_INBOX  # noqa: E402

st.set_page_config(page_title="Campus Helpdesk", page_icon="🎓", layout="wide", initial_sidebar_state="expanded")

DEMO_QUESTIONS = [
    ("Asha Verma", "What is the minimum attendance required to write exams?"),
    ("Rohit Nair", "What is the fine for an overdue library book?"),
    ("Meena Iyer", "How do I get a refund if I withdraw from the college?"),
    ("Karan Shah", "How many days do I have to apply for revaluation?"),
    ("Divya Rao", "Will my late fee be waived? I was in hospital with a medical emergency."),
    ("Sam Joseph", "What are the canteen menu timings?"),
]

INK, GREEN, DEEP, MARIGOLD, RED, OK = "#10231D", "#0E5C4A", "#0B2B24", "#F0A202", "#C8372D", "#1F8A5B"
AGENT_COLORS = {"Enquiry Agent": "#2A9D8F", "RAG (LangGraph node)": "#6C7A89", "Policy Specialist (A2A)": "#7B5EA7",
                "Policy Specialist": "#2F6FBF", "Response Reviewer": MARIGOLD, "LangGraph router": DEEP, "Crew": RED}

st.markdown(f"""
<style>
@import url('https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:wght@500;700;800&family=IBM+Plex+Sans:wght@400;500;600&display=swap');
html, body, .stApp, p, label, li, button, input, textarea, select, .stMarkdown {{ font-family:'IBM Plex Sans',system-ui,-apple-system,'Segoe UI',sans-serif; }}
h1,h2,h3,.hd {{ font-family:'Bricolage Grotesque',system-ui,sans-serif,sans-serif !important; letter-spacing:-0.02em; color:{INK}; }}
#MainMenu, footer {{ visibility:hidden; }}
/* Keep Streamlit's native header mounted: it contains the sidebar reopen control. */
header[data-testid="stHeader"] {{
  visibility:visible !important;
  display:flex !important;
  height:3.25rem !important;
  background:transparent !important;
  z-index:1001 !important;
}}
/* Make the collapsed-sidebar hamburger visible and easy to click. */
button[data-testid="stSidebarCollapsedControl"] {{
  display:flex !important;
  visibility:visible !important;
  opacity:1 !important;
  pointer-events:auto !important;
  position:fixed !important;
  top:0.55rem !important;
  left:0.65rem !important;
  z-index:1005 !important;
  width:2.4rem !important;
  height:2.4rem !important;
  border-radius:0.65rem !important;
  background:#0B2B24 !important;
  border:1px solid #8FB5A8 !important;
  box-shadow:0 2px 8px #0B2B2440 !important;
}}
button[data-testid="stSidebarCollapsedControl"] svg {{
  fill:#FFFFFF !important;
  color:#FFFFFF !important;
}}
/* Keep the sidebar collapse button visible when the sidebar is expanded too. */
[data-testid="stSidebar"] button[data-testid="stSidebarCollapseButton"] {{
  visibility:visible !important;
  opacity:1 !important;
  color:#FFFFFF !important;
}}
.block-container {{ padding-top:1.6rem; max-width:1280px; }}
[data-testid="stSidebar"] {{ background:{DEEP}; }}
[data-testid="stSidebar"] * {{ color:#D9E8E2; }}
[data-testid="stSidebar"] .stRadio label p {{ font-size:1.02rem; }}
[data-testid="stSidebar"] [role="radiogroup"] > label {{ padding:.35rem .6rem; border-radius:8px; }}
[data-testid="stSidebar"] [role="radiogroup"] > label:has(input:checked) {{ background:{GREEN}; }}
.brand {{ font-family:'Bricolage Grotesque',system-ui,sans-serif; font-weight:800; font-size:1.55rem; color:#fff; line-height:1.05; }}
.brand small {{ display:block; font-family:'IBM Plex Sans',system-ui,sans-serif; font-weight:400; font-size:.8rem; color:#8FB5A8; margin-top:.3rem; }}
.title {{ font-family:'Bricolage Grotesque',system-ui,sans-serif; font-weight:800; font-size:2.3rem; line-height:1.05; margin:0 0 .2rem; }}
.sub {{ color:#4B645B; margin-bottom:1.1rem; max-width:62ch; }}
.kpi {{ background:#fff; border-radius:14px; padding:1rem 1.2rem; border-left:6px solid {GREEN}; box-shadow:0 1px 0 #D4DDD8; }}
.kpi.warn {{ border-color:{MARIGOLD}; }} .kpi.bad {{ border-color:{RED}; }}
.kpi b {{ font-family:'Bricolage Grotesque',system-ui,sans-serif; font-size:2.1rem; display:block; line-height:1; }}
.kpi span {{ color:#4B645B; font-size:.9rem; }}
.pipe {{ display:flex; gap:0; align-items:stretch; margin:1rem 0 1.4rem; flex-wrap:wrap; }}
.node {{ background:#fff; padding:.75rem 1rem; flex:1; min-width:150px; position:relative; border-top:5px solid var(--c); }}
.node:not(:last-child)::after {{ content:''; position:absolute; right:-9px; top:50%; width:16px; height:16px; background:#fff;
  transform:translateY(-50%) rotate(45deg); border-top:2px solid #F2F5F3; border-right:2px solid #F2F5F3; z-index:2; }}
.node b {{ font-family:'Bricolage Grotesque',system-ui,sans-serif; font-size:1rem; display:block; }}
.node span {{ font-size:.8rem; color:#4B645B; line-height:1.3; display:block; margin-top:.15rem; }}
.dot {{ display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:6px; }}
.chip {{ display:inline-block; padding:.12rem .6rem; border-radius:99px; font-size:.78rem; font-weight:600; margin-right:.35rem; background:#E4EBE7; color:{INK}; }}
.chip.esc {{ background:{RED}; color:#fff; }} .chip.ok {{ background:{OK}; color:#fff; }} .chip.warn {{ background:{MARIGOLD}; color:{INK}; }}
.card {{ background:#fff; border-radius:14px; padding:1.1rem 1.3rem; margin-bottom:1rem; box-shadow:0 1px 0 #D4DDD8; }}
.quote {{ border-left:4px solid {MARIGOLD}; padding:.2rem .9rem; background:#FFF7E3; border-radius:0 8px 8px 0; margin:.4rem 0 .8rem; }}
.why {{ background:#FDEDEB; border-left:4px solid {RED}; padding:.5rem .9rem; border-radius:0 8px 8px 0; font-size:.92rem; margin:.25rem 0; }}
.tl {{ border-left:2px solid #CBD6D0; margin-left:.4rem; padding-left:1rem; }}
.ev {{ position:relative; padding:.15rem 0 .7rem; }}
.ev::before {{ content:''; position:absolute; left:-1.37rem; top:.45rem; width:11px; height:11px; border-radius:50%; background:var(--c); border:2px solid #F2F5F3; }}
.ev b {{ font-size:.9rem; }} .ev small {{ color:#5E7770; }} .ev div {{ font-size:.92rem; }}
.src {{ background:#fff; border:1px solid #D4DDD8; border-radius:10px; padding:.7rem .9rem; height:100%; }}
.src.gov {{ border:2px solid {OK}; }}
.stButton>button[kind="primary"] {{ background:{GREEN}; border:none; font-weight:600; }}
.stButton>button {{ border-radius:10px; }}
</style>""", unsafe_allow_html=True)


def api(method, path, **kw):
    try:
        r = httpx.request(method, BACKEND_URL + path, timeout=kw.pop("timeout", 120), **kw)
        if r.status_code >= 400:
            return None, (r.json().get("detail") if r.headers.get("content-type", "").startswith("application/json") else r.text)
        return r.json(), None
    except Exception as e:
        return None, f"Cannot reach the helpdesk API at {BACKEND_URL} - start it with `python run_all.py`. ({e})"


def e(x):
    return html.escape(str(x))


def timeline(trace):
    out = ['<div class="tl">']
    for t in trace or []:
        c = AGENT_COLORS.get(t["agent"], "#6C7A89")
        out.append(f'<div class="ev" style="--c:{c}"><b>{e(t["agent"])}</b> <small>· {e(t["action"])} · {e(str(t.get("ts", ""))[11:19])}</small>'
                   f'<div>{e(t.get("detail", ""))}</div></div>')
    return "".join(out) + "</div>"


def chips(t):
    c = ['<span class="chip esc">escalated</span>' if t.get("priority") == "escalated" else '<span class="chip ok">routine</span>',
         f'<span class="chip">{e(t.get("topic") or "other")}</span>', f'<span class="chip">via {e(t.get("source") or "api")}</span>']
    if t.get("conflicts"): c.append(f'<span class="chip warn">{len(t["conflicts"])} conflict(s)</span>')
    return "".join(c)


def answer_card(t):
    st.markdown(f'<div class="quote"><b>{e(t.get("student_name") or "Student")}</b> asked: {e(t.get("question") or "")}</div>', unsafe_allow_html=True)
    for w in t.get("escalation") or []:
        st.markdown(f'<div class="why">⚑ {e(w)}</div>', unsafe_allow_html=True)


def conflict_panel(t, key):
    rulings = {}
    for i, c in enumerate(t.get("conflicts") or []):
        st.markdown(f"**Conflict {i+1}: {e(c['subject'])}**  \n<small>{e(c['basis'])}</small>", unsafe_allow_html=True)
        sources = c.get("sources") or []
        if sources:
            cols = st.columns(len(sources))
            for col, s in zip(cols, sources):
                gov = s["doc_id"] == c.get("proposed_governing")
                col.markdown(f'<div class="src {"gov" if gov else ""}"><b>{e(s["doc_id"])}</b> <small>{e(s["type"])}, {e(s["date"])}</small><br>'
                             f'<small>Section {e(s["section"])}, p.{e(s["page"])}</small><br>“{e(s["sentence"])}”'
                             f'{"<br><span class=chip ok>proposed governing</span>" if gov else ""}</div>', unsafe_allow_html=True)
        opts = ["- decide -"] + [s["doc_id"] for s in sources]
        help_txt = f"Recommended by date: {c['proposed_governing']}" if c.get("proposed_governing") else "Sources share the same date"
        pick = st.selectbox("Governing source (staff ruling)", opts, key=f"{key}-rule{i}", index=0, help=help_txt)
        if pick != "- decide -": rulings[str(i)] = pick
    return rulings


def seed_demo_tickets():
    default_email = TEST_INBOX or "student@example.com"
    created, errs = 0, []
    for student_name, question in DEMO_QUESTIONS:
        _, err = api("POST", "/api/enquiries", json={"student_name": student_name, "student_email": default_email,
                                                     "question": question, "source": "demo-seed"})
        if err:
            errs.append(err)
        else:
            created += 1
    return created, errs


# ---------------------------------------------------------------- sidebar
health, herr = api("GET", "/api/health", timeout=8)
with st.sidebar:
    st.markdown('<div class="brand">Campus Helpdesk<small>Policy answers staff can stand behind</small></div>', unsafe_allow_html=True)
    st.write("")
    page = st.radio("nav", ["Command centre", "Ask a question", "Approval desk", "Ticket history", "Knowledge base", "System"],
                    label_visibility="collapsed")
    st.write("")
    if health:
        sp = health["specialist"]
        st.markdown(f'<span class="dot" style="background:{OK if sp["up"] else RED}"></span>Policy Specialist (A2A) {"online" if sp["up"] else "offline"}<br>'
                    f'<span class="dot" style="background:{OK if health["n8n_delivery"] else MARIGOLD}"></span>n8n delivery {"connected" if health["n8n_delivery"] else "dry-run"}<br>'
                    f'<span class="dot" style="background:{OK}"></span>{e(health["llm"])}', unsafe_allow_html=True)
    else:
        st.error("API offline")
    st.write("")
    if st.button("Refresh", width="stretch"):
        st.rerun()

if herr:
    st.error(herr); st.stop()

# ---------------------------------------------------------------- pages
if page == "Command centre":
    stats, serr = api("GET", "/api/stats"); ts, terr = api("GET", "/api/tickets")
    if serr or terr:
        st.error(serr or terr); st.stop()
    stats = stats or {"conflicts": 0, "emails_verified": 0}
    ts = ts or []
    st.markdown('<div class="title">What is waiting on staff today</div><div class="sub">Every reply is drafted by agents, checked '
                'against the college documents, and held here until a staff member approves it.</div>', unsafe_allow_html=True)
    pend = [t for t in ts if t["status"] == "pending_approval"]
    k = st.columns(4)
    for col, (num, lab, cls) in zip(k, [(len(pend), "awaiting approval", "warn" if pend else ""),
                                       (sum(1 for t in pend if t["priority"] == "escalated"), "escalated to staff", "bad"),
                                       (stats["conflicts"], "conflicting circulars caught", ""),
                                       (stats["emails_verified"], "emails confirmed in the inbox", "")]):
        col.markdown(f'<div class="kpi {cls}"><b>{num}</b><span>{lab}</span></div>', unsafe_allow_html=True)
    sp = health["specialist"]
    st.markdown(f"""<div class="pipe">
      <div class="node" style="--c:#2A9D8F"><b>Enquiry Agent</b><span>classifies topic, spots exceptions</span></div>
      <div class="node" style="--c:#6C7A89"><b>RAG retrieval</b><span>{health['passages']} sections · {health['documents']} documents</span></div>
      <div class="node" style="--c:#7B5EA7"><b>Policy Specialist</b><span>A2A process · {'online' if sp['up'] else 'OFFLINE'}</span></div>
      <div class="node" style="--c:{MARIGOLD}"><b>Response Reviewer</b><span>verifies citations, conflicts</span></div>
      <div class="node" style="--c:{RED}"><b>Staff approval</b><span>{len(pend)} waiting</span></div>
      <div class="node" style="--c:{GREEN}"><b>n8n email</b><span>{'live delivery' if health['n8n_delivery'] else 'dry-run mode'}</span></div></div>""", unsafe_allow_html=True)
    if not ts:
        st.info("No tickets yet. Open **Ask a question**, trigger the n8n intake workflow, or load the 6 sample enquiries below.")
        if st.button("Load 6 demo enquiries", type="primary"):
            with st.spinner("Running all 6 demo enquiries through the agents..."):
                created, errs = seed_demo_tickets()
            if errs:
                st.error(f"Loaded {created} tickets; errors: {'; '.join(errs)}")
            else:
                st.rerun()
    else:
        c1, c2 = st.columns([3, 2])
        df = pd.DataFrame(ts)
        with c1:
            st.markdown("##### Enquiries by topic")
            d = df.groupby(["topic", "priority"]).size().reset_index(name="n")
            st.altair_chart(alt.Chart(d).mark_bar(cornerRadiusEnd=4).encode(
                y=alt.Y("topic:N", title=None, sort="-x"), x=alt.X("n:Q", title=None, axis=alt.Axis(tickMinStep=1)),
                color=alt.Color("priority:N", scale=alt.Scale(domain=["routine", "escalated"], range=[GREEN, RED]), legend=alt.Legend(orient="bottom", title=None)),
                tooltip=["topic", "priority", "n"]).properties(height=230), width="stretch")
        with c2:
            st.markdown("##### Outcomes")
            d = df.groupby("status").size().reset_index(name="n")
            st.altair_chart(alt.Chart(d).mark_arc(innerRadius=55).encode(theta="n:Q", color=alt.Color("status:N", legend=alt.Legend(orient="bottom", title=None),
                scale=alt.Scale(domain=["pending_approval", "approved", "rejected", "processing"], range=[MARIGOLD, GREEN, RED, "#999"])), tooltip=["status", "n"]).properties(height=230), width="stretch")
        st.markdown("##### Latest tickets")
        st.dataframe(df[["id", "created_at", "student_name", "topic", "priority", "status", "email_status", "receipt_status", "question"]].head(10),
                     hide_index=True, width="stretch")

elif page == "Ask a question":
    st.markdown('<div class="title">Ask the helpdesk</div><div class="sub">Submit an enquiry as a student would. The agents run immediately; '
                'the reply is held for staff approval.</div>', unsafe_allow_html=True)
    EXAMPLES = [q for _, q in DEMO_QUESTIONS]
    st.caption("Try one of these - each exercises a different path (routine, conflicting circulars, exception, missing evidence):")
    cols = st.columns(3)
    for i, ex in enumerate(EXAMPLES):
        cols[i % 3].button(ex, key=f"ex{i}", width="stretch", on_click=lambda x=ex: st.session_state.update(q=x))
    with st.form("ask"):
        c1, c2 = st.columns(2)
        name = c1.text_input("Student name", "Asha Verma")
        mail = c2.text_input("Student email (reply goes here)", TEST_INBOX or "student@example.com")
        q = st.text_area("Question", key="q", height=90, placeholder="e.g. What is the late fee for semester fees?")
        go = st.form_submit_button("Run the agents", type="primary")
    if go:
        with st.spinner("Enquiry Agent → retrieval → A2A Policy Specialist → Reviewer → conflict check…"):
            r, err = api("POST", "/api/enquiries", json={"student_name": name, "student_email": mail, "question": q, "source": "dashboard"})
        if err: st.error(err)
        else: st.session_state["last"] = r["ticket_id"]
    if st.session_state.get("last"):
        t, terr = api("GET", f"/api/tickets/{st.session_state['last']}")
        if terr or not t:
            st.session_state.pop("last", None)
            if terr: st.warning(terr)
        else:
            st.success(f"Ticket {t['id']} created and queued for staff approval — open **Approval desk** to review it.")
            st.markdown(chips(t), unsafe_allow_html=True); answer_card(t)
            c1, c2 = st.columns([3, 2])
            with c1:
                st.markdown("##### Drafted reply")
                st.markdown(f'<div class="card">{e(t.get("draft") or "").replace(chr(10), "<br>")}</div>', unsafe_allow_html=True)
            with c2:
                st.markdown("##### What the agents did"); st.markdown(timeline(t.get("trace")), unsafe_allow_html=True)

elif page == "Approval desk":
    st.markdown('<div class="title">Approval desk</div><div class="sub">Nothing leaves the college until you approve it. Escalated tickets '
                'need a ruling on every conflict and a note explaining your decision.</div>', unsafe_allow_html=True)
    kind, msg = st.session_state.pop("flash", (None, None))
    if kind: getattr(st, kind)(msg)
    pend, perr = api("GET", "/api/tickets", params={"status": "pending_approval"})
    if perr:
        st.error(perr); st.stop()
    pend = sorted(pend or [], key=lambda t: (t["priority"] != "escalated", t["created_at"]))
    approver = st.text_input("Your name (recorded with every decision)", st.session_state.get("approver", "Dr. Rao"), key="approver")
    if not pend: st.info("Queue is clear. Nothing is waiting for approval.")
    for t in pend:
        with st.expander(f"{t['id']} · {t['topic']} · {t['question'][:80]}", expanded=t["priority"] == "escalated"):
            st.markdown(chips(t), unsafe_allow_html=True); answer_card(t)
            rulings = conflict_panel(t, t["id"]) if t.get("conflicts") else {}
            final = st.text_area("Reply to send (editable)", t.get("final_answer") or "", height=260, key=f"fa{t['id']}")
            note = st.text_area("Staff note" + (" (required)" if t.get("requires_note") else " (optional)"), key=f"nt{t['id']}", height=70)
            b1, b2, _ = st.columns([1, 1, 3])
            if b1.button("Approve and send", type="primary", key=f"ap{t['id']}"):
                r, err = api("POST", f"/api/tickets/{t['id']}/approve", json={"approver": approver, "note": note, "final_answer": final, "rulings": rulings})
                if err: st.error(err)
                else:
                    st.session_state["flash"] = ("success", f"{t['id']} approved. Email status: {r['email_status']} — {r['email_detail']}"); st.rerun()
            if b2.button("Reject", key=f"rj{t['id']}"):
                r, err = api("POST", f"/api/tickets/{t['id']}/reject", json={"approver": approver, "note": note})
                if err: st.error(err)
                else:
                    st.session_state["flash"] = ("warning", f"{t['id']} rejected. No email will be sent."); st.rerun()
            if st.checkbox("Show agent trace and evidence", key=f"tr{t['id']}"):
                st.markdown(timeline(t.get("trace")), unsafe_allow_html=True)
                for c in t.get("citations") or []: st.markdown(f"**[{c['n']}] {c['title']}**, Section {c['section']}, p.{c['page']}  \n> {c['text']}")

elif page == "Ticket history":
    st.markdown('<div class="title">Ticket history</div><div class="sub">Full audit trail for every enquiry: agents, A2A exchange, '
                'staff decision and email delivery.</div>', unsafe_allow_html=True)
    ts, terr = api("GET", "/api/tickets")
    if terr:
        st.error(terr); st.stop()
    ts = ts or []
    if not ts: st.info("No tickets yet.")
    else:
        flt = st.multiselect("Status", ["pending_approval", "approved", "rejected", "processing"], default=["approved", "rejected", "pending_approval"])
        ts = [t for t in ts if t["status"] in flt]
        pick = st.selectbox("Open ticket", [f"{t['id']} · {t['status']} · {t['question'][:70]}" for t in ts]) if ts else None
        if pick:
            t = next(x for x in ts if x["id"] == pick.split(" · ")[0])
            st.markdown(chips(t) + f'<span class="chip">{e(t["status"])}</span>', unsafe_allow_html=True); answer_card(t)
            c1, c2 = st.columns(2)
            with c1:
                st.markdown("##### Final reply")
                st.markdown(f'<div class="card">{e(t.get("final_answer") or "").replace(chr(10), "<br>")}</div>', unsafe_allow_html=True)
                st.markdown("##### Decision")
                st.write(f"**{t.get('approver') or '—'}** · {t.get('decided_at') or 'pending'}"); st.write(t.get("approver_note") or "_no note_")
                st.markdown("##### Email")
                st.write(f"Delivery: **{t.get('email_status')}** — {t.get('email_detail') or ''}"); st.write(f"Inbox receipt: **{t.get('receipt_status')}**")
                if t["status"] == "approved" and st.button("Verify receipt in test inbox", key="vr"):
                    r, err = api("POST", f"/api/tickets/{t['id']}/verify-receipt")
                    st.error(err) if err else (st.success(f"Received: {r.get('subject')} · {r.get('message_id')}") if r["found"] else st.warning(r.get("detail")))
            with c2:
                st.markdown("##### Agent trace"); st.markdown(timeline(t.get("trace")), unsafe_allow_html=True)
            with st.expander("A2A exchange (raw JSON-RPC)"): st.json(t.get("a2a") or {})
            with st.expander("Event log (incl. n8n callbacks)"): st.json(t.get("log") or [])

elif page == "Knowledge base":
    st.markdown('<div class="title">Knowledge base</div><div class="sub">The documents the agents are allowed to quote.</div>', unsafe_allow_html=True)
    kb1, kb2 = st.columns([3, 1])
    q = kb1.text_input("Search the documents (same retriever the agents use)", placeholder="e.g. late fee")
    if kb2.button("Reload documents", width="stretch"):
        res_rel, rel_err = api("POST", "/api/reload")
        if rel_err: st.error(rel_err)
        else: st.success(f"Reloaded {res_rel['passages']} sections from {res_rel['documents']} documents."); st.rerun()
    with st.expander("Add a document (.txt, .md, or .pdf)"):
        up = st.file_uploader("Upload policy document", type=["txt", "md", "pdf"])
        if up is not None and st.button("Save and index document", type="primary"):
            safe_name = Path(up.name).name
            DOCS_DIR.mkdir(parents=True, exist_ok=True)
            (DOCS_DIR / safe_name).write_bytes(up.getvalue())
            res_rel, rel_err = api("POST", "/api/reload")
            if rel_err: st.error(rel_err)
            else: st.success(f"Saved {safe_name} and indexed {res_rel['passages']} sections."); st.rerun()
    if q:
        res, qerr = api("GET", "/api/search", params={"q": q, "k": 5})
        if qerr: st.error(qerr)
        for r in res or []: st.markdown(f'<div class="card"><b>{e(r["cite"])}</b> <span class="chip">score {r["score"]}</span><br>{e(r["text"])}</div>', unsafe_allow_html=True)
        if not qerr and not res: st.info("No matching passages - an agent would escalate this to staff.")
    docs, derr = api("GET", "/api/documents")
    if derr: st.error(derr)
    for d in sorted(docs or [], key=lambda d: d["date"]):
        with st.expander(f"{d['title']} · {d['doc_id']} · {d['type']} · {d['date']}"):
            for s in d["sections"]: st.markdown(f"**Section {s['section']} {s['heading']}** <small>(p.{s['page']})</small>  \n{s['text']}", unsafe_allow_html=True)

else:
    st.markdown('<div class="title">System</div><div class="sub">Live status of each moving part and the raw A2A traffic.</div>', unsafe_allow_html=True)
    if st.button("Reload document index (API + A2A Specialist)"):
        res_rel, rel_err = api("POST", "/api/reload")
        if rel_err: st.error(rel_err)
        else: st.success(f"Reloaded {res_rel['passages']} passages across {res_rel['documents']} documents.")
    st.json(health)
    st.markdown("##### A2A exchanges with the Policy Specialist")
    log, lerr = api("GET", "/api/a2a-log")
    if lerr: st.error(lerr)
    elif not log: st.info("No A2A exchanges yet.")
    for x in (log or [])[:10]:
        with st.expander(f"{x['ts']} · {x['ticket_id']} · {x['latency_ms']} ms · specialist pid {x['specialist_pid']}"):
            st.write(x["response_summary"]); st.json({"request": x["request"], "agent_card": x["agent_card"], "task_id": x["task_id"], "status": x["response_status"]})
