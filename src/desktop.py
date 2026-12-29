"""Child process for a Windows desktop host. Stdout is a private readiness pipe."""

import asyncio
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import sys
from threading import Thread

import uvicorn


def launch():
    os.environ["AISTUDY_PROFILE"] = "desktop"
    sys.dont_write_bytecode = True
    pipe = sys.stdout
    sys.stdout = sys.stderr  # Keep library diagnostics out of the handshake.
    from helpers.config import get_settings

    logs = get_settings().data_root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(logs / "backend.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    logging.basicConfig(handlers=[handler], level=logging.WARNING, force=True)
    try:
        from main import app
    except Exception:
        logging.exception("Backend imports failed")
        raise

    class DesktopServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if self.should_exit:
                return
            port = self.servers[0].sockets[0].getsockname()[1]
            payload = {"port": port, "token": app.state.launch_token}
            print(json.dumps(payload), file=pipe, flush=True)
            # Closing the parent's redirected stdin also handles unexpected host exit.
            Thread(target=self.watch_parent, daemon=True).start()

        def watch_parent(self):
            try:
                while os.read(sys.stdin.fileno(), 1):
                    pass
            except (OSError, ValueError):
                pass
            self.should_exit = True

    config = uvicorn.Config(app, host="127.0.0.1", port=0, proxy_headers=False, access_log=False,
                            ws="none", log_config=None, lifespan="on")
    server = DesktopServer(config)
    asyncio.run(server.serve())
    if not server.started:
        raise SystemExit(1)


if __name__ == "__main__":
    launch()
