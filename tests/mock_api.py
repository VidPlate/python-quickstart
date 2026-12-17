"""A tiny local stand-in for the VidPlate API, for offline tests only. It mimics the response shapes in the OpenAPI
document (https://api.vidplate.app/v1/openapi.json): it is not the real API and renders nothing."""
import json
import secrets
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse


def _hex(n=12):
    return secrets.token_hex(n)


class MockVidPlate:
    def __init__(self, api_key="vpk_test_mock", polls_until_done=2):
        self.api_key = api_key
        self.polls_until_done = polls_until_done
        self.renders = {}
        self.requests = []
        mock = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _error(self, status, type_, code, message):
                self._send(status, {"error": {"type": type_, "code": code, "message": message, "request_id": f"req_{_hex()}"}})

            def _handle(self, method):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                url = urlparse(self.path)
                body = json.loads(raw) if raw else {}
                mock.requests.append({"method": method, "path": url.path, "headers": dict(self.headers), "body": body})
                if self.headers.get("Origin"):
                    return self._error(403, "permission_denied", "browser_requests_not_allowed", "Call the API from your server.")
                if self.headers.get("Authorization") != f"Bearer {mock.api_key}":
                    return self._error(401, "authentication_failed", "invalid_api_key", "Invalid API key.")
                path = url.path[3:] if url.path.startswith("/v1") else url.path
                parts = path.strip("/").split("/")

                if method == "POST" and path == "/renders/estimate":
                    outputs = body.get("outputs", [])
                    return self._send(200, {
                        "object": "render_estimate", "valid": True, "template_id": body.get("template_id"),
                        "output_count": len(outputs), "quota": {"renders_remaining_today": 49},
                        "routing": {"renderer": "render_node", "nodes_online": 1}, "warnings": [],
                    })
                if method == "POST" and path == "/renders":
                    if not self.headers.get("Idempotency-Key"):
                        return self._error(400, "invalid_request", "idempotency_key_required", "Send an Idempotency-Key header.")
                    render_id = f"rnd_{_hex()}"
                    outputs = [{"id": f"out_{_hex()}", "format": o["format"], "duration_seconds": o.get("duration_seconds"),
                                "status": "queued", "mime_type": "video/mp4" if o.get("duration_seconds") else "image/png"}
                               for o in body.get("outputs", [])]
                    render = {"object": "render", "id": render_id, "status": "queued", "template_id": body.get("template_id"),
                              "output_count": len(outputs), "progress": {"completed": 0, "failed": 0, "total": len(outputs), "percent": 0},
                              "outputs": outputs}
                    mock.renders[render_id] = {"render": render, "polls": 0}
                    return self._send(202, render)
                if method == "GET" and len(parts) == 2 and parts[0] == "renders" and parts[1] in mock.renders:
                    entry = mock.renders[parts[1]]
                    entry["polls"] += 1
                    render = entry["render"]
                    if entry["polls"] >= mock.polls_until_done:
                        render["status"] = "completed"
                        for o in render["outputs"]:
                            o["status"] = "completed"
                        render["progress"] = {"completed": render["output_count"], "failed": 0, "total": render["output_count"], "percent": 100}
                    else:
                        render["status"] = "rendering"
                    return self._send(200, render)
                if method == "GET" and len(parts) == 3 and parts[0] == "renders" and parts[2] == "outputs" and parts[1] in mock.renders:
                    render = mock.renders[parts[1]]["render"]
                    expires_in = int(parse_qs(url.query).get("expires_in", ["3600"])[0])
                    data = [dict(o, download_url=f"{mock.origin}/files/{o['id']}.mp4?X-Amz-Signature=mock", file_name=f"{o['id']}.mp4")
                            for o in render["outputs"] if o["status"] == "completed"]
                    return self._send(200, {"object": "list", "render_id": render["id"], "url_expires_in_seconds": expires_in,
                                            "data": data, "has_more": False, "next_cursor": None})
                return self._error(404, "not_found", "route_not_found", f"No route {method} {path}")

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.origin = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.base_url = f"{self.origin}/v1"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
