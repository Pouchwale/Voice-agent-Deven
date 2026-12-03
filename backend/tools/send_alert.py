"""Send one alert now, through the channels set in backend/.env (WS4a of the P0 plan).

ops/heer-supervisor.ps1 runs this when the backend itself can't send anything: it does not start, or the ngrok tunnel
keeps failing. The backend reports its own restarts when it is up again (services/alerts.py).

    python tools/send_alert.py backend_down "Heer's backend has failed to start 3 times in a row." --severity error

Prints how each channel went. Exit code 0: sent, or nothing to send through (no channel set, or ALERTS_ENABLED=false);
1: every channel failed."""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.services import alerts  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Send one alert now through the channels in backend/.env.")
    parser.add_argument("kind", help="e.g. backend_down, tunnel_down, tunnel_restarted")
    parser.add_argument("text", help="what happened and what to do (no customer details)")
    parser.add_argument("--severity", default="error", choices=("error", "warning", "info"))
    args = parser.parse_args(argv)
    results = asyncio.run(alerts.send_now(args.kind[:40], args.text, args.severity))
    if results is None:
        print("not sent: alerts are switched off (ALERTS_ENABLED=false)")
        return 0
    if not results:
        print("not sent: no alert channel is set (recorded in the alerts table only)")
        return 0
    for channel, result in results.items():
        print(f"{channel}: {result}")
    return 0 if any(r == "sent" for r in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
