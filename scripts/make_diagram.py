"""Render docs/workflow_diagram.png (also see docs/workflow.mmd for the Mermaid source)."""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import FancyBboxPatch

fig, ax = plt.subplots(figsize=(16, 9)); ax.set_xlim(0, 160); ax.set_ylim(0, 90); ax.axis("off")
C = {"n8n": "#F0A202", "lg": "#0E5C4A", "crew": "#2F6FBF", "a2a": "#7B5EA7", "human": "#C8372D", "rag": "#6C7A89"}
def box(x, y, w, h, t, c, tc="white", fs=10):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle="round,pad=0.4,rounding_size=1.5", fc=c, ec="none"))
    ax.text(x + w / 2, y + h / 2, t, ha="center", va="center", color=tc, fontsize=fs, fontweight="bold", wrap=True)
def arrow(x1, y1, x2, y2, t="", ls="-"):
    ax.annotate("", (x2, y2), (x1, y1), arrowprops=dict(arrowstyle="-|>", color="#333", lw=1.6, ls=ls))
    if t: ax.text((x1 + x2) / 2, (y1 + y2) / 2 + 1.6, t, ha="center", fontsize=8, color="#333")
ax.text(80, 87, "Campus Helpdesk Assistant - workflow", ha="center", fontsize=16, fontweight="bold")
box(2, 62, 20, 10, "Student enquiry\n(webhook / dashboard)", "#444")
box(28, 62, 22, 10, "n8n WF1\nEnquiry intake\n(trigger + log)", C["n8n"], "black")
box(58, 62, 22, 10, "FastAPI backend\nPOST /api/enquiries", "#222")
box(88, 62, 66, 10, "LangGraph  (shared state + routing)", C["lg"])
steps = [("classify\nEnquiry Agent", C["crew"]), ("retrieve\nRAG / BM25", C["rag"]), ("a2a_consult\nmessage/send", C["a2a"]),
         ("crew\nPolicy + Reviewer", C["crew"]), ("ground check\n(loop back once)", C["lg"]), ("conflict\ncheck", C["lg"])]
for i, (t, c) in enumerate(steps):
    box(86 + i * 12, 42, 10.4, 12, t, c, fs=6.6)
    if i: arrow(86 + (i - 1) * 12 + 10.9, 48, 86 + i * 12 - 0.5, 48)
arrow(120, 62, 120, 54.8)
ax.annotate("", (86 + 3 * 12 + 5, 41.2), (86 + 4 * 12 + 5, 41.2), arrowprops=dict(arrowstyle="-|>", connectionstyle="arc3,rad=0.9", color="#C8372D", lw=1.3, ls="--"))
ax.text(122, 36, "retry once", fontsize=8, color="#C8372D", ha="center")
arrow(22.4, 67, 27.6, 67); arrow(50.4, 67, 57.6, 67); arrow(80.4, 67, 87.6, 67)
box(133, 22, 25, 11, "route:\nescalate_to_staff |\nqueue_for_approval", C["lg"], fs=8.5)
arrow(157, 48, 157, 34); ax.plot([154.5,157],[48,48],color="#333",lw=1.6)
box(58, 22, 30, 14, "Policy Specialist\n(A2A server, separate process :9001)\nAgent Card + JSON-RPC\nown RAG index", C["a2a"], fs=8.5)
arrow(98, 41.8, 80, 36.5, "A2A over HTTP", "--"); arrow(80, 36.5, 98.4, 42.1, "", "--")
box(88, 4, 36, 12, "Staff approval desk (human in the loop)\nedit · rule on conflicts · approve / reject", C["human"], fs=9)
arrow(133, 24, 124.4, 14); ax.text(139, 17, "pending_approval", fontsize=8, ha="center")
box(28, 4, 50, 12, "Backend /approve  ->  n8n WF2 webhook\nSend Email (SMTP) -> callback status", C["n8n"], "black", fs=9)
arrow(88, 10, 78.5, 10, "approved")
box(2, 4, 20, 12, "Test inbox\n(real email)", "#444"); arrow(28, 10, 22.5, 10)
box(2, 24, 20, 12, "IMAP check\nverify receipt", "#444"); arrow(12, 16.5, 12, 23.5, "", "--")
ax.text(80, 80, "RAG over college documents - every statement cites document, section and page", ha="center", fontsize=10, style="italic", color="#444")
plt.savefig("docs/workflow_diagram.png", dpi=140, bbox_inches="tight", facecolor="white")
