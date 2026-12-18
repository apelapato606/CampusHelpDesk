"""Send a set of sample enquiries (same call n8n makes). Usage: python scripts/seed_demo.py"""
import sys
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from helpdesk import config as cfg  # noqa: E402

B = cfg.BACKEND_URL
QS = [("Asha Verma", "What is the minimum attendance required to write exams?"),
      ("Rohit Nair", "What is the fine for an overdue library book?"),
      ("Meena Iyer", "How do I get a refund if I withdraw from the college?"),
      ("Karan Shah", "How many days do I have to apply for revaluation?"),
      ("Divya Rao", "Will my late fee be waived? I was in hospital with a medical emergency."),
      ("Sam Joseph", "What are the canteen menu timings?")]

try:
    httpx.get(f"{B}/api/health", timeout=5).raise_for_status()
except Exception as exc:
    print(f"Cannot reach Campus Helpdesk API at {B}: {exc}\nStart the stack first with: python run_all.py", file=sys.stderr)
    sys.exit(1)

email = cfg.TEST_INBOX or "student@example.com"
for n, q in QS:
    resp = httpx.post(f"{B}/api/enquiries", json={"student_name": n, "student_email": email, "question": q, "source": "seed"}, timeout=120)
    resp.raise_for_status()
    r = resp.json()
    print(r["ticket_id"], r["priority"].ljust(9), r["topic"].ljust(13), q)
