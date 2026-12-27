"""payments-api: the HTTP service that the checkout worker calls before each batch."""
import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/healthz" else 404)
        self.end_headers()
        self.wfile.write(b"ok" if self.path == "/healthz" else b"")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(json.dumps({"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "level": "info",
                      "msg": "payments-api ready"}), flush=True)
    HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
