"""Starts the dashboard: ``uv run nightshift`` or ``python -m nightshift``."""

from __future__ import annotations

import argparse
import socket
import threading
import time
import webbrowser

import uvicorn


def free_port(wanted: int) -> int:
    """The wanted port, or the next one nobody is using."""
    for port in range(wanted, wanted + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise SystemExit("No free port found; pass --port")


def open_when_ready(address: str, port: int) -> None:
    """Open the browser once the server answers, so a slow start never shows an error page."""
    for _ in range(300):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if probe.connect_ex(("127.0.0.1", port)) == 0:
                webbrowser.open(address)
                return
        time.sleep(0.2)


def main() -> None:
    parser = argparse.ArgumentParser(prog="nightshift", description=__doc__)
    parser.add_argument("--port", type=int, default=8321)
    parser.add_argument("--no-browser", action="store_true", help="do not open a browser window")
    args = parser.parse_args()

    from nightshift.web.server import create_app  # slow import, so --help stays instant

    port = free_port(args.port)
    address = f"http://127.0.0.1:{port}"
    print(f"Nightshift is running at {address}  (Ctrl+C to stop)", flush=True)
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(address, port), daemon=True).start()
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
