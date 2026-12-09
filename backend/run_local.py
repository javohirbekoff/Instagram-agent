"""Run the app locally (Windows-safe).

On Windows, psycopg's async driver cannot use the default ProactorEventLoop, so we start
uvicorn on a SelectorEventLoop. On Linux/macOS (and on Railway) this is a plain uvicorn run.

Usage:  python run_local.py            (http://localhost:8000)
        set PORT=9000 && python run_local.py
"""

from __future__ import annotations

import asyncio
import os
import sys

import uvicorn


def main() -> None:
    config = uvicorn.Config(
        "app.main:app",
        host="127.0.0.1",
        port=int(os.environ.get("PORT", "8000")),
        log_level="info",
    )
    server = uvicorn.Server(config)
    print(f"XASAN AI SOCIAL MANAGER -> http://localhost:{config.port}  (to'xtatish: Ctrl+C)")
    if sys.platform == "win32":
        asyncio.run(server.serve(), loop_factory=asyncio.SelectorEventLoop)
    else:
        asyncio.run(server.serve())


if __name__ == "__main__":
    main()
