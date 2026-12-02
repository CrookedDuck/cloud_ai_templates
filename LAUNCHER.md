# vast.ai launcher: AI servers on demand

A small web app that runs on your computer, rents vast.ai GPUs from this repo's templates when an app
needs them, and destroys them when nobody uses them. Your apps get a **fixed local address** per server, so
there is no IP, port or key to copy after each rental.

```
your app ──► http://127.0.0.1:8800/llm    ──► launcher ──► vast.ai instance (LLM API)
         ──► http://127.0.0.1:8800/audio  ──►          ──► vast.ai instance (music structure)
```

## Start it

Python 3.10+, no packages to install:

```bash
python launcher/launcher.py
```

Open http://127.0.0.1:8800, paste your vast.ai API key (vast.ai → **Account → Keys**) under **Account** and
save. Settings live in `~/.vast-launcher/config.json` (readable only by you; `--home` or `VAST_LAUNCHER_HOME`
moves it). The launcher listens on 127.0.0.1 only.

## Endpoints

An endpoint is a name, one of the `template-*.json` files in this repo, and limits for renting. A new
launcher starts with one endpoint per template:

| Endpoints | Templates | Kind | Port | Max $/h |
|---|---|---|---|---|
| `audio` | music structure (All-In-One) | API | 8010 | 0.35 |
| `llm`, `llm-api-48gb` | LLM API 24 / 48 GB | API | 8000 | 0.60 / 0.90 |
| `llm-chat-24gb`, `llm-chat-48gb` | LLM chat (Open WebUI) | browser | 7500 | 0.60 / 0.90 |
| `anime-studio`, `anime-video`, `animation-lite`, `photoreal-studio`, `photoreal-pro`, `photoreal-video` | ComfyUI presets | browser | 8188 | 0.35–0.90 by GPU size |

- **API** endpoints get a local address (`http://127.0.0.1:8800/<name>`) for apps.
- **Browser** endpoints (ComfyUI, chat) get an **Open** button once ready, which logs you in with the
  instance's token. You use them directly, not through the launcher, so the launcher can't see that you are
  busy: their idle stop is the watchdog on the instance (no GPU work or traffic for 30 min by default), plus
  the hard limit. Raise **Hard limit** for long ComfyUI sessions.
- Every running endpoint has **Portal** (vast.ai's Instance Portal: logs, Jupyter, tunnels) and **Console**,
  and **vast.ai console ↗** at the top opens your instance list on cloud.vast.ai.

### Your own vast.ai templates

With the API key saved, **Your vast.ai templates** lists the templates your account created (private ones
included). **Add as endpoint** turns one into an endpoint (kind, port and price guessed from its ports and GPU
filter; check them, then **Save endpoints**), and the template picker in **Edit endpoints** offers them too.
Such an endpoint rents with the template as saved on vast.ai (`template_hash_id`); the launcher only adds its
token and `IDLE_STOP_MIN`, which vast.ai merges into the template's env. The idle watchdog runs only if the
template's provisioning script installs it (this repo's scripts do).

Already set up before more templates were added? **Edit endpoints → Add repo templates** adds an endpoint for
every template that has none yet (then **Save endpoints**).

Change endpoints under **Edit endpoints**: template, kind, max $/hour, minimum reliability, minimum GPU memory
and disk (0 = the template's value), idle stop, start timeout, hard limit, and extra env (e.g. a different
`LLAMA_MODEL` or `MODEL_PACKS`). **Offers** shows the cheapest machines that currently match.

### In your app

Use the endpoint's local address as the server URL, e.g. `http://127.0.0.1:8800/llm` as an OpenAI-compatible
base URL (or `http://127.0.0.1:8800/llm/v1`) and `http://127.0.0.1:8800/audio` for the music structure API.
Leave the API key empty or put anything there: the launcher adds the instance's real key.

## What Start does

1. Searches offers that match the template's filters plus yours, cheapest first.
2. Rents the cheapest (tries the next if it was taken), with a new random token as `OPEN_BUTTON_TOKEN`. The
   template's auth proxy checks that token, so the launcher knows the key without reading it back.
3. Waits until vast.ai reports the instance running and the public port mapped, then polls the server's
   `/health` until the model is loaded (the first start downloads it: a few minutes).
4. Status **ready**: requests to `http://127.0.0.1:8800/<name>/...` go to the instance with the token added.
   Streaming answers are passed through as they arrive.

A request to an endpoint that is not running starts it when **Auto start** is on, and gets a
`503` with `{"error": "Starting llm on vast.ai; try again in a few minutes"}` until it is ready. Or press
**Start** in the launcher before you begin.

## Cost safety

- **Idle stop** (default 15 min for API endpoints): no request for that long → the instance is destroyed. A request that is
  still running (a long analysis) counts as use.
- **Start timeout** (default 40 min): a machine that never gets ready is destroyed instead of billing.
- **Hard limit** (default 6 h): destroyed after that long, whatever happens.
- **Closing the launcher** (Ctrl+C) destroys running endpoints (switch off under Account).
- **Watchdog on the instance**: the launcher passes `IDLE_STOP_MIN` (API endpoints: idle stop + 15 min;
  browser endpoints: the idle stop itself). `idle-watchdog.sh`
  on the instance destroys it if the GPU and network stay quiet that long, so a server stops billing even
  if the launcher was killed or your computer went to sleep. It uses the instance's own `CONTAINER_API_KEY`.
- **Account** shows your vast.ai credit and any instance the launcher is not managing (rented by hand, or left over),
  with a Destroy button.

The launcher **destroys** instances, it never only stops them: a stopped instance still pays for its disk and
its GPU may be taken when you want it back. The cost is that the model downloads again on each start.

Running instances are remembered in `~/.vast-launcher/state.json`, so restarting the launcher picks them up
again.

## Tests

```bash
python -m unittest discover -s launcher/tests
```

They use a fake vast.ai API and a fake model server. `launcher/vast.py` follows the
[vast.ai API reference](https://docs.vast.ai/api-reference): the instance list is `GET /api/v1/instances`
(paged; the v0 list answers 410), offers are `POST /api/v0/bundles`, renting is `PUT /api/v0/asks/{offer}`
with `env` as a Docker-options string, and show / stop / destroy use `/api/v0/instances/{id}`.
