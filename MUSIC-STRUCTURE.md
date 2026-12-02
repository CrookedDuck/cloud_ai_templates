# vast.ai music structure API: All-In-One

An HTTP API on a rented GPU that listens to a song and returns its **sections with labels**
(intro, verse, chorus, bridge, break, inst, solo, outro), plus **BPM, beats and downbeats**.
Apps upload the audio file and get JSON back.

| Part | Choice | Why |
|---|---|---|
| Image | `vastai/pytorch` (CUDA 12.8) | PyTorch preinstalled; Instance Portal, auth proxy, Jupyter, SSH |
| Model | [All-In-One](https://github.com/mir-aidj/all-in-one) (`harmonix-all`, MIT) via `all-in-one-infer` | separates the stems with Demucs, then a transformer tracks beats and finds and labels sections in one pass. `all-in-one-infer` reimplements its NATTEN and madmom parts in plain PyTorch/NumPy, so it installs with `pip` on current PyTorch |
| Server | `music-structure-api.py` (Python standard library) | one endpoint, one analysis at a time, nothing stored |
| Script | `music-structure.sh` | installs the package, starts the server, writes URL and key to `/workspace/structure-api-info.txt` |

Labels follow the Harmonix dataset (pop/rock/electronic song forms). `start` and `end` mark silence before and after
the music.

**GPU**: any CUDA GPU with 8 GB or more (RTX 3060/3070/3080, A4000, …). A 4-minute song takes roughly 5–15 seconds
on a recent GPU. Disk: 40 GB.

## 1. Create the template

In the vast.ai console open **Templates → New** (or edit the "PyTorch" recommended template) and set:

- **Image**: `vastai/pytorch`, tag `cuda-12.8.1-auto` (a `cuda-12.x` tag; `cuda-13.x` tags need hosts with driver 580+)
- **Docker options / ports**: `-p 1111:1111 -p 8010:8010 -p 8080:8080`
- **Environment variables**:

| Name | Value |
|---|---|
| `PROVISIONING_SCRIPT` | `https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/music-structure.sh` |
| `STRUCTURE_MODEL` | `harmonix-all` (an ensemble of the 8 folds; most accurate) |
| `ENABLE_HTTPS` | `false` (plain HTTP on the direct port; see [HTTPS](#https)) |
| `PORTAL_CONFIG` | `localhost:1111:11111:/:Instance Portal\|localhost:8010:18010:/health:Structure API\|localhost:8080:18080:/:Jupyter\|localhost:8080:8080:/terminals/1:Jupyter Terminal` |
| `OPEN_BUTTON_PORT` | `1111` |

- **Launch mode**: Jupyter + SSH. **Disk**: 40 GB. Save as **Private**.

`template-music-structure.json` holds the same settings for the vast.ai API:
`curl -X POST https://console.vast.ai/api/v0/template/ -H "Authorization: Bearer $VAST_API_KEY" -H "Content-Type: application/json" -d @template-music-structure.json`.

## 2. Rent and start

1. Search with the template selected: **GPU RAM ≥ 8 GB**, sort by price. The cheapest reliable GPU is fine.
2. Rent. Provisioning installs the package (1–3 min); then the server loads the model once with a short test tone,
   which downloads the weights on first start.
3. Watch progress: **Open** → Instance Portal → **Logs**, or `supervisorctl tail -f music-structure`.
4. When it is ready:

```
cat /workspace/structure-api-info.txt
```

```
Status     : ready on cuda
Base URL   : http://203.0.113.5:41235
API key    : 3f9c…
```

## 3. Use the API

| Setting | Value |
|---|---|
| Base URL | `http://<IP>:<external port for 8010>` |
| API key | the instance's token (`OPEN_BUTTON_TOKEN`), sent as `Authorization: Bearer <key>` |

```
curl http://<IP>:<PORT>/health -H "Authorization: Bearer <key>"
curl http://<IP>:<PORT>/analyze -H "Authorization: Bearer <key>" --data-binary @song.flac
```

The request body is the audio file itself (WAV or FLAC; OGG and MP3 also work, but MP3 decoders shift timing by
20–40 ms). Up to 300 MB (`STRUCTURE_MAX_MB`). Optional: `?model=harmonix-fold0` … `harmonix-fold7` for a single,
faster fold.

Answer:

```json
{
  "bpm": 128,
  "beats": [0.49, 0.96, 1.43],
  "downbeats": [0.49, 2.36],
  "beat_positions": [1, 2, 3],
  "segments": [
    {"start": 0.0, "end": 0.49, "label": "start"},
    {"start": 0.49, "end": 30.5, "label": "intro"},
    {"start": 30.5, "end": 60.4, "label": "chorus"}
  ],
  "model": "harmonix-all",
  "seconds": 7.4
}
```

Times are seconds from the start of the uploaded file. Requests are handled one at a time; others wait.
`503` means the model is still loading; `413` the file is too large; `415` the format is not recognized.

### HTTPS

With `ENABLE_HTTPS=false` the direct port speaks plain HTTP: the key and the audio cross the internet unencrypted.
For encryption with a valid certificate use the **Cloudflare tunnel**: Instance Portal → **Tunnels** shows a
`https://….trycloudflare.com` link for port 8010; use it as the base URL with the same key. It changes every time the
instance starts. `ENABLE_HTTPS=true` uses a self-signed certificate that most API clients reject.

## Costs and stopping

- An 8–12 GB GPU is among the cheapest offers. Stop the instance between sessions to keep the installed package and
  model weights (`/workspace`), or destroy it; a new one reinstalls in a few minutes.
- The same instance can also run the LLM API ([LLM-API.md](LLM-API.md)) only if you add it yourself; the templates
  are separate so each can use the cheapest fitting GPU.
- `IDLE_STOP_MIN` (optional env): the instance destroys itself after that many minutes without GPU work or
  traffic ([idle-watchdog.sh](idle-watchdog.sh); `IDLE_ACTION=stop` keeps the disk). The
  [launcher](LAUNCHER.md) sets it for you and also rents and stops the instance on demand.

## Troubleshooting

- `structure-api-info.txt` says not ready: `supervisorctl tail -f music-structure`. The warm-up error is also in
  `curl http://127.0.0.1:18010/health` on the instance.
- `401`: wrong or missing key. `Connection refused`: wrong port (use the external port mapped to 8010), or still
  installing.
- Install problems are listed in `/workspace/provisioning_failures.txt`. Pin a version with `AIO_VERSION=3.1.0`.
- Update the server code on a running instance: re-run the script
  (`bash <(curl -fsSL https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/music-structure.sh)`),
  then `supervisorctl restart music-structure`.

## Running it without a GPU

The same server runs on any Linux or macOS computer with Python 3.10+ (CPU is slower, roughly 1–2 minutes per song):

```
pip install torch torchaudio all-in-one-infer
STRUCTURE_DEVICE=cpu STRUCTURE_WORK=/tmp/music-structure python3 music-structure-api.py
```

It listens on `http://127.0.0.1:18010` without a key.
