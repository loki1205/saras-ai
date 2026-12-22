"""Run the web app inside the daemon's event loop, on 127.0.0.1 only."""

from __future__ import annotations

import asyncio

import uvicorn

from ..logs import log
from .app import WebContext, create_app

HOST = "127.0.0.1"  # never anything else: the page is for the owner's own computer


class WebServer:
    def __init__(self, ctx: WebContext, port: int):
        self.ctx, self.requested_port = ctx, port
        self.port = 0
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task | None = None

    async def start(self) -> int:
        config = uvicorn.Config(create_app(self.ctx), host=HOST, port=self.requested_port, log_level="warning", access_log=False)
        self._server = uvicorn.Server(config)
        self._server.install_signal_handlers = lambda: None  # the daemon owns Ctrl-C
        self._task = asyncio.create_task(self._server.serve())
        while not self._server.started:
            if self._task.done():
                self._task.result()
                raise RuntimeError("the web server stopped while starting")
            await asyncio.sleep(0.02)
        self.port = self._server.servers[0].sockets[0].getsockname()[1]
        log.info("Saras page: http://localhost:%d", self.port)
        return self.port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._task is not None:
            await asyncio.gather(self._task, return_exceptions=True)
