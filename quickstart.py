"""Render one of your own VidPlate templates with plain `requests`: estimate, create, poll, then print the links.

    python quickstart.py --template tpl_... --format story_9x16 --duration 10 --fields-file fields.json

Every flag can come from the environment instead (see .env.example). This uses the HTTP API directly, so it is a
good reference for any language. No VidPlate library is needed.
"""
import argparse
import json
import os
import sys
import time
import uuid

import requests

DEFAULT_BASE_URL = "https://api.vidplate.app/v1"
FINAL_STATUSES = {"completed", "failed", "cancelled", "expired"}


class VidPlateAPIError(Exception):
    def __init__(self, status, error):
        self.status = status
        self.code = error.get("code")
        self.request_id = error.get("request_id")
        super().__init__(f"{status} {self.code}: {error.get('message')} (request {self.request_id})")


class VidPlate:
    def __init__(self, api_key, base_url=DEFAULT_BASE_URL, session=None):
        if not api_key:
            raise ValueError("Set VIDPLATE_API_KEY to a vpk_test_... or vpk_live_... key.")
        self.base_url = base_url.rstrip("/")
        self.session = session or requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {api_key}", "Accept": "application/json"})

    def request(self, method, path, json_body=None, params=None, idempotency_key=None):
        headers = {"Idempotency-Key": idempotency_key} if idempotency_key else {}
        res = self.session.request(method, self.base_url + path, json=json_body, params=params, headers=headers, timeout=60)
        if res.status_code >= 400:
            try:
                error = res.json().get("error", {})
            except ValueError:
                error = {"message": res.text}
            raise VidPlateAPIError(res.status_code, error)
        return res.json()

    def estimate(self, body):
        """POST /renders/estimate: every check, nothing created, no quota used."""
        return self.request("POST", "/renders/estimate", body)

    def create_render(self, body, idempotency_key=None):
        """POST /renders. Reuse the same Idempotency-Key to retry safely: it returns the first response."""
        return self.request("POST", "/renders", body, idempotency_key=idempotency_key or str(uuid.uuid4()))

    def get_render(self, render_id):
        return self.request("GET", f"/renders/{render_id}")

    def wait_for_render(self, render_id, interval=3.0, timeout=900.0, on_poll=None, sleep=time.sleep):
        deadline = time.monotonic() + timeout
        while True:
            render = self.get_render(render_id)
            if on_poll:
                on_poll(render)
            if render.get("status") in FINAL_STATUSES:
                return render
            if time.monotonic() > deadline:
                raise TimeoutError(f"Render {render_id} is still {render.get('status')} after {timeout} seconds.")
            sleep(interval)

    def outputs(self, render_id, expires_in=3600):
        """GET /renders/{id}/outputs: signed download links (no Authorization header needed to download)."""
        return self.request("GET", f"/renders/{render_id}/outputs", params={"expires_in": expires_in})


def build_render_body(args, env):
    template_id = args.template or env.get("VIDPLATE_TEMPLATE_ID")
    format_key = args.format or env.get("VIDPLATE_FORMAT")
    duration = args.duration or env.get("VIDPLATE_DURATION_SECONDS")
    if not template_id:
        raise ValueError("Pass --template tpl_... or set VIDPLATE_TEMPLATE_ID (GET /templates lists yours).")
    if not format_key:
        raise ValueError("Pass --format or set VIDPLATE_FORMAT to one of the version's format keys.")
    output = {"format": format_key}
    if duration:  # video templates need one of the version's durations; static templates leave it out
        output["duration_seconds"] = float(duration)
    fields_file = args.fields_file or env.get("VIDPLATE_FIELDS_FILE")
    if fields_file:
        with open(fields_file, encoding="utf-8") as fh:
            fields = json.load(fh)
    else:
        fields = json.loads(args.fields or env.get("VIDPLATE_FIELDS") or "{}")
    return {"template_id": template_id, "template_version": "latest", "fields": fields, "outputs": [output]}


def main(argv=None, env=None, log=print, session=None, sleep=time.sleep):
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--template")
    parser.add_argument("--format")
    parser.add_argument("--duration", help="Seconds. Video templates only.")
    parser.add_argument("--fields", help="Field values as JSON.")
    parser.add_argument("--fields-file")
    parser.add_argument("--idempotency-key", help="Your own key, for example an order ID plus the date.")
    args = parser.parse_args(argv)

    client = VidPlate(env.get("VIDPLATE_API_KEY"), env.get("VIDPLATE_API_BASE_URL") or DEFAULT_BASE_URL, session=session)
    body = build_render_body(args, env)

    estimate = client.estimate(body)
    log(f"Estimate: {estimate['output_count']} output(s), {estimate.get('routing', {}).get('nodes_online', 0)} Browser Node(s) online.")
    for warning in estimate.get("warnings", []):
        log(f"Warning: {warning}")

    created = client.create_render(body, idempotency_key=args.idempotency_key)
    log(f"Created {created['id']} ({created['status']}).")

    def on_poll(render):
        progress = render.get("progress") or {}
        log(f"  {render['status']} {progress.get('completed', 0)}/{progress.get('total', 0)}")

    render = client.wait_for_render(created["id"], on_poll=on_poll, sleep=sleep)
    if render["status"] != "completed":
        raise RuntimeError(f"Render {render['id']} ended as {render['status']}.")

    outputs = client.outputs(render["id"])
    for output in outputs.get("data", []):
        log(f"{output['format']}: {output['download_url']}")
    return outputs.get("data", [])


if __name__ == "__main__":
    try:
        main()
    except (VidPlateAPIError, ValueError, RuntimeError, TimeoutError) as err:
        print(f"Error: {err}", file=sys.stderr)
        sys.exit(1)
