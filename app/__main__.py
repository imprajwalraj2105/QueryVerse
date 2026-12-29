"""python -m app: starts QueryVerse on this computer and opens it in the browser."""
import os
import socket
import threading
import time
import webbrowser

import uvicorn


def free_port(first=8000):
    for port in range(first, first + 50):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit("No free port found between 8000 and 8049.")


def open_when_ready(port):
    for _ in range(120):
        try:
            socket.create_connection(("127.0.0.1", port), 0.5).close()
            webbrowser.open(f"http://localhost:{port}")
            return
        except OSError:
            time.sleep(0.5)


if __name__ == "__main__":
    port = free_port(int(os.getenv("PORT", "8000")))
    print(f"\n  QueryVerse: http://localhost:{port}\n  Keep this window open. Press Ctrl+C to stop.\n", flush=True)
    if not os.getenv("QUERYVERSE_NO_BROWSER"):
        threading.Thread(target=open_when_ready, args=(port,), daemon=True).start()
    uvicorn.run("app.main:app", host="127.0.0.1", port=port, log_level="warning")
