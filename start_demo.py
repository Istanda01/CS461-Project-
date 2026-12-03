"""Launch RoadScope locally with readiness checks and visible startup errors."""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

from check_project import check

ROOT = Path(__file__).resolve().parent
URL = "http://127.0.0.1:8501"


def healthy():
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(URL + "/api/health", timeout=1) as response:
            return response.status == 200
    except (OSError, ValueError):
        return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-browser", action="store_true")
    ap.add_argument("--check-only", action="store_true")
    args = ap.parse_args()

    result = check()
    if not result["ready"]:
        print("RoadScope cannot start. Run setup_demo.cmd if dependencies are missing.")
        print("\n".join(result["failures"]))
        return 1
    if args.check_only:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return 0

    runtime = ROOT / ".runtime"
    runtime.mkdir(exist_ok=True)
    temporary = runtime / "tmp"
    temporary.mkdir(exist_ok=True)
    env = os.environ.copy()
    env["TEMP"] = str(temporary)
    env["TMP"] = str(temporary)

    with socket.socket() as sock:
        occupied = sock.connect_ex(("127.0.0.1", 8501)) == 0
    if occupied:
        print("Port 8501 is already in use. Opening the existing local server.")
        if not args.no_browser:
            webbrowser.open(URL)
        return 0 if healthy() else 1

    cmd = [
        sys.executable,
        "-m",
        "uvicorn",
        "web_server:app",
        "--host",
        "127.0.0.1",
        "--port",
        "8501",
    ]

    print("Starting RoadScope. Keep this window open. Press Ctrl+C to stop.", flush=True)
    logpath = runtime / "server.log"
    with logpath.open("w", encoding="utf-8") as log:
        child = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(120):
                if child.poll() is not None:
                    break
                if healthy():
                    print("Ready: " + URL, flush=True)
                    if not args.no_browser:
                        webbrowser.open(URL)
                    return child.wait()
                time.sleep(0.5)
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=10)
            print("Server did not become ready. Log: " + str(logpath))
            print(logpath.read_text(encoding="utf-8", errors="replace")[-6000:])
            return 1
        except KeyboardInterrupt:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=10)
            print("RoadScope stopped.")
            return 0


if __name__ == "__main__":
    sys.exit(main())
