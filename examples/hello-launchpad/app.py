"""A one-file web app for a first Launchpad deploy. Python standard library only."""
import html
import json
import os
import socket
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Change this and push to see a new deploy; roll back from the dashboard to see it return.
VERSION = "v1"

STARTED = time.time()
MESSAGE = os.environ.get("APP_MESSAGE", "Hello from Launchpad")


def page() -> bytes:
    rows = {
        "Version": VERSION,
        "Message (APP_MESSAGE env var)": MESSAGE,
        "Container": socket.gethostname(),
        "Region": os.environ.get("AWS_REGION", "unknown"),
        "Up for": f"{int(time.time() - STARTED)} s",
    }
    body = "".join(f"<tr><th>{html.escape(k)}</th><td>{html.escape(v)}</td></tr>" for k, v in rows.items())
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>hello-launchpad</title>
<style>
body{{font:16px/1.5 system-ui,sans-serif;max-width:40rem;margin:3rem auto;padding:0 1rem;color:#111;background:#fafafa}}
h1{{font-size:1.6rem}} table{{border-collapse:collapse;width:100%}}
th,td{{text-align:left;padding:.5rem;border-bottom:1px solid #ddd}} th{{width:45%;color:#555;font-weight:500}}
</style></head>
<body><h1>{html.escape(MESSAGE)}</h1>
<p>Built and running in your own AWS account.</p>
<table>{body}</table>
<p><a href="healthz">healthz</a></p>
</body></html>""".encode()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        if path.endswith("/healthz") or path == "healthz":
            self._send(200, "application/json", json.dumps({"ok": True, "version": VERSION}).encode())
        else:
            self._send(200, "text/html; charset=utf-8", page())

    def do_HEAD(self):
        self._send(200, "text/plain", b"")

    def _send(self, status, content_type, payload):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(payload)

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    print(f"hello-launchpad {VERSION} listening on 0.0.0.0:{port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
