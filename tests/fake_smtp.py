"""A tiny SMTP server for tests: records messages, can fail the first N connections or reject the login."""

import asyncio
import base64
from email import message_from_bytes, policy


class FakeSMTP:
    def __init__(self, fail_first: int = 0, password: str = "app-password-123"):
        self.fail_first, self.password = fail_first, password
        self.connections = 0
        self.messages = []  # parsed EmailMessage objects
        self.logins: list[tuple[str, str]] = []
        self.server = None
        self.port = 0

    async def start(self):
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    async def _handle(self, r, w):
        self.connections += 1
        if self.connections <= self.fail_first:
            w.write(b"421 service not available\r\n")
            await w.drain()
            w.close()
            return

        async def say(line):
            w.write(line.encode() + b"\r\n")
            await w.drain()

        await say("220 fake ESMTP")
        user = None
        try:
            while line := await r.readline():
                cmd = line.decode().strip()
                up = cmd.upper()
                if up.startswith("EHLO"):
                    w.write(b"250-fake\r\n250 AUTH PLAIN LOGIN\r\n")
                    await w.drain()
                elif up.startswith("AUTH PLAIN"):
                    _, user, pw = base64.b64decode(cmd.split()[2]).decode().split("\0")
                    self.logins.append((user, pw))
                    await say("235 ok" if pw == self.password else "535 5.7.8 bad credentials")
                elif up.startswith("AUTH"):
                    await say("535 5.7.8 bad credentials")
                elif up.startswith("MAIL") or up.startswith("RCPT"):
                    await say("250 ok")
                elif up == "DATA":
                    await say("354 go")
                    data = b""
                    while True:
                        ln = await r.readline()
                        if ln == b".\r\n":
                            break
                        data += ln
                    self.messages.append(message_from_bytes(data, policy=policy.default))
                    await say("250 queued")
                elif up == "QUIT":
                    await say("221 bye")
                    break
                else:
                    await say("250 ok")
        finally:
            w.close()
