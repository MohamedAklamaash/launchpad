"""Mail sink for the e2e stack: an SMTP server (implicit TLS, any login accepted) that keeps what it
receives, and a small HTTP API the suite reads. Nothing is ever relayed.

  SMTP   :465   (the notification service always connects with implicit TLS)
  GET    :8025/messages[?to=addr]   -> [{id, to, subject, text, html, date}]
  DELETE :8025/messages             -> clears everything
"""
import asyncio
import json
import ssl
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Lock, Thread
from urllib.parse import parse_qs, urlparse

MESSAGES = []
LOCK = Lock()


def store(raw):
    msg = BytesParser(policy=policy.default).parsebytes(raw)
    text = msg.get_body(preferencelist=("plain",))
    html = msg.get_body(preferencelist=("html",))
    with LOCK:
        MESSAGES.append(
            {
                "id": len(MESSAGES) + 1,
                "to": [a.addr_spec.lower() for a in msg["To"].addresses] if msg["To"] else [],
                "subject": str(msg["Subject"] or ""),
                "text": text.get_content() if text else "",
                "html": html.get_content() if html else "",
                "date": str(msg["Date"] or ""),
            }
        )


async def smtp(reader, writer):
    async def say(line):
        writer.write(line.encode() + b"\r\n")
        await writer.drain()

    await say("220 mailsink ESMTP")
    try:
        while True:
            raw = await reader.readline()
            if not raw:
                return
            line = raw.decode(errors="replace").strip()
            verb = line.split(" ", 1)[0].upper()
            if verb in ("EHLO", "HELO"):
                writer.write(b"250-mailsink\r\n250-AUTH PLAIN LOGIN\r\n250 8BITMIME\r\n")
                await writer.drain()
            elif verb == "AUTH":
                parts = line.split()
                if parts[1].upper() == "LOGIN" and len(parts) == 2:
                    await say("334 VXNlcm5hbWU6")
                    await reader.readline()
                    await say("334 UGFzc3dvcmQ6")
                    await reader.readline()
                elif len(parts) == 2:
                    await say("334 ")
                    await reader.readline()
                await say("235 ok")
            elif verb in ("MAIL", "RCPT", "RSET", "NOOP"):
                await say("250 ok")
            elif verb == "DATA":
                await say("354 go")
                body = b""
                while True:
                    chunk = await reader.readline()
                    if chunk == b".\r\n" or not chunk:
                        break
                    body += chunk[1:] if chunk.startswith(b"..") else chunk
                store(body)
                await say("250 queued")
            elif verb == "QUIT":
                await say("221 bye")
                return
            else:
                await say("502 not implemented")
    finally:
        writer.close()


class Api(BaseHTTPRequestHandler):
    def reply(self, code, payload):
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        url = urlparse(self.path)
        if url.path != "/messages":
            return self.reply(404, {})
        want = parse_qs(url.query).get("to", [None])[0]
        with LOCK:
            found = [m for m in MESSAGES if want is None or want.lower() in m["to"]]
        self.reply(200, found)

    def do_DELETE(self):
        with LOCK:
            MESSAGES.clear()
        self.reply(200, {})

    def log_message(self, *_):
        pass


async def main():
    Thread(target=ThreadingHTTPServer(("0.0.0.0", 8025), Api).serve_forever, daemon=True).start()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain("/mail/tls.crt", "/mail/tls.key")
    server = await asyncio.start_server(smtp, "0.0.0.0", 465, ssl=ctx)
    async with server:
        await server.serve_forever()


asyncio.run(main())
