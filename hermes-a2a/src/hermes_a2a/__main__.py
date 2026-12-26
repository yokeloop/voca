import argparse
import asyncio
import logging
import sys

from aiohttp import web

from hermes_a2a.server import create_app


async def serve(args: argparse.Namespace) -> None:
    app = create_app(args.upstream, args.public_url, args.session_key)
    runner = web.AppRunner(app, access_log=None, handler_cancellation=True)
    await runner.setup()
    site = web.TCPSite(runner, args.host, args.port)
    await site.start()
    port = runner.addresses[0][1]
    print(f"listening http://{args.host}:{port}", flush=True)
    try:
        await asyncio.Event().wait()
    finally:
        await runner.cleanup()


def main() -> None:
    parser = argparse.ArgumentParser(prog="hermes-a2a")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8644)
    parser.add_argument("--upstream", required=True)
    parser.add_argument("--public-url", required=True)
    parser.add_argument("--session-key", default="voca")
    args = parser.parse_args()
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    try:
        asyncio.run(serve(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
