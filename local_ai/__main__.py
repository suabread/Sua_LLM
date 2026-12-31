"""Run via python -m local_ai. All control and inference stay on loopback."""

import argparse
import asyncio
from pathlib import Path
import secrets
import webbrowser

import httpx
import uvicorn
from fastapi import HTTPException, Request

from .app import ROOT, create_app, load_store
from .providers import take_environment_keys


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    url = f"http://127.0.0.1:{args.port}"
    control = args.data_dir / f".control-{args.port}"
    async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=3) as client:
        try:
            response = await client.get("/api/status")
        except httpx.ConnectError:
            if args.stop:
                print("Sua is not running.")
                return
        else:
            if not response.is_success or response.json().get("app") != "Sua_LLM":
                raise SystemExit(f"Port {args.port} is already in use.")
            if args.stop:
                stopped = await client.post("/api/stop", json={},
                                            headers={"X-Sua-Control": control.read_text("ascii")})
                stopped.raise_for_status()
                print("Stopping Sua.")
            elif not args.no_browser:
                webbrowser.open(url)
            return

    keys = take_environment_keys()
    app = create_app(store=load_store(args.data_dir / "sua.sqlite3"), provider_keys=keys)
    config = uvicorn.Config(app, host="127.0.0.1", port=args.port, access_log=False,
                            proxy_headers=False, timeout_graceful_shutdown=10)
    server = uvicorn.Server(config)
    key = secrets.token_hex(32)

    @app.post("/api/stop")
    async def stop(request: Request):
        if not secrets.compare_digest(request.headers.get("x-sua-control", ""), key):
            raise HTTPException(403)
        server.should_exit = True
        return {"ok": True}

    async def started():
        while not server.started:
            await asyncio.sleep(0.1)
        control.write_text(key, encoding="ascii")
        if not args.no_browser:
            webbrowser.open(url)

    opening = asyncio.create_task(started())
    try:
        await server.serve()
    finally:
        opening.cancel()
        if control.exists() and control.read_text("ascii") == key:
            control.unlink()


if __name__ == "__main__":
    asyncio.run(main())
