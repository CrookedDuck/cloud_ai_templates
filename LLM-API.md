# vast.ai LLM API: llama.cpp as a private OpenAI-compatible server

A model on a rented GPU that apps call over the OpenAI API (`/v1/chat/completions`), including
**JSON-schema answers** (`response_format: {"type": "json_schema", ...}`). No chat UI; for a chatbot see
[LLM-CHAT.md](LLM-CHAT.md).

| Part | Choice | Why |
|---|---|---|
| Image | `vastai/llama-cpp` (vast.ai's own, CUDA 12.9 build) | llama-server preinstalled, auth proxy, Instance Portal, Jupyter, SSH |
| Backend | `llama-server` (llama.cpp) | OpenAI-compatible API; JSON schemas are enforced by a grammar, so answers always parse |
| Model | **Huihui-Qwen3-30B-A3B-Instruct-2507-abliterated** (GGUF by `mradermacher`) | see below |
| Script | `llm-api.sh` | waits for the model, tests a JSON-schema answer, writes the URL and key to `/workspace/api-info.txt` |

### Why this model

- **Qwen3 30B-A3B Instruct 2507** is a mixture-of-experts model: 30B parameters of knowledge, but only ~3B active
  per token, so it answers several times faster than a dense 30B model on the same GPU.
- Strong at following detailed instructions and at structured (JSON) output; 256k native context.
- The 2507 Instruct release is **non-thinking**: no `<think>` blocks, so the whole token budget goes to the answer.
- The **abliterated** version (huihui-ai) has refusals removed, so it writes any text the prompt asks for without
  lecturing. Use the original instead with `LLAMA_MODEL=unsloth/Qwen3-30B-A3B-Instruct-2507-GGUF:Q4_K_M`
  (or `:Q8_0`).

## Presets

| Preset | `LLAMA_MODEL` quant | Context | GPU | Disk |
|---|---|---|---|---|
| **24 GB** (`template-llm-api-24gb.json`) | `Q4_K_M` (18.7 GB) | 32k, KV cache in q8_0 | RTX 3090 / 4090 | 40 GB |
| **48 GB** (`template-llm-api-48gb.json`) | `Q8_0` (32.6 GB, near lossless) | 64k | L40S / A6000 / RTX 6000 Ada | 60 GB |

On a 32 GB RTX 5090 use `Q5_K_M` (21.8 GB) with `-c 32768 -ctk q8_0 -ctv q8_0`.
The 24 GB preset is the cheap start; Q4_K_M loses little on a model this size.

Rough VRAM budget for 24 GB: 18.7 GB weights + ~1.6 GB KV cache (32k, q8_0) + ~1.5 GB buffers ≈ 22 GB.

## 1. Create the template

In the vast.ai console open **Templates → New** (or edit the "Llama.cpp" recommended template) and set:

- **Image**: `vastai/llama-cpp`, tag `b12776-mix-ef2df21-cuda-12.9` (any `…-cuda-12.9` tag works; `…-cuda-13.2` needs hosts with driver 580+)
- **Docker options / ports**: `-p 1111:1111 -p 8000:8000 -p 8080:8080`
- **Environment variables**:

| Name | Value |
|---|---|
| `PROVISIONING_SCRIPT` | `https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/llm-api.sh` |
| `LLAMA_MODEL` | `mradermacher/Huihui-Qwen3-30B-A3B-Instruct-2507-abliterated-GGUF:Q4_K_M` |
| `LLAMA_ARGS` | `-ngl 999 -c 32768 -np 1 -fa on -ctk q8_0 -ctv q8_0 --jinja --temp 0.7 --top-p 0.8 --top-k 20 --min-p 0` |
| `LLAMA_CACHE` | `/workspace/llama-cache` |
| `ENABLE_HTTPS` | `false` (plain HTTP on the direct port; see [HTTPS](#https)) |
| `PORTAL_CONFIG` | `localhost:1111:11111:/:Instance Portal\|localhost:8000:18000:/:Llama.cpp API\|localhost:8080:18080:/:Jupyter\|localhost:8080:8080:/terminals/1:Jupyter Terminal` |
| `OPEN_BUTTON_PORT` | `1111` |

- **Launch mode**: Jupyter + SSH. **Disk**: 40 GB. Save as **Private**.

`-np 1` keeps one request slot, so a request gets the whole context. Raise it (and `-c` with it) only if several
clients call the API at the same time. The temperature values are Qwen's recommended defaults; a client that sends
its own `temperature` overrides them per request.

Or create it with the API: `curl -X POST https://console.vast.ai/api/v0/template/ -H "Authorization: Bearer $VAST_API_KEY" -H "Content-Type: application/json" -d @template-llm-api-24gb.json`.

## 2. Rent and start

1. **Search** with the template selected: filter **GPU RAM ≥ 24 GB** (or 48 GB), **Inet Down ≥ 500 Mbps**, and sort
   by price. Prefer hosts with high reliability; any datacenter location is fine for an API.
2. Rent. The model (~19 GB) downloads on first start: 2–10 minutes depending on the host's connection.
3. Watch progress: **Open** → Instance Portal → **Logs**, or `supervisorctl tail -f llama` in the Jupyter terminal.
4. When the model is loaded, the script tests a JSON-schema answer and writes the connection details:

```
cat /workspace/api-info.txt
```

```
Model name : Huihui-Qwen3-30B-A3B-Instruct-2507-abliterated.Q4_K_M.gguf
JSON test  : OK in 0.8s: {"colours":["red","blue"]}
Base URL   : http://203.0.113.5:41234
API key    : 3f9c…
```

## 3. Connect an app

Any OpenAI-compatible client works:

| Setting | Value |
|---|---|
| Base URL | `http://<IP>:<external port for 8000>` (add `/v1` if the client asks for it) |
| API key | the instance's token (`OPEN_BUTTON_TOKEN`), sent as `Authorization: Bearer <key>` |
| Model | the model name from `api-info.txt`, or leave it empty: llama-server serves its one model whatever name is sent |

The IP and external port are also on the instance card (**IP** button: the port mapped to `8000/tcp`).
The key is also in the **Open** button's link (`…?token=<key>`).

Check from your own computer:

```
curl http://<IP>:<PORT>/v1/models -H "Authorization: Bearer <key>"
```

A JSON-schema request:

```
curl http://<IP>:<PORT>/v1/chat/completions -H "Authorization: Bearer <key>" -H "Content-Type: application/json" -d '{
  "messages": [{"role": "user", "content": "Give three adjectives for a calm song."}],
  "response_format": {"type": "json_schema", "json_schema": {"name": "words", "schema": {
    "type": "object", "required": ["words"],
    "properties": {"words": {"type": "array", "items": {"type": "string"}, "minItems": 3, "maxItems": 3}}}}}
}'
```

### HTTPS

With `ENABLE_HTTPS=false` the direct port speaks plain HTTP: the key and the prompts cross the internet unencrypted.
For encryption with a valid certificate, use the **Cloudflare tunnel**: Instance Portal → **Tunnels** shows a
`https://….trycloudflare.com` link for port 8000. Use that link as the base URL with the same key. It changes every
time the instance starts.

`ENABLE_HTTPS=true` encrypts the direct port too, but with a self-signed certificate that most API clients reject
unless they are told to trust it.

## Costs and stopping

- You pay per hour while the instance runs (a 24 GB RTX 3090/4090 is typically the cheapest option).
- **Stop** keeps the disk with the downloaded model (small storage fee) but the same machine may be busy when you
  want it back. **Destroy** removes everything; the next instance downloads the model again.
- After a restart, read `api-info.txt` again: the external port can change.
- `IDLE_STOP_MIN` (optional env): the instance destroys itself after that many minutes without GPU work or
  traffic ([idle-watchdog.sh](idle-watchdog.sh); `IDLE_ACTION=stop` keeps the disk). The
  [launcher](LAUNCHER.md) sets it for you and also rents and stops the instance on demand.

## Troubleshooting

- `api-info.txt` says the model is not ready: `supervisorctl tail -f llama`. "out of memory" or "failed to create
  context" means lower `-c` or use a smaller quant.
- `401` from the API: wrong or missing key.
- `Connection refused` / timeout: wrong port (use the external port mapped to 8000, not 8000 itself), or the model is
  still loading.
- An app reports the answer was cut off: raise the app's max tokens, or `-c` in `LLAMA_ARGS`.
- Problems during provisioning are listed in `/workspace/provisioning_failures.txt`.
- Change the model on a running instance: edit `LLAMA_MODEL` / `LLAMA_ARGS` in `/etc/environment`, then
  `supervisorctl restart llama llm-api-check`.
