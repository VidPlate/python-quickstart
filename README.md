# VidPlate API: Python quick start (plain requests)

Render one of your own VidPlate templates from Python using the HTTP API directly with [`requests`](https://pypi.org/project/requests/). No VidPlate library is needed, so this doubles as a reference for any language.

`quickstart.py` does the whole loop:

1. `POST /renders/estimate`: a dry run. Every check, nothing created, no quota used.
2. `POST /renders` with an `Idempotency-Key`, so a retry after a timeout never makes a second render.
3. `GET /renders/{render_id}` every 3 seconds until the render is `completed`, `failed`, `cancelled` or `expired`.
4. `GET /renders/{render_id}/outputs`: signed `download_url` links (one hour by default; no Authorization header needed to download).

`webhook_server.py` is a standard-library receiver (`http.server`, `hmac`) that verifies the `VidPlate-Signature` header and, on `render.completed`, fetches the links. Use it instead of polling.

VidPlate renders templates you design yourself: VidMotion for video, VidCanvas for images and print PDF/TIFF. Every workspace starts with two starter templates (Feature Drop, one video and one static) you can try this with.

## Prerequisites

- Python 3.10 or newer.
- A VidPlate API account. The [Sandbox](https://vidplate.app/developers/docs/sandbox) is free for 30 days with no card: 1 video and 1 static template, 50 watermarked renders and 10 video minutes in total.
- A **Browser Node** online: a Windows or Mac computer with a graphics card, signed in at `https://vidplate.app/render-node` in Chrome or Edge with a node login from the console (Browser Nodes, Add a node), tab left open. Renders run there; until one is online a render waits as `waiting_for_node`. See [Set up a Browser Node](https://vidplate.app/developers/docs/browser-nodes).
- A **test key** (`vpk_test_...`). Keys are secret: the API refuses browser requests, so call it from a server or script.
- Your template's ID, a format key and, for a video template, a duration. `GET /templates` lists IDs; `GET /templates/{template_id}/versions/{version}/schema` lists fields, formats and durations.

## Set up

```sh
python -m venv .venv
. .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # fill it in, never commit it
set -a; . ./.env; set +a        # or export the variables another way
```

| Variable | Needed for | Notes |
| --- | --- | --- |
| `VIDPLATE_API_KEY` | both | `vpk_test_...` or `vpk_live_...` |
| `VIDPLATE_API_BASE_URL` | both | Optional. Default `https://api.vidplate.app/v1` |
| `VIDPLATE_TEMPLATE_ID` | quickstart | Or `--template tpl_...` |
| `VIDPLATE_FORMAT` | quickstart | Or `--format story_9x16` (a format key of your template) |
| `VIDPLATE_DURATION_SECONDS` | quickstart | Video only. Or `--duration 10` |
| `VIDPLATE_FIELDS` / `VIDPLATE_FIELDS_FILE` | quickstart | Or `--fields '{...}'` / `--fields-file fields.json` |
| `VIDPLATE_WEBHOOK_SECRET` | webhook | The `whsec_...` secret shown when you create the endpoint |
| `PORT` | webhook | Default 3000 |

## Run

```sh
python quickstart.py --fields-file fields.json
```

Expected output (IDs and links will differ):

```
Estimate: 1 output(s), 1 Browser Node(s) online.
Created rnd_6729c0a1b2c3d4e5f6a7b8f2 (queued).
  rendering 0/1
  completed 1/1
story_9x16: https://<bucket>.s3.eu-west-2.amazonaws.com/...?X-Amz-...
```

Errors print the API's `code` and `request_id`, for example `Error: 401 invalid_api_key: ... (request req_...)`.

## Webhooks instead of polling

1. `python webhook_server.py` (listens on `http://localhost:3000/vidplate/webhooks`).
2. Make it reachable (deploy it, or a tunnel while testing) and add a webhook endpoint for that URL subscribed to `render.completed` and `render.failed`. Put its secret in `VIDPLATE_WEBHOOK_SECRET`.
3. Create a render. When it finishes the receiver prints `Event render.completed for rnd_...` and the links.

The check, in `verify_signature()`: the header is `t=<unix seconds>,v1=<hex>`; compute HMAC-SHA256 of `{t}.{raw body}` with your secret, compare in constant time against every `v1` (there are two during a secret rotation) and reject a `t` more than 5 minutes from your clock. Verify the raw bytes before parsing the JSON.

## Test (offline)

```sh
python -m unittest -v
```

The tests run both scripts against a local mock of the API (`tests/mock_api.py`, response shapes from the OpenAPI document) and check the signature scheme with known secrets. They never call the real API.

## Prefer a library?

A typed Python client (`vidplate`, zero dependencies) lives in the VidPlate SDK source; see the [docs](https://vidplate.app/developers/docs) for its install status.

## Links

- Docs: https://vidplate.app/developers/docs
- Python guide: https://vidplate.app/developers/docs/generate-video-python
- API reference: https://vidplate.app/developers/docs/reference
- OpenAPI: https://api.vidplate.app/v1/openapi.json
- Try it in Postman: https://www.postman.com/vidplate/vidplate (fork the VidPlate API collection and environment, then set `api_key` to your test key)
- Webhooks: https://vidplate.app/developers/docs/webhooks

MIT licence. See `LICENSE`.
