"""Run with: pytest -q   (spawns the A2A specialist as a separate process automatically)"""
import os
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["DB_PATH"] = str(Path(tempfile.mkdtemp()) / "t.db")
os.environ["DATA_DIR"] = tempfile.mkdtemp()
os.environ["LLM_MODEL"] = ""
os.environ["SPECIALIST_URL"] = "http://127.0.0.1:9091"


@pytest.fixture(scope="module")
def specialist():
    env = os.environ.copy()
    env["SPECIALIST_URL"] = "http://127.0.0.1:9091"
    p = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "specialist.server:app", "--port", "9091"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(40):
        try:
            if httpx.get("http://127.0.0.1:9091/health", timeout=1).status_code == 200:
                break
        except Exception:
            time.sleep(0.25)
    yield p
    p.terminate()
    try:
        p.wait(timeout=3)
    except Exception:
        p.kill()


def test_conflict_detection():
    from helpdesk.rag import Index, load_corpus, find_conflicts
    from helpdesk.config import DOCS_DIR

    ix = Index(load_corpus(DOCS_DIR))
    c = find_conflicts([h["passage"] for h in ix.search("overdue library fine", k=4)])
    assert c and c[0]["unit"] == "Rs" and c[0]["proposed_governing"] == "CIR-2025-14"


def test_rag_bom_and_plain_text(tmp_path):
    from helpdesk.rag import load_corpus

    f1 = tmp_path / "bom_policy.txt"
    f1.write_text("\ufeffDOC-ID: TEST-1\nTITLE: Test Policy\nTYPE: policy\nDATE: 2026-01-01\nTOPICS: fees\n\n"
                  "section 1.1 Overview\nStudents must pay Rs 200 for late registration.\n", encoding="utf-8")
    f2 = tmp_path / "plain.md"
    f2.write_text("DOC-ID: PLAIN-1\nTITLE: Plain Note\n\nHostel gates close at 10 PM.\n", encoding="utf-8")
    ps = load_corpus(tmp_path)
    assert len(ps) == 2
    assert ps[0].doc_id == "TEST-1" and ps[0].section == "1.1"
    assert ps[1].doc_id == "PLAIN-1" and "Hostel gates" in ps[1].text


def test_reviewer_corrects_promises_and_ungrounded_numbers():
    from helpdesk.agents import reviewer_agent, _json_from

    cites = [{"n": 1, "text": "A late fee of Rs 50 per day is charged."}]
    body = "Here is what the college documents say:\n• Your late fee will be waived. [1]\n• A late fee of Rs 999 per day is charged. [1]"
    r = reviewer_agent(body, cites, exceptional=True)
    assert "will be waived" not in r["final_body"] and r["corrections"]
    assert "does not grant" in r["final_body"]
    assert any("999" in u["why"] for u in r["unsupported"])

    assert _json_from("```json\n{\"need\": \"ok\"}\n```") == {"need": "ok"}
    assert _json_from("Here is output: {\"a\": 1} extra {bad}") == {"a": 1}
    assert _json_from("no json here") == {}


def test_store_concurrent_ticket_ids():
    from helpdesk import store

    with ThreadPoolExecutor(max_workers=6) as ex:
        ids = list(ex.map(lambda i: store.create_ticket(f"User {i}", "u@example.com", f"Question {i}?"), range(12)))
    assert len(ids) == len(set(ids)) == 12


def test_specialist_jsonrpc_and_reload(specialist):
    base = "http://127.0.0.1:9091"
    assert httpx.get(f"{base}/.well-known/agent-card.json").status_code == 200
    assert httpx.post(f"{base}/reload").json()["ok"] is True
    assert httpx.post(base, content="not-json").json()["error"]["code"] == -32700
    assert httpx.post(base, json={"jsonrpc": "1.0", "id": "1", "method": "x"}).json()["error"]["code"] == -32600
    assert httpx.post(base, json={"jsonrpc": "2.0", "id": "1", "method": "nope"}).json()["error"]["code"] == -32601
    assert httpx.post(base, json={"jsonrpc": "2.0", "id": "1", "method": "tasks/get", "params": {"id": "missing"}}).json()["error"]["code"] == -32001


def test_end_to_end_with_real_a2a(specialist):
    from helpdesk import store, graph

    tid = store.create_ticket("T", "t@example.com", "How do I get a refund if I withdraw?")
    t = graph.process(tid, "How do I get a refund if I withdraw?")
    assert t["status"] == "pending_approval" and t["priority"] == "routine" and t["citations"]
    assert t["a2a"]["response_status"] == "completed"

    tid = store.create_ticket("T", "t@example.com", "What is the fine for an overdue library book?")
    t = graph.process(tid, "What is the fine for an overdue library book?")
    assert t["priority"] == "escalated" and t["conflicts"]

    tid = store.create_ticket("T", "t@example.com", "What are the canteen menu timings?")
    t = graph.process(tid, "What are the canteen menu timings?")
    assert t["priority"] == "escalated" and not t["citations"]


def test_fastapi_api_workflow(specialist):
    from helpdesk.api import app

    client = TestClient(app)
    h = client.get("/api/health").json()
    assert h["api"] is True and h["specialist"]["up"] is True and h["passages"] > 0
    assert client.post("/api/reload").json()["ok"] is True
    assert client.get("/api/documents").status_code == 200
    assert len(client.get("/api/search", params={"q": "library fine"}).json()) > 0

    # Routine enquiry + approval (dry_run)
    r1 = client.post("/api/enquiries", json={"student_name": "Meena", "student_email": "m@example.com",
                                             "question": "How do I get a refund if I withdraw from the college?"})
    assert r1.status_code == 200
    tid1 = r1.json()["ticket_id"]
    ap1 = client.post(f"/api/tickets/{tid1}/approve", json={"approver": "Dr. Rao", "note": ""})
    assert ap1.status_code == 200 and ap1.json()["status"] == "approved"
    assert ap1.json()["email_status"] == "dry_run"

    # Conflict enquiry: must reject approval without ruling, then succeed with ruling + note
    r2 = client.post("/api/enquiries", json={"student_name": "Rohit", "student_email": "r@example.com",
                                             "question": "What is the fine for an overdue library book?"})
    tid2 = r2.json()["ticket_id"]
    assert client.post(f"/api/tickets/{tid2}/approve", json={"approver": "Dr. Rao", "note": "ok"}).status_code == 422
    assert client.post(f"/api/tickets/{tid2}/approve", json={"approver": "Dr. Rao", "note": "ok", "rulings": {"99": "CIR-2025-14"}}).status_code == 422
    ap2 = client.post(f"/api/tickets/{tid2}/approve", json={"approver": "Dr. Rao", "note": "Circular applies.", "rulings": {"0": "CIR-2025-14"}})
    assert ap2.status_code == 200
    assert "✔ Confirmed by Dr. Rao" in ap2.json()["final_answer"]

    # Missing evidence rejection
    r3 = client.post("/api/enquiries", json={"student_name": "Sam", "student_email": "s@example.com",
                                             "question": "What are the canteen menu timings?"})
    tid3 = r3.json()["ticket_id"]
    rj = client.post(f"/api/tickets/{tid3}/reject", json={"approver": "Dr. Rao", "note": "Out of scope"})
    assert rj.status_code == 200 and rj.json()["status"] == "rejected"
    assert client.get("/api/stats").json()["total"] >= 3


def test_dashboard_pages_render(specialist):
    from streamlit.testing.v1 import AppTest
    from helpdesk import config as cfg

    api_proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "helpdesk.api:app", "--port", "8091"],
        cwd=ROOT,
        env=os.environ.copy(),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(40):
            try:
                if httpx.get("http://127.0.0.1:8091/api/health", timeout=1).status_code == 200:
                    break
            except Exception:
                time.sleep(0.25)
        old_backend = cfg.BACKEND_URL
        cfg.BACKEND_URL = "http://127.0.0.1:8091"
        os.environ["BACKEND_URL"] = "http://127.0.0.1:8091"
        at = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=15)
        at.run()
        assert not at.exception
        for label in ["Ask a question", "Approval desk", "Ticket history", "Knowledge base", "System", "Command centre"]:
            at.sidebar.radio[0].set_value(label).run()
            assert not at.exception, f"Exception on dashboard page {label}: {at.exception}"
        # Also test Command centre / Approval desk / Ticket history / System with populated tickets
        for q in ["What is the fine for an overdue library book?", "How do I get a refund if I withdraw from the college?"]:
            httpx.post("http://127.0.0.1:8091/api/enquiries",
                       json={"student_name": "Tester", "student_email": "t@example.com", "question": q, "source": "test"}, timeout=30)
        for label in ["Command centre", "Approval desk", "Ticket history", "System"]:
            at.sidebar.radio[0].set_value(label).run()
            assert not at.exception, f"Exception with populated data on {label}: {at.exception}"
        cfg.BACKEND_URL = old_backend
    finally:
        api_proc.terminate()
        try:
            api_proc.wait(timeout=3)
        except Exception:
            api_proc.kill()


def test_run_all_check_mode(tmp_path):
    env = os.environ.copy()
    env["DB_PATH"] = str(tmp_path / "run_all_test.db")
    env["DATA_DIR"] = str(tmp_path / "data")
    res = subprocess.run(
        [sys.executable, "run_all.py", "--specialist-port", "9096", "--api-port", "8096", "--dashboard-port", "8596", "--check", "--seed"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res.returncode == 0, f"run_all --check failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}"
    assert "[ok] Policy Specialist (A2A)" in res.stdout
    assert "[ok] Backend API" in res.stdout
    assert "[ok] Dashboard" in res.stdout
    assert "TKT-0001" in res.stdout
