"""A tiny webhook receiver using only the standard library (http.server, hmac). It checks VidPlate-Signature against
the raw body, answers 200 quickly, and on render.completed fetches the download links with quickstart.VidPlate.

    VIDPLATE_WEBHOOK_SECRET=whsec_... python webhook_server.py      listens on PORT (default 3000)

For production, put the same verify_signature() in your web framework (Flask, Django, FastAPI) and hand the work to
a queue. VidPlate must be able to reach the URL: deploy it, or use a tunnel while you test.
"""
import hashlib
import hmac
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from quickstart import DEFAULT_BASE_URL, VidPlate

TOLERANCE_SECONDS = 5 * 60


def verify_signature(raw_body, header, secrets, tolerance=TOLERANCE_SECONDS, now=None):
    """VidPlate-Signature: t=<unix seconds>,v1=<hex HMAC-SHA256 of "{t}.{raw body}">. During a secret rotation the
    header has two v1 values, and `secrets` may be a list (new and previous)."""
    timestamp, signatures = None, []
    for part in (header or "").split(","):
        name, _, value = part.strip().partition("=")
        if name == "t" and value.isdigit():
            timestamp = int(value)
        elif name == "v1":
            signatures.append(value.lower())
    if timestamp is None or not signatures:
        return False
    if abs((now if now is not None else time.time()) - timestamp) > tolerance:
        return False
    signed = f"{timestamp}.".encode() + raw_body
    for secret in [secrets] if isinstance(secrets, str) else secrets:
        expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
        if any(hmac.compare_digest(expected, signature) for signature in signatures):
            return True
    return False


def make_handler(secret, client=None, log=print, path="/vidplate/webhooks"):
    seen = set()  # de-duplicate on event id (use your database in production)

    def handle_event(event):
        render = (event.get("data") or {}).get("render") or {}
        log(f"Event {event.get('type')} for {render.get('id', 'unknown')}")
        if event.get("type") == "render.completed" and render.get("id") and client:
            # Events carry IDs and statuses only, never download URLs: fetch them now.
            for output in client.outputs(render["id"]).get("data", []):
                log(f"{output['format']}: {output['download_url']}")

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path != path:
                self.send_response(404)
                self.end_headers()
                return
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))  # exact bytes: verify before parsing
            if not verify_signature(raw, self.headers.get("VidPlate-Signature"), secret):
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Bad signature")
                return
            self.send_response(200)
            self.end_headers()
            event = json.loads(raw)
            if event.get("id") in seen:
                return
            seen.add(event.get("id"))
            threading.Thread(target=handle_event, args=(event,), daemon=True).start()

        def log_message(self, *args):  # keep the console for events
            pass

    return Handler


if __name__ == "__main__":
    secret = os.environ.get("VIDPLATE_WEBHOOK_SECRET")
    if not secret:
        raise SystemExit("Set VIDPLATE_WEBHOOK_SECRET to the endpoint secret (whsec_...).")
    client = VidPlate(os.environ.get("VIDPLATE_API_KEY"), os.environ.get("VIDPLATE_API_BASE_URL") or DEFAULT_BASE_URL)
    port = int(os.environ.get("PORT", "3000"))
    print(f"Listening on http://localhost:{port}/vidplate/webhooks")
    ThreadingHTTPServer(("", port), make_handler(secret, client)).serve_forever()
