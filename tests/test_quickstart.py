"""Offline tests: run the quick start and the webhook receiver against a local mock. No real API calls."""
import hashlib
import hmac
import json
import os
import sys
import threading
import time
import unittest
from http.server import ThreadingHTTPServer

import requests

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import quickstart  # noqa: E402
import webhook_server  # noqa: E402
from mock_api import MockVidPlate  # noqa: E402

SECRET = "whsec_test_known_secret"
ARGS = ["--template", "tpl_example", "--format", "story_9x16", "--duration", "10", "--fields", '{"HEADLINE": "Hello"}']


def sign(body: bytes, secret: str, timestamp=None) -> str:
    t = int(time.time()) if timestamp is None else timestamp
    return f"t={t},v1=" + hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()


class QuickstartTest(unittest.TestCase):
    def test_estimate_create_poll_outputs(self):
        with MockVidPlate() as mock:
            lines = []
            env = {"VIDPLATE_API_KEY": mock.api_key, "VIDPLATE_API_BASE_URL": mock.base_url}
            outputs = quickstart.main(ARGS, env=env, log=lines.append, sleep=lambda s: None)
            self.assertEqual(len(outputs), 1)
            self.assertIn("/files/out_", outputs[0]["download_url"])
            paths = [(r["method"], r["path"]) for r in mock.requests]
            self.assertEqual(paths[0], ("POST", "/v1/renders/estimate"))
            self.assertEqual(paths[1], ("POST", "/v1/renders"))
            create = mock.requests[1]
            self.assertTrue(create["headers"].get("Idempotency-Key"))
            self.assertEqual(create["body"]["outputs"], [{"format": "story_9x16", "duration_seconds": 10.0}])
            self.assertTrue(any(line.startswith("story_9x16: http") for line in lines))
            self.assertTrue(any("completed 1/1" in line for line in lines))

    def test_own_idempotency_key_is_sent(self):
        with MockVidPlate(polls_until_done=1) as mock:
            env = {"VIDPLATE_API_KEY": mock.api_key, "VIDPLATE_API_BASE_URL": mock.base_url}
            quickstart.main(ARGS + ["--idempotency-key", "order-17-2026-11-23"], env=env, log=lambda l: None, sleep=lambda s: None)
            self.assertEqual(mock.requests[1]["headers"]["Idempotency-Key"], "order-17-2026-11-23")

    def test_api_errors_are_raised_with_code(self):
        with MockVidPlate() as mock:
            env = {"VIDPLATE_API_KEY": "vpk_test_wrong", "VIDPLATE_API_BASE_URL": mock.base_url}
            with self.assertRaises(quickstart.VidPlateAPIError) as ctx:
                quickstart.main(ARGS, env=env, log=lambda l: None)
            self.assertEqual(ctx.exception.status, 401)
            self.assertEqual(ctx.exception.code, "invalid_api_key")

    def test_missing_settings(self):
        with self.assertRaises(ValueError):
            quickstart.main([], env={"VIDPLATE_API_KEY": "vpk_test_x"}, log=lambda l: None)


class SignatureTest(unittest.TestCase):
    body = b'{"id":"evt_1","type":"render.completed","data":{"render":{"id":"rnd_1"}}}'

    def test_valid(self):
        self.assertTrue(webhook_server.verify_signature(self.body, sign(self.body, SECRET), SECRET))

    def test_wrong_secret(self):
        self.assertFalse(webhook_server.verify_signature(self.body, sign(self.body, "whsec_other"), SECRET))

    def test_tampered_body(self):
        self.assertFalse(webhook_server.verify_signature(self.body + b" ", sign(self.body, SECRET), SECRET))

    def test_old_timestamp(self):
        self.assertFalse(webhook_server.verify_signature(self.body, sign(self.body, SECRET, int(time.time()) - 3600), SECRET))

    def test_malformed(self):
        self.assertFalse(webhook_server.verify_signature(self.body, "nonsense", SECRET))
        self.assertFalse(webhook_server.verify_signature(self.body, None, SECRET))

    def test_rotation_two_signatures_and_secret_list(self):
        t = int(time.time())
        header = sign(self.body, "whsec_new", t) + "," + sign(self.body, "whsec_old", t).split(",")[1]
        self.assertTrue(webhook_server.verify_signature(self.body, header, "whsec_old"))
        self.assertTrue(webhook_server.verify_signature(self.body, sign(self.body, "whsec_old"), ["whsec_new", "whsec_old"]))

    def test_matches_documented_vector(self):
        # Fixed inputs, so the scheme can be checked by hand: HMAC-SHA256("1762074400." + body, secret).
        expected = hmac.new(b"whsec_doc", b"1762074400." + self.body, hashlib.sha256).hexdigest()
        header = f"t=1762074400,v1={expected}"
        self.assertTrue(webhook_server.verify_signature(self.body, header, "whsec_doc", now=1762074400))


class WebhookServerTest(unittest.TestCase):
    def test_receiver_end_to_end(self):
        with MockVidPlate(polls_until_done=1) as mock:
            client = quickstart.VidPlate(mock.api_key, mock.base_url)
            created = client.create_render({"template_id": "tpl_example", "outputs": [{"format": "story_9x16", "duration_seconds": 10}]})
            client.get_render(created["id"])  # the mock completes it on the first poll

            lines, done = [], threading.Event()

            def log(line):
                lines.append(line)
                if line.startswith("story_9x16:"):
                    done.set()

            server = ThreadingHTTPServer(("127.0.0.1", 0), webhook_server.make_handler(SECRET, client, log=log))
            threading.Thread(target=server.serve_forever, daemon=True).start()
            url = f"http://127.0.0.1:{server.server_address[1]}/vidplate/webhooks"
            try:
                body = json.dumps({"id": "evt_1", "type": "render.completed", "api_version": "v1",
                                   "data": {"render": {"id": created["id"], "status": "completed"}}}).encode()
                bad = requests.post(url, data=body, headers={"VidPlate-Signature": sign(body, "whsec_wrong")}, timeout=5)
                self.assertEqual(bad.status_code, 400)
                good = requests.post(url, data=body, headers={"VidPlate-Signature": sign(body, SECRET), "Content-Type": "application/json"}, timeout=5)
                self.assertEqual(good.status_code, 200)
                self.assertTrue(done.wait(5))
                self.assertIn(f"Event render.completed for {created['id']}", lines)
            finally:
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
