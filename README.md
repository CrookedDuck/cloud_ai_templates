# vast.ai ComfyUI templates: Pony / Illustrious, photoreal, and Wan 2.2 animation

One provisioning script (`comfyui-anime-video.sh`) and three ready-made template presets.
The script runs on the first boot of a vast.ai instance on the official `vastai/comfy` image.
It installs curated custom nodes and downloads models from Civitai and HuggingFace, then ComfyUI starts.
On later boots of the same instance it is skipped, and files that already exist are never downloaded again.

> Looking for a chatbot (LLM) setup instead? See [LLM-CHAT.md](LLM-CHAT.md).
> Need a private OpenAI-compatible API (with JSON-schema answers) for your own apps? See [LLM-API.md](LLM-API.md).
> Need song sections, labels and beats from audio? See [MUSIC-STRUCTURE.md](MUSIC-STRUCTURE.md).
> Want apps to rent the LLM or music-structure server on demand, with a fixed local URL and idle shutdown? See [LAUNCHER.md](LAUNCHER.md).

## 1. Provisioning script URL

The script is served straight from this repo (keep the repo **public**, vast.ai can't read private repos):

```
https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/comfyui-anime-video.sh
```

Edits pushed to `main` are picked up by the next new instance (GitHub's raw cache can take ~5 minutes).

## 2. Store your tokens once, not in the template

In the vast.ai console, open **Account → Settings → Environment Variables** and add:

| Name | Value |
|---|---|
| `CIVITAI_TOKEN` | Civitai API key (civitai.com → Account settings → API Keys) |
| `HF_TOKEN` | optional, HuggingFace read token |

Account-level variables are passed to every instance, so your templates stay token-free.
If you put tokens in a template instead, keep that template **private**.

## 3. Create the template

1. Open **Templates**, search **ComfyUI** (the vast.ai recommended one, image `vastai/comfy`), click the
   pencil/edit icon. This keeps vast's ports, portal and Jupyter settings intact.
2. Under **Environment Variables** set:
   - `PROVISIONING_SCRIPT` = the URL from step 1
   - `MODEL_PACKS` = one of the presets below
   - optional: `CIVITAI_LORAS`, `CIVITAI_CHECKPOINTS`, `CIVITAI_EMBEDDINGS` (see below)
3. Set **Disk space** to the preset's value. Name it (e.g. "ComfyUI Anime + Video"), set it to **Private**,
   and click **Save & Use** (or **Create & Use**).
4. Repeat for each preset you want. Each preset is just a different `MODEL_PACKS` value.

`template-*.json` files in this folder contain the same settings for the vast.ai API (see the end).

### Presets

| Preset | `MODEL_PACKS` | GPU | Disk |
|---|---|---|---|
| **Anime Studio** (images only) | `anime,detailer,upscale,controlnet` | 12–16 GB+ (RTX 3090/4080/4090) | 80 GB |
| **Anime + Animation** (recommended) | `anime,detailer,upscale,video-i2v` | 24 GB+ (4090/5090), 48 GB (L40S/A6000) for comfortable 720p | 150 GB |
| **Animation Lite** | `anime,detailer,upscale,video-5b` | 16 GB+ | 90 GB |

| **Photoreal Studio** | `realistic,zimage,detailer,upscale,controlnet` | 16 GB+ (4080/4090/3090) | 100 GB |
| **Photoreal Pro** (best quality) | `realistic,zimage,flux-krea,qwen-image,detailer,upscale` | 24 GB min, 48 GB (L40S/A6000) recommended | 160 GB |
| **Photoreal + Animation** | `realistic,zimage,detailer,upscale,video-i2v` | 24 GB+ | 160 GB |

Packs mix freely, e.g. `anime,realistic,zimage,detailer,upscale,video-i2v` gives you everything on one instance (~180 GB disk).
Add `video-t2v` to any preset for text-to-video (+~32 GB disk), or `anime-extra` for NoobAI-XL and Hassaku XL.

## What each pack installs

**Always:** rgthree-comfy, ComfyUI-Custom-Scripts, ComfyUI_essentials, KJNodes (ComfyUI-Manager is already in the image).

| Pack | Models | Custom nodes |
|---|---|---|
| `anime` | WAI-illustrious-SDXL v17, Illustrious XL 1.1, Pony Diffusion V6 XL, WAI-ANI-PONYXL v14 (all Civitai) | LoRA Manager (browse & download Civitai LoRAs inside ComfyUI), WD14 Tagger |
| `anime-extra` | NoobAI-XL (latest), Hassaku XL | – |
| `realistic` | Juggernaut XI, RealVisXL V5.0 (SDXL photoreal, HuggingFace), CyberRealistic Pony, WAI-REALISM-Illustrious (Civitai) | – |
| `zimage` | Z-Image Turbo 6B + Qwen3 4B encoder: very fast (8 steps), currently the strongest photoreal model for its size | – |
| `flux-krea` | FLUX.1 Krea dev fp8 + CLIP-L/T5 encoders: Flux tuned for natural, non-plastic photo look; huge Flux LoRA ecosystem | – |
| `qwen-image` | Qwen-Image 2512 fp8 + Lightning 4-step LoRA: best prompt following and in-image text | – |
| `detailer` | YOLOv8 face + hand detectors, person segmentation, SAM ViT-B | Impact Pack + Impact Subpack (FaceDetailer = ADetailer equivalent) |
| `upscale` | 4x-UltraSharp, RealESRGAN x4plus | Ultimate SD Upscale |
| `controlnet` | Xinsir ControlNet Union ProMax (SDXL: works with Illustrious/Pony for pose, depth, lineart...) | ControlNet preprocessors |
| `video-i2v` | Wan 2.2 14B image-to-video (high + low noise, fp8), Lightx2v 4-step LoRAs, UMT5 encoder, Wan VAE | VideoHelperSuite, Frame Interpolation (RIFE) |
| `video-t2v` | Wan 2.2 14B text-to-video + 4-step LoRAs | same as above |
| `video-5b` | Wan 2.2 5B text/image-to-video (fp16) | same as above |

Video packs also drop the matching official workflows into ComfyUI's workflow sidebar
(`video_wan2_2_14B_i2v`, `wan22_i2v_with_lora` = image-to-video with your own LoRA slots pre-wired, `wan22_i2v_long_chain` = 3 chained parts joined into one ~15 s video, `video_wan2_2_14B_flf2v` = first+last frame, `video_wan2_2_14B_t2v`, `video_wan2_2_5B_ti2v`).

## `civitai-dl`: download from Civitai on a running instance

Every instance gets a `civitai-dl` command. In the Jupyter terminal:

```
civitai-dl 1234567                 # a version id (from ...?modelVersionId=1234567)
civitai-dl 1234567 2345678         # several at once (e.g. Wan HIGH + LOW versions)
civitai-dl "https://civitai.com/models/827184?modelVersionId=1234567"   # or paste the page link
civitai-dl m827184                 # model id -> newest version
civitai-dl 1234567 --to checkpoints   # force a folder
```

It picks the folder from the model type (LoRA → `loras`, Checkpoint → `checkpoints`, embeddings, VAE, upscalers,
ControlNet), downloads all model files of that version (HIGH + LOW if both are in it), unzips zip archives,
skips files you already have, and uses your `CIVITAI_TOKEN`. Press **R** in ComfyUI afterwards.

## Adding your own Civitai models and LoRAs

Take the ids from the model page URL: `civitai.com/models/<MODEL>?modelVersionId=<VERSION>`.
Each entry is `MODEL` (newest version) or `MODEL@VERSION` (exact version). Separate with commas:

```
CIVITAI_LORAS=123456,234567@345678
CIVITAI_CHECKPOINTS=443821
CIVITAI_EMBEDDINGS=7808
```

Wan video LoRAs from Civitai go in `CIVITAI_LORAS` too. If a Civitai file is a `.zip` (common for Wan HIGH+LOW pairs), the script extracts the model files into the same folder and deletes the zip (`EXTRACT_ZIPS=false` turns this off). Other URLs: `EXTRA_DOWNLOADS=https://...file.safetensors|loras`.
Extra nodes: `EXTRA_NODES=https://github.com/user/repo`. **Use commas, never semicolons** (vast drops values containing `;`).

You can also edit the arrays in the script itself to change the defaults.

## The anime → animation workflow

1. Generate a still with WAI-illustrious (or Pony) using booru-style tags. Run it through FaceDetailer, then upscale.
2. Open the **video_wan2_2_14B_i2v** workflow from the sidebar, load your still as the start image,
   describe the motion in plain English ("she turns her head and smiles, hair blowing in the wind").
3. The workflow uses the 4-step Lightx2v LoRAs, so a 5-second 480p–720p clip takes about 1–3 minutes on a 4090-class GPU.
4. Optional: add a RIFE VFI node (Frame Interpolation) before saving to double the frame rate.

Tips for the image models: Illustrious and WAI like `masterpiece, best quality, amazing quality,` at the front;
Pony models want `score_9, score_8_up, score_7_up,` at the front. Use ~1024×1024 / 832×1216, CFG 5–7, Euler a, 25–30 steps.
NoobAI v-pred versions need the Euler sampler and a `ModelSamplingDiscrete (v_prediction)` node.

## Image workflow

- **`wf0_illustrious_image`**: text to image for Illustrious / Pony / SDXL checkpoints. Two LoRA slots (off by
  default, Ctrl+B to switch on), CLIP skip 2, positive + negative prompt, size presets, and a hires-fix pass with
  4x-UltraSharp that saves an upscaled, sharper version next to the base image.

## Main video workflows (recommended)

- **`wf1_image_to_video`**: upload an image; keep its aspect ratio or center-crop to a ratio you set (9:16, 16:9, 1:1 ...), and choose the size in megapixels
  (0.38 ≈ 480p, 0.88 ≈ 720p). Positive + negative prompt (negative works at full speed via NAG), your LoRA slots.
  Saves the video and its last frame.
- **`wf2_continue_from_video`**: upload a video from workflow 1; its last frame becomes the start image (aspect ratio
  from the video). Outputs the new part alone and the input video + new part joined. Load the joined video again to keep extending.

## Longer videos

Open `wan22_i2v_long_chain`. It makes 3 parts of 5 s each: every part starts from the last frame of the
previous one, gets its own prompt, and all parts are joined into one ~15 s video (about 3× the time of one clip).
Keep character and style words identical in all prompts and change only the action. The note in the workflow
explains how to switch to 2 parts or add more.

## Photoreal tips

- **Z-Image Turbo** (workflow `image_z_image_turbo` in the sidebar): write natural sentences, 8 steps, CFG 1. Fastest way to great photos.
- **Flux Krea** (`flux1_krea_dev`): natural sentences, ~20–28 steps, guidance 3.5–4.5. Use Flux.1 dev LoRAs from Civitai via `CIVITAI_LORAS`.
- **Qwen-Image 2512** (`image_qwen_Image_2512`): long detailed prompts and text in images; the Lightning LoRA cuts it to 4 steps.
- **SDXL photoreal** (Juggernaut, RealVisXL): standard checkpoint workflow, 30 steps, CFG 4–6, DPM++ 2M Karras, 832×1216.
  CyberRealistic Pony uses Pony `score_9, score_8_up,` tags; WAI-REALISM uses Illustrious-style tags. Both work with their family's LoRAs.
- Photoreal stills animate well with the `video-i2v` workflow too.

## Checking progress and troubleshooting

- Provisioning progress: Instance Portal (open button) → **Logs**, or `tail -f /var/log/portal/provisioning.log` in the Jupyter terminal.
- Anything that failed is listed in `/workspace/provisioning_failures.txt`. ComfyUI still starts.
  Most failures are a missing or wrong `CIVITAI_TOKEN`, or a Civitai model that was taken down.
- Re-run the script on a running instance: `bash <(curl -fsSL https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/comfyui-anime-video.sh)` then `supervisorctl restart comfyui`.
- If FaceDetailer refuses to load a `.pt` detector (PyTorch `weights_only` error), add the model path to
  `/workspace/ComfyUI/user/default/ComfyUI-Impact-Subpack/model-whitelist.txt`.
- Test what a preset will do without downloading anything: `DRY_RUN=1 MODEL_PACKS=... bash comfyui-anime-video.sh`.

## Saving money

- Stop (don't destroy) an instance to keep its disk with all models; you only pay storage while stopped,
  but you may have to wait for that exact machine's GPU to be free again.
- Destroying and recreating re-downloads everything (~10–20 min for the Anime + Animation preset on a fast host).
  Filter offers by **Inet Down ≥ 1000 Mbps** to keep that short.

## Creating templates via the API (optional)

The JSON files contain complete template definitions, already pointing at this repo's script:

```bash
curl -X POST https://console.vast.ai/api/v0/template/ \
  -H "Authorization: Bearer $VAST_API_KEY" -H "Content-Type: application/json" \
  -d @template-anime-video.json   # or any other template-*.json
```

The image tag `v0.46.0-cuda-12.9-py312` was current on 2026-11-27. Newer tags are listed at
https://hub.docker.com/r/vastai/comfy/tags (use a `cuda-12.9` tag unless the host driver supports CUDA 13).
