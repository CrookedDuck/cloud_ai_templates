# vast.ai LLM chat: llama.cpp + Open WebUI

A private chatbot on a rented GPU, set up for
**Huihui-Mistral-Small-3.2-24B-Instruct-2506-abliterated** (Mistral Small 3.2 24B with refusals removed, vision capable).
Any other GGUF model works by changing one variable.

| Part | Choice | Why |
|---|---|---|
| Image | `vastai/llama-cpp` (vast.ai's own, CUDA 12.9 build) | llama-server is preinstalled; Instance Portal, auth, Jupyter, SSH as usual |
| Backend | `llama-server` (llama.cpp) | runs GGUF quants, full control of context and KV cache, loads the vision file, OpenAI-compatible API |
| Model files | `mradermacher/Huihui-Mistral-Small-3.2-24B-Instruct-2506-abliterated-llamacppfixed-GGUF` | the "llamacppfixed" upload is the variant made to work in llama.cpp; includes the `mmproj` vision file |
| Chat UI | Open WebUI (port 7500), plus llama.cpp's built-in chat (port 8000) | Open WebUI: saved chats, system prompts / characters, image upload, documents, multiple users |

## Presets

| Preset | `LLAMA_MODEL` quant | Context | GPU | Disk |
|---|---|---|---|---|
| **24 GB** (`template-llm-chat-24gb.json`) | `Q5_K_M` (16.8 GB) | 32k, KV cache in q8_0 | RTX 3090 / 4090 | 40 GB |
| **48 GB** (`template-llm-chat-48gb.json`) | `Q8_0` (25.1 GB, best quality) | 64k | L40S / A6000 / RTX 6000 Ada | 50 GB |

On a 32 GB RTX 5090, use `Q6_K` with `-c 32768` (no KV quantization needed).
Q5_K_M is close to lossless for chat; the difference to Q8_0 is small. The 24 GB preset is the cheap, recommended start.

Rough VRAM budget for 24 GB: 16.8 GB weights + 0.6 GB vision + 2.5 GB KV cache (32k, q8_0) + ~1.5 GB buffers ≈ 21.5 GB.

## 1. Create the template

In the vast.ai console open **Templates → New** (or edit the "Llama.cpp" recommended template) and set:

- **Image**: `vastai/llama-cpp`, tag `b12776-mix-ef2df21-cuda-12.9` (any `…-cuda-12.9` tag works; `…-cuda-13.2` needs hosts with driver 580+)
- **Docker options / ports**: `-p 1111:1111 -p 7500:7500 -p 8000:8000 -p 8080:8080`
- **Environment variables**:

| Name | Value |
|---|---|
| `PROVISIONING_SCRIPT` | `https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/llm-chat.sh` |
| `LLAMA_MODEL` | `mradermacher/Huihui-Mistral-Small-3.2-24B-Instruct-2506-abliterated-llamacppfixed-GGUF:Q5_K_M` |
| `LLAMA_ARGS` | `-ngl 999 -c 32768 -np 1 -fa on -ctk q8_0 -ctv q8_0 --jinja --temp 0.15` |
| `LLAMA_CACHE` | `/workspace/llama-cache` |
| `CHAT_UI` | `openwebui` (or `none` for only llama.cpp's own chat) |
| `PORTAL_CONFIG` | `localhost:1111:11111:/:Instance Portal\|localhost:7500:17500:/:Open WebUI\|localhost:8000:18000:/:Llama.cpp UI\|localhost:8080:18080:/:Jupyter\|localhost:8080:8080:/terminals/1:Jupyter Terminal` |
| `OPEN_BUTTON_PORT` | `1111` |

- **Launch mode**: Jupyter + SSH. **Disk**: 40 GB. Save as **Private**.

The `template-llm-chat-*.json` files hold the same settings for the vast.ai API.

## 2. First start

1. Rent a 24 GB GPU with the template. The model (~17 GB) downloads in the background while Open WebUI installs (3–5 min).
2. Click **Open** → Instance Portal → **Open WebUI**. The first account you create is the admin.
3. The model shows up in the model picker once llama-server has loaded it. Check progress in the portal's
   Logs tab or with `supervisorctl tail -f llama` in the Jupyter terminal.

Stopping and restarting the instance keeps the model, Open WebUI and your chats (they live in `/workspace`).

## Chat settings

- Mistral recommends **temperature 0.15** for Mistral Small 3.2, which keeps answers precise. For roleplay or creative
  writing raise it to 0.6–0.8 in Open WebUI (model settings or the chat's ⚙ controls).
- Put persona/character instructions in the system prompt (Open WebUI → Workspace → Models lets you save one per "character").
- Images: drag an image into the chat; the vision part of the model was not modified by abliteration.

## Using the API

llama-server speaks the OpenAI API behind the portal's auth:

```
curl -k https://INSTANCE_IP:PORT_8000/v1/chat/completions \
  -H "Authorization: Bearer OPEN_BUTTON_TOKEN" -H "Content-Type: application/json" \
  -d '{"messages":[{"role":"user","content":"Hello!"}]}'
```

`PORT_8000` is the external port that the instance's IP button shows for 8000.

## Other models

Change `LLAMA_MODEL` to `<HuggingFace GGUF repo>:<quant>`, e.g.
`unsloth/Mistral-Small-3.2-24B-Instruct-2506-GGUF:Q5_K_M` for the original (non-abliterated) model.
huihui-ai also published a **v2** of the abliterated model (different refusal-removal dataset); use it the same way
once you find a GGUF upload of it on HuggingFace.
For a running instance: edit `/etc/environment`, then `supervisorctl restart llama`.
