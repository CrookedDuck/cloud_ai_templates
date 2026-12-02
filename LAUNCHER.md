# vast.ai launcher: AI servers on demand

A small web app that runs on your computer, rents vast.ai GPUs from this repo's templates when an app
needs them, and destroys them when nobody uses them. Your apps get a **fixed local address** per server, so
there is no IP, port or key to copy after each rental.

```
Cadence Studio ──► http://127.0.0.1:8800/llm    ──► launcher ──► vast.ai instance (LLM API)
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

An endpoint is a name (its URL path), one of the `template-*.json` files in this repo, and limits for renting.
Two come preset:

| Endpoint | Template | Port | Max $/h |
|---|---|---|---|
| `audio` | `template-music-structure.json` (All-In-One sections) | 8010 | 0.35 |
| `llm` | `template-llm-api-24gb.json` (Qwen3 30B, OpenAI API) | 8000 | 0.50 |

Change or add them under **Edit endpoints**: template, max $/hour, minimum reliability, minimum GPU memory
and disk (0 = the template's value), idle stop, start timeout, hard limit, and extra env (e.g. a different
`LLAMA_MODEL`). **Offers** shows the cheapest machines that currently match.

### In Cadence Studio

| Setting | URL | API key |
|---|---|---|
| Settings → Connections → **AI server** (AI labels in Automation, AI drafts) | `http://127.0.0.1:8800/llm` | leave empty or anything; the launcher adds the real one |
| Settings → Connections → **Structure model server** (Find sections) | `http://127.0.0.1:8800/audio` | same |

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

- **Idle stop** (default 15 min): no request for that long → the instance is destroyed. A request that is
  still running (a long analysis) counts as use.
- **Start timeout** (default 40 min): a machine that never gets ready is destroyed instead of billing.
- **Hard limit** (default 6 h): destroyed after that long, whatever happens.
- **Closing the launcher** (Ctrl+C) destroys running endpoints (switch off under Account).
- **Watchdog on the instance**: the launcher passes `IDLE_STOP_MIN` (idle stop + 15 min). `idle-watchdog.sh`
  on the instance destroys it if the GPU and network stay quiet that long, so a server stops billing even
  if the launcher was killed or your computer went to sleep. It uses the instance's own `CONTAINER_API_KEY`.
- **Account** lists your balance and any instance the launcher is not managing (rented by hand, or left over),
  with a Destroy button.

The launcher **destroys** instances, it never only stops them: a stopped instance still pays for its disk and
its GPU may be taken when you want it back. The cost is that the model downloads again on each start.

Running instances are remembered in `~/.vast-launcher/state.json`, so restarting the launcher picks them up
again.

## Tests

```bash
python -m unittest discover -s launcher/tests
```

They use a fake vast.ai API and a fake model server. The calls to the real vast.ai API (`launcher/vast.py`)
follow vast.ai's REST API (`/bundles/`, `/asks/{id}/`, `/instances/{id}/`), the same calls the `vastai` CLI makes.
