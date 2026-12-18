"""Prove an approved reply really arrived in the test inbox (IMAP). Usage: python scripts/verify_email.py TKT-0001"""
import json, sys
from pathlib import Path

if len(sys.argv) < 2 or not sys.argv[1].strip():
    print("Usage: python scripts/verify_email.py <TICKET_ID>  (e.g. TKT-0001)", file=sys.stderr)
    sys.exit(2)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from helpdesk.emailer import check_receipt  # noqa: E402

r = check_receipt(sys.argv[1].strip())
print(json.dumps(r, indent=2))
sys.exit(0 if r["found"] else 1)
