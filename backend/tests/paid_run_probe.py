"""A stand-in "tool" for tests/test_paid_run.py: tries one outside connection and prints what happened (TEST-NET-1,
an address that routes nowhere: nothing is ever reached)."""
import socket


def main() -> None:
    try:
        socket.create_connection(("192.0.2.1", 443), timeout=0.5).close()
        print("PROBE connected")
    except OSError as e:
        print(f"PROBE {type(e).__name__}")
