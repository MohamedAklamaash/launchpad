import http.server
import os
import sys

VERSION = os.environ.get("APP_VERSION", "unknown")
GREETING = os.environ.get("GREETING", "")


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = f"version={VERSION} greeting={GREETING} path={self.path}\n".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        print(f"served {self.path} as {VERSION}", flush=True)

    def log_message(self, *args):
        pass


port = int(os.environ.get("PORT", "8080"))
print(f"listening on {port} as {VERSION}", flush=True)
sys.stdout.flush()
http.server.ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
