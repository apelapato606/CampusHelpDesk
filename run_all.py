"""Start the A2A specialist, backend API, and Streamlit dashboard cleanly.

Usage:
  python run_all.py
  python run_all.py --specialist-port 9001 --api-port 8000 --dashboard-port 8501 --seed
"""
from __future__ import annotations
import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from helpdesk import config as cfg  # noqa: E402


def _port_in_use(host: str, port: int) -> bool:
    check_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((check_host, port)) == 0


def _wait_ready(name: str, proc: subprocess.Popen, url: str | None, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        rc = proc.poll()
        if rc is not None:
            raise RuntimeError(f"{name} exited early with code {rc}.")
        if url is None:
            time.sleep(0.5)
            if proc.poll() is None:
                return
        else:
            try:
                if httpx.get(url, timeout=1.5).status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.4)
    raise RuntimeError(f"{name} did not become ready at {url} within {timeout_s:.0f}s.")


def _stop_all(procs: list[tuple[str, subprocess.Popen]]) -> None:
    for _, p in reversed(procs):
        if p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass
    for _, p in reversed(procs):
        if p.poll() is None:
            try:
                p.wait(timeout=5)
            except Exception:
                try:
                    p.kill()
                except OSError:
                    pass


def main(argv: list[str] | None = None) -> int:
    def_spec_host, def_spec_port = cfg.url_host_port(cfg.SPECIALIST_URL, "127.0.0.1", 9001)
    def_api_host, def_api_port = cfg.url_host_port(cfg.BACKEND_URL, "127.0.0.1", 8000)

    ap = argparse.ArgumentParser(description="Run Campus Helpdesk stack (Specialist A2A + FastAPI + Streamlit).")
    ap.add_argument("--host", default=def_api_host, help="Bind host for services (default from .env or 127.0.0.1)")
    ap.add_argument("--specialist-port", type=int, default=def_spec_port, help="Policy Specialist A2A port")
    ap.add_argument("--api-port", type=int, default=def_api_port, help="Backend API port")
    ap.add_argument("--dashboard-port", type=int, default=8501, help="Streamlit dashboard port")
    ap.add_argument("--no-dashboard", action="store_true", help="Run only Specialist + Backend API")
    ap.add_argument("--reload", action="store_true", help="Enable uvicorn auto-reload for development")
    ap.add_argument("--seed", action="store_true", help="Seed 6 sample demo enquiries once services are up")
    ap.add_argument("--check", action="store_true", help="Start services, verify health endpoints, then exit")
    args = ap.parse_args(argv)

    client_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    spec_url = f"http://{client_host}:{args.specialist_port}"
    api_url = f"http://{client_host}:{args.api_port}"

    ports = [("Policy Specialist (A2A)", args.specialist_port), ("Backend API", args.api_port)]
    if not args.no_dashboard:
        ports.append(("Dashboard", args.dashboard_port))
    busy = [(name, port) for name, port in ports if _port_in_use(args.host, port)]
    if busy:
        details = ", ".join(f"{name} (:{port})" for name, port in busy)
        print(f"[error] Port(s) already in use: {details}. Stop existing processes or pass custom --*-port flags.", file=sys.stderr)
        return 1

    env = os.environ.copy()
    env["SPECIALIST_URL"] = spec_url
    env["BACKEND_URL"] = api_url
    env.setdefault("PYTHONUNBUFFERED", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")

    py = sys.executable
    reload_flag = ["--reload"] if args.reload else []
    specs = [
        ("Policy Specialist (A2A)", [py, "-m", "uvicorn", "specialist.server:app", "--host", args.host, "--port", str(args.specialist_port), *reload_flag],
         f"{spec_url}/health"),
        ("Backend API", [py, "-m", "uvicorn", "helpdesk.api:app", "--host", args.host, "--port", str(args.api_port), *reload_flag],
         f"{api_url}/api/health"),
    ]
    if not args.no_dashboard:
        specs.append((
            "Dashboard",
            [py, "-m", "streamlit", "run", "dashboard/app.py",
             "--server.address", args.host, "--server.port", str(args.dashboard_port), "--server.headless", "true"],
            f"http://{client_host}:{args.dashboard_port}/_stcore/health",
        ))

    running: list[tuple[str, subprocess.Popen]] = []

    def _sig(*_):
        raise KeyboardInterrupt()

    signal.signal(signal.SIGTERM, _sig)

    try:
        for name, cmd, url in specs:
            p = subprocess.Popen(cmd, cwd=str(ROOT), env=env)
            running.append((name, p))
            _wait_ready(name, p, url)
            print(f"[ok] {name}")

        if args.seed:
            seed_proc = subprocess.run([py, str(ROOT / "scripts" / "seed_demo.py")], cwd=str(ROOT), env=env, check=False)
            if seed_proc.returncode != 0:
                print(f"[warn] seed_demo.py exited with code {seed_proc.returncode}", file=sys.stderr)

        dash_msg = f"Dashboard: http://{client_host}:{args.dashboard_port}   " if not args.no_dashboard else ""
        print(f"\n{dash_msg}API docs: {api_url}/docs   Specialist card: {spec_url}/.well-known/agent-card.json")
        if args.check:
            return 0
        print("Ctrl+C to stop.")
        while True:
            for name, p in running:
                rc = p.poll()
                if rc is not None:
                    print(f"\n[error] {name} stopped unexpectedly (exit code {rc}). Shutting down.", file=sys.stderr)
                    return rc or 1
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopping services...")
        return 0
    except Exception as exc:
        print(f"[error] {exc}", file=sys.stderr)
        return 1
    finally:
        _stop_all(running)


if __name__ == "__main__":
    raise SystemExit(main())
