"""A stand-in "tool" for tests/test_paid_run*.py. With no argument it tries one outside connection (TEST-NET-1, an
address that routes nowhere) and prints what happened. With "openai" it does what a careless tool would: builds an
OpenAI client with a real-looking key and asks it something, sync and async, and prints where the answers came from."""
import asyncio
import socket
import sys


def main() -> None:
    if sys.argv[1:] == ["openai"]:
        import openai
        client = openai.OpenAI(api_key="sk-proj-looks-real-but-is-not")
        reply = client.chat.completions.create(model="gpt-4.1-mini", messages=[{"role": "user", "content": "hi"}])
        print("PROBE sync", type(client).__name__, bool(reply.choices[0].message.content))

        async def stream() -> str:
            c = openai.AsyncOpenAI(api_key="sk-proj-looks-real-but-is-not")
            s = await c.chat.completions.create(model="gpt-4.1-mini", stream=True,
                                                messages=[{"role": "user", "content": "hi"}])
            return type(c).__name__ + " " + "".join([ch.choices[0].delta.content async for ch in s if ch.choices])
        print("PROBE async", asyncio.run(stream())[:20])
        try:
            import httpx
            httpx.get("https://api.openai.com/v1/models", timeout=2)
            print("PROBE httpx connected")
        except Exception as e:  # noqa: BLE001
            print("PROBE httpx", type(e).__name__)
        return
    try:
        socket.create_connection(("192.0.2.1", 443), timeout=0.5).close()
        print("PROBE connected")
    except OSError as e:
        print(f"PROBE {type(e).__name__}")
