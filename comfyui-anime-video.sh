#!/bin/bash
# =============================================================================
#  vast.ai ComfyUI provisioning script
#  Pony / Illustrious + photoreal image generation + Wan 2.2 animation
#
#  Use with the vastai/comfy image (vast.ai "ComfyUI" recommended template).
#  Set this file's raw URL as the template's PROVISIONING_SCRIPT env var.
#
#  Everything is controlled by environment variables (set them in the template):
#
#    MODEL_PACKS        Comma-separated packs to install.
#                       Default: anime,detailer,upscale,video-i2v
#                       Available:
#                         anime        Illustrious + Pony checkpoints, LoRA tools
#                         anime-extra  NoobAI-XL and Hassaku XL checkpoints
#                         realistic    SDXL photoreal: Juggernaut XI, RealVisXL V5,
#                                      CyberRealistic Pony, WAI-REALISM-Illustrious
#                         zimage       Z-Image Turbo (fast, top photoreal, 16 GB)
#                         flux-krea    FLUX.1 Krea dev fp8 (photoreal Flux, 24 GB)
#                         qwen-image   Qwen-Image 2512 fp8 + 4-step LoRA (24-48 GB)
#                         detailer     Face/hand/person detailer (Impact Pack)
#                         upscale      4x-UltraSharp, RealESRGAN, Ultimate SD Upscale
#                         controlnet   SDXL ControlNet Union ProMax + preprocessors
#                         video-i2v    Wan 2.2 14B image-to-video (+4-step LoRAs)
#                         video-t2v    Wan 2.2 14B text-to-video (+4-step LoRAs)
#                         video-5b     Wan 2.2 5B text/image-to-video (small GPUs)
#
#    CIVITAI_TOKEN      Civitai API key (needed for most Civitai downloads)
#    HF_TOKEN           HuggingFace token (optional, only for gated models)
#
#    Add your own Civitai files. Each entry is a Civitai MODEL id (latest
#    version) or MODEL@VERSION (pinned version), comma-separated:
#    (the ids are in the model page URL: civitai.com/models/<MODEL>?modelVersionId=<VERSION>)
#    CIVITAI_CHECKPOINTS   e.g. "827184,257749@290640"
#    CIVITAI_LORAS         e.g. "12345,67890@111213"   (SDXL and Wan LoRAs alike)
#    CIVITAI_EMBEDDINGS    e.g. "4629"
#
#    EXTRA_DOWNLOADS    Comma-separated "URL|models-subfolder", e.g.
#                       "https://huggingface.co/x/y/resolve/main/z.safetensors|loras"
#    EXTRA_NODES        Comma-separated git URLs of extra custom nodes
#    MAX_PARALLEL       Parallel downloads (default 4)
#    EXTRACT_ZIPS       "false" to keep downloaded .zip files instead of extracting
#                       them (default: zips are extracted in place and deleted)
#    AUTO_UPDATE        "false" to skip git pull of already-installed nodes
#    IDLE_STOP_MIN      destroy the instance after this many idle minutes (idle-watchdog.sh)
#    DRY_RUN            "1" to print what would happen without doing it
#
#  Use commas, never semicolons: vast.ai drops env values containing ";".
# =============================================================================

set -uo pipefail

[[ -f /venv/main/bin/activate ]] && . /venv/main/bin/activate

WORKSPACE=${WORKSPACE:-/workspace}
COMFYUI_DIR=${COMFYUI_DIR:-${WORKSPACE}/ComfyUI}
M="${COMFYUI_DIR}/models"
WF_DIR="${COMFYUI_DIR}/user/default/workflows"
MODEL_PACKS=${MODEL_PACKS:-anime,detailer,upscale,video-i2v}
MAX_PARALLEL=${MAX_PARALLEL:-4}
DRY_RUN=${DRY_RUN:-0}
REPO_RAW=${REPO_RAW:-https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main}
FAIL_LOG="${WORKSPACE}/provisioning_failures.txt"

HF="https://huggingface.co"
WAN="${HF}/Comfy-Org/Wan_2.2_ComfyUI_Repackaged/resolve/main/split_files"
WF_BASE="https://raw.githubusercontent.com/Comfy-Org/workflow_templates/main/templates"

NODES=()        # git URLs
DOWNLOADS=()    # "URL|absolute-dir[|filename]"
CIVITAI=()      # "spec|absolute-dir"
WORKFLOWS=()    # URLs

log() { printf '[provision %s] %s\n' "$(date +%H:%M:%S)" "$*"; }
fail() { log "FAILED: $*"; echo "$*" >> "$FAIL_LOG"; }
has_pack() { [[ ",${MODEL_PACKS// /}," == *",$1,"* ]]; }

# Split a comma-separated env var into the named array (skips blanks / #comments)
split_csv() {
    local -n _out=$1
    local item
    IFS=',' read -ra _items <<< "${2:-}"
    for item in "${_items[@]}"; do
        item="${item#"${item%%[![:space:]]*}"}"
        item="${item%"${item##*[![:space:]]}"}"
        [[ -z $item || $item == \#* ]] && continue
        _out+=("$item")
    done
}

# ----------------------------------------------------------------------------
#  Packs
# ----------------------------------------------------------------------------

# Always installed: small quality-of-life nodes
NODES+=(
    "https://github.com/rgthree/rgthree-comfy"
    "https://github.com/pythongosssss/ComfyUI-Custom-Scripts"
    "https://github.com/cubiq/ComfyUI_essentials"
    "https://github.com/kijai/ComfyUI-KJNodes"
)

if has_pack anime; then
    NODES+=(
        "https://github.com/willmiao/ComfyUI-Lora-Manager"      # browse/download Civitai LoRAs inside ComfyUI
        "https://github.com/pythongosssss/ComfyUI-WD14-Tagger"  # booru tags from an image
    )
    CIVITAI+=(
        "827184@2883731|${M}/checkpoints"   # WAI-illustrious-SDXL v17 (easy, great default anime model)
        "1252206|${M}/checkpoints"          # Illustrious XL 1.1 (official base, best LoRA compatibility)
        "257749@290640|${M}/checkpoints"    # Pony Diffusion V6 XL (base for Pony LoRAs)
        "404154@1767402|${M}/checkpoints"   # WAI-ANI-PONYXL v14 (polished Pony anime merge)
    )
fi

if has_pack anime || has_pack realistic; then
    WORKFLOWS+=( "https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/workflows/wf0_illustrious_image.json" )
fi

if has_pack anime-extra; then
    CIVITAI+=(
        "833294|${M}/checkpoints"           # NoobAI-XL (latest; v-pred versions need Euler + v-prediction)
        "140272|${M}/checkpoints"           # Hassaku XL (Illustrious)
    )
fi

if has_pack realistic; then
    DOWNLOADS+=(
        "${HF}/RunDiffusion/Juggernaut-XI-v11/resolve/main/Juggernaut-XI-byRunDiffusion.safetensors|${M}/checkpoints"
        "${HF}/SG161222/RealVisXL_V5.0/resolve/main/RealVisXL_V5.0_fp32.safetensors|${M}/checkpoints"
    )
    CIVITAI+=(
        "443821|${M}/checkpoints"           # CyberRealistic Pony (realistic Pony; uses Pony LoRAs)
        "2233797@2514670|${M}/checkpoints"  # WAI-REALISM-Illustrious v1.0 (realistic Illustrious)
    )
fi

if has_pack zimage; then
    DOWNLOADS+=(
        "${HF}/Comfy-Org/z_image_turbo/resolve/main/split_files/diffusion_models/z_image_turbo_bf16.safetensors|${M}/diffusion_models"
        "${HF}/Comfy-Org/z_image_turbo/resolve/main/split_files/text_encoders/qwen_3_4b.safetensors|${M}/text_encoders"
        "${HF}/Comfy-Org/z_image_turbo/resolve/main/split_files/vae/ae.safetensors|${M}/vae"
    )
    WORKFLOWS+=( "${WF_BASE}/image_z_image_turbo.json" )
fi

if has_pack flux-krea; then
    DOWNLOADS+=(
        "${HF}/Comfy-Org/FLUX.1-Krea-dev_ComfyUI/resolve/main/split_files/diffusion_models/flux1-krea-dev_fp8_scaled.safetensors|${M}/diffusion_models"
        "${HF}/comfyanonymous/flux_text_encoders/resolve/main/clip_l.safetensors|${M}/text_encoders"
        "${HF}/comfyanonymous/flux_text_encoders/resolve/main/t5xxl_fp16.safetensors|${M}/text_encoders"
        "${HF}/Comfy-Org/Lumina_Image_2.0_Repackaged/resolve/main/split_files/vae/ae.safetensors|${M}/vae"
    )
    WORKFLOWS+=( "${WF_BASE}/flux1_krea_dev.json" )
fi

if has_pack qwen-image; then
    DOWNLOADS+=(
        "${HF}/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files/diffusion_models/qwen_image_2512_fp8_e4m3fn.safetensors|${M}/diffusion_models"
        "${HF}/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files/text_encoders/qwen_2.5_vl_7b_fp8_scaled.safetensors|${M}/text_encoders"
        "${HF}/Comfy-Org/Qwen-Image_ComfyUI/resolve/main/split_files/vae/qwen_image_vae.safetensors|${M}/vae"
        "${HF}/lightx2v/Qwen-Image-2512-Lightning/resolve/main/Qwen-Image-2512-Lightning-4steps-V1.0-fp32.safetensors|${M}/loras"
    )
    WORKFLOWS+=( "${WF_BASE}/image_qwen_Image_2512.json" )
fi

if has_pack detailer; then
    NODES+=(
        "https://github.com/ltdrdata/ComfyUI-Impact-Pack"
        "https://github.com/ltdrdata/ComfyUI-Impact-Subpack"
    )
    DOWNLOADS+=(
        "${HF}/Bingsu/adetailer/resolve/main/face_yolov8m.pt|${M}/ultralytics/bbox"
        "${HF}/Bingsu/adetailer/resolve/main/hand_yolov8s.pt|${M}/ultralytics/bbox"
        "${HF}/Bingsu/adetailer/resolve/main/person_yolov8m-seg.pt|${M}/ultralytics/segm"
        "https://dl.fbaipublicfiles.com/segment_anything/sam_vit_b_01ec64.pth|${M}/sams"
    )
fi

if has_pack upscale; then
    NODES+=( "https://github.com/ssitu/ComfyUI_UltimateSDUpscale" )
    DOWNLOADS+=(
        "${HF}/Kim2091/UltraSharp/resolve/main/4x-UltraSharp.safetensors|${M}/upscale_models"
        "${HF}/Comfy-Org/Real-ESRGAN_repackaged/resolve/main/RealESRGAN_x4plus.safetensors|${M}/upscale_models"
    )
fi

if has_pack controlnet; then
    NODES+=( "https://github.com/Fannovel16/comfyui_controlnet_aux" )
    DOWNLOADS+=(
        "${HF}/xinsir/controlnet-union-sdxl-1.0/resolve/main/diffusion_pytorch_model_promax.safetensors|${M}/controlnet|controlnet-union-sdxl-promax.safetensors"
    )
fi

if has_pack video-i2v || has_pack video-t2v || has_pack video-5b; then
    NODES+=(
        "https://github.com/Kosinkadink/ComfyUI-VideoHelperSuite"
        "https://github.com/Fannovel16/ComfyUI-Frame-Interpolation"  # RIFE: smoother / longer clips
    )
    DOWNLOADS+=(
        "${WAN}/text_encoders/umt5_xxl_fp8_e4m3fn_scaled.safetensors|${M}/text_encoders"
    )
fi

if has_pack video-i2v || has_pack video-t2v; then
    DOWNLOADS+=( "${WAN}/vae/wan_2.1_vae.safetensors|${M}/vae" )
fi

if has_pack video-i2v; then
    DOWNLOADS+=(
        "${WAN}/diffusion_models/wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors|${M}/diffusion_models"
        "${WAN}/diffusion_models/wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors|${M}/diffusion_models"
        "${WAN}/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors|${M}/loras"
        "${WAN}/loras/wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors|${M}/loras"
    )
    WORKFLOWS+=(
        "${WF_BASE}/video_wan2_2_14B_i2v.json"
        "${WF_BASE}/video_wan2_2_14B_flf2v.json"   # first + last frame -> video
        "https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/workflows/wan22_i2v_with_lora.json"
        "https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/workflows/wan22_i2v_long_chain.json"
        "https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/workflows/wf1_image_to_video.json"
        "https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/workflows/wf2_continue_from_video.json"
    )
fi

if has_pack video-t2v; then
    DOWNLOADS+=(
        "${WAN}/diffusion_models/wan2.2_t2v_high_noise_14B_fp8_scaled.safetensors|${M}/diffusion_models"
        "${WAN}/diffusion_models/wan2.2_t2v_low_noise_14B_fp8_scaled.safetensors|${M}/diffusion_models"
        "${WAN}/loras/wan2.2_t2v_lightx2v_4steps_lora_v1.1_high_noise.safetensors|${M}/loras"
        "${WAN}/loras/wan2.2_t2v_lightx2v_4steps_lora_v1.1_low_noise.safetensors|${M}/loras"
    )
    WORKFLOWS+=( "${WF_BASE}/video_wan2_2_14B_t2v.json" )
fi

if has_pack video-5b; then
    DOWNLOADS+=(
        "${WAN}/diffusion_models/wan2.2_ti2v_5B_fp16.safetensors|${M}/diffusion_models"
        "${WAN}/vae/wan2.2_vae.safetensors|${M}/vae"
    )
    WORKFLOWS+=( "${WF_BASE}/video_wan2_2_5B_ti2v.json" )
fi

# ----------------------------------------------------------------------------
#  User extras from env vars
# ----------------------------------------------------------------------------
_tmp=(); split_csv _tmp "${CIVITAI_CHECKPOINTS:-}"; for s in "${_tmp[@]}"; do CIVITAI+=("$s|${M}/checkpoints"); done
_tmp=(); split_csv _tmp "${CIVITAI_LORAS:-}";       for s in "${_tmp[@]}"; do CIVITAI+=("$s|${M}/loras"); done
_tmp=(); split_csv _tmp "${CIVITAI_EMBEDDINGS:-}";  for s in "${_tmp[@]}"; do CIVITAI+=("$s|${M}/embeddings"); done
_tmp=(); split_csv _tmp "${EXTRA_DOWNLOADS:-}"
for e in "${_tmp[@]}"; do
    [[ $e == *"|"* ]] || { log "EXTRA_DOWNLOADS entry needs URL|subfolder: $e"; continue; }
    DOWNLOADS+=("${e%%|*}|${M}/${e#*|}")
done
split_csv NODES "${EXTRA_NODES:-}"

# ----------------------------------------------------------------------------
#  Download helpers
# ----------------------------------------------------------------------------

# dl_url URL DIR [FILENAME]
dl_url() {
    local url=$1 dir=$2 name=${3:-}
    [[ -z $name ]] && name=$(basename "${url%%\?*}")
    local out="${dir}/${name}"
    if [[ -s $out ]]; then log "exists, skipping: ${name}"; return 0; fi
    if [[ -e ${out}.extracted ]]; then log "already extracted, skipping: ${name}"; return 0; fi
    if [[ $DRY_RUN == 1 ]]; then log "would download ${url} -> ${out}"; return 0; fi
    mkdir -p "$dir"
    local auth=()
    if [[ $url =~ ^https://huggingface\.co/ && -n ${HF_TOKEN:-} ]]; then
        auth=(-H "Authorization: Bearer ${HF_TOKEN}")
    elif [[ $url =~ ^https://civitai\.com/ && -n ${CIVITAI_TOKEN:-} ]]; then
        auth=(-H "Authorization: Bearer ${CIVITAI_TOKEN}")
    fi
    log "downloading: ${name}"
    # curl drops the Authorization header when a redirect changes host (CDN), as it should.
    if curl -fL --retry 5 --retry-delay 3 --retry-all-errors -sS \
            ${auth[@]+"${auth[@]}"} -o "${out}.part" "$url"; then
        mv "${out}.part" "$out"
        log "done: ${name} ($(du -h "$out" | cut -f1))"
        maybe_extract "$out"
    else
        rm -f "${out}.part"
        fail "download ${url}"
    fi
}

# If FILE is a zip archive (by content, not just name), extract the model files in it
# next to it (flattened), then delete the zip and leave a FILE.extracted marker so
# re-runs skip it. Set EXTRACT_ZIPS=false to keep zips as they are.
maybe_extract() {
    local f=$1
    [[ ${EXTRACT_ZIPS:-true} == "false" ]] && return 0
    [[ $(head -c 4 "$f" | od -An -tx1 | tr -d ' \n') == "504b0304" ]] || return 0
    log "extracting zip: $(basename "$f")"
    if python3 -I - "$f" <<'PY'
import os, sys, zipfile
zpath = sys.argv[1]
dest = os.path.dirname(zpath)
keep = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".json", ".txt", ".png", ".jpg", ".jpeg", ".webp")
n = 0
with zipfile.ZipFile(zpath) as z:
    for info in z.infolist():
        if info.is_dir():
            continue
        base = os.path.basename(info.filename)
        if not base or base.startswith(".") or "__MACOSX" in info.filename:
            continue
        if not base.lower().endswith(keep):
            continue
        target = os.path.join(dest, base)
        if os.path.exists(target):
            print(f"  exists, not overwriting: {base}")
            continue
        with z.open(info) as src, open(target + ".part", "wb") as dst:
            while True:
                chunk = src.read(1 << 20)
                if not chunk:
                    break
                dst.write(chunk)
        os.replace(target + ".part", target)
        print(f"  extracted: {base}")
        n += 1
print(f"  {n} file(s) extracted")
PY
    then
        rm -f "$f"
        : > "${f}.extracted"
    else
        fail "extract zip ${f}"
    fi
}

# civitai_get SPEC DIR   (SPEC = MODEL_ID or MODEL_ID@VERSION_ID or @VERSION_ID)
civitai_get() {
    local spec=${1// /} dir=$2 api
    if [[ $spec == *@* ]]; then
        api="https://civitai.com/api/v1/model-versions/${spec#*@}"
    else
        api="https://civitai.com/api/v1/models/${spec}"
    fi
    local auth=()
    [[ -n ${CIVITAI_TOKEN:-} ]] && auth=(-H "Authorization: Bearer ${CIVITAI_TOKEN}")
    local info
    info=$(curl -fsSL --retry 3 ${auth[@]+"${auth[@]}"} "$api" | python3 -c '
import json, sys
d = json.load(sys.stdin)
v = d["modelVersions"][0] if "modelVersions" in d else d
files = v.get("files") or []
pick = next((f for f in files if f.get("primary")), None) \
    or next((f for f in files if f.get("type") == "Model"), None) \
    or (files[0] if files else None)
if not pick:
    sys.exit(1)
print(pick["downloadUrl"] + "\t" + pick["name"])
' 2>/dev/null) || { fail "civitai lookup ${spec} (bad id, or token needed?)"; return 0; }
    local url=${info%%$'\t'*} name=${info#*$'\t'}
    name=${name//\//_}
    dl_url "$url" "$dir" "$name"
}

run_downloads() {
    local e url dir name
    throttle() { while (( $(jobs -rp | wc -l) >= MAX_PARALLEL )); do wait -n 2>/dev/null || true; done; }
    local -A queued=()
    for e in "${DOWNLOADS[@]}"; do
        IFS='|' read -r url dir name <<< "$e"
        local key="${dir}/${name:-$(basename "${url%%\?*}")}"
        [[ -n ${queued[$key]:-} ]] && continue   # same file wanted by two packs
        queued[$key]=1
        throttle; dl_url "$url" "$dir" "$name" &
    done
    for e in "${CIVITAI[@]}"; do
        throttle; civitai_get "${e%%|*}" "${e#*|}" &
    done
    wait
}

install_node() {
    local repo=$1
    local dir="${COMFYUI_DIR}/custom_nodes/$(basename "${repo%.git}")"
    if [[ $DRY_RUN == 1 ]]; then log "would install node ${repo}"; return 0; fi
    if [[ -d ${dir}/.git ]]; then
        if [[ ${AUTO_UPDATE:-true} != "false" ]]; then
            log "updating node: ${repo##*/}"
            git -C "$dir" pull -q --ff-only || log "git pull failed for ${repo##*/} (keeping current version)"
        fi
    else
        log "installing node: ${repo##*/}"
        git clone -q --recursive "$repo" "$dir" || { fail "git clone ${repo}"; return 0; }
    fi
    if [[ -f ${dir}/requirements.txt ]]; then
        # Never let a node replace the image's tuned torch build
        grep -vE '^[[:space:]]*(torch|torchvision|torchaudio|torchcodec)([[:space:]]*[<>=!~;[].*)?[[:space:]]*$' \
            "${dir}/requirements.txt" > /tmp/node-req.txt
        if command -v uv >/dev/null; then
            uv pip install --no-cache -q -r /tmp/node-req.txt || fail "requirements for ${repo##*/}"
        else
            pip install --no-cache-dir -q -r /tmp/node-req.txt || fail "requirements for ${repo##*/}"
        fi
    fi
}

# Install the civitai-dl helper command (download any Civitai model by version id)
install_tools() {
    local url="${TOOLS_BASE:-https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main/tools}/civitai-dl"
    if [[ $DRY_RUN == 1 ]]; then log "would install civitai-dl from ${url}"; return 0; fi
    if curl -fsSL --retry 3 "$url" -o /tmp/civitai-dl; then
        install -m 755 /tmp/civitai-dl /usr/local/bin/civitai-dl 2>/dev/null \
            || sudo install -m 755 /tmp/civitai-dl /usr/local/bin/civitai-dl \
            || fail "install civitai-dl"
        log "installed: civitai-dl (run 'civitai-dl --help')"
    else
        fail "download civitai-dl from ${url}"
    fi
}

# ----------------------------------------------------------------------------
#  Main
# ----------------------------------------------------------------------------
# Idle watchdog: destroys the instance after IDLE_STOP_MIN minutes without GPU
# work or traffic (off unless IDLE_STOP_MIN is set; the launcher sets it).
install_idle_watchdog() {
    [[ -n ${IDLE_STOP_MIN:-} ]] || return 0
    if [[ $DRY_RUN == 1 ]]; then log "would install idle-watchdog (${IDLE_STOP_MIN} min)"; return 0; fi
    if ! curl -fsSL "${REPO_RAW}/idle-watchdog.sh" -o /opt/idle-watchdog.sh; then
        fail "download of idle-watchdog.sh from ${REPO_RAW}"
        return 1
    fi
    chmod 700 /opt/idle-watchdog.sh
    cat > /etc/supervisor/conf.d/idle-watchdog.conf << 'EOF'
[program:idle-watchdog]
command=/opt/idle-watchdog.sh
autostart=true
autorestart=true
startsecs=0
stdout_logfile=/dev/stdout
stdout_logfile_maxbytes=0
redirect_stderr=true
EOF
    supervisorctl reread >/dev/null && supervisorctl update >/dev/null || fail "supervisor service idle-watchdog"
}

main() {
    log "ComfyUI dir: ${COMFYUI_DIR}"
    log "packs: ${MODEL_PACKS}"
    log "queued: ${#NODES[@]} nodes, ${#DOWNLOADS[@]} files, ${#CIVITAI[@]} Civitai files, ${#WORKFLOWS[@]} workflows"
    if [[ ${#CIVITAI[@]} -gt 0 && -z ${CIVITAI_TOKEN:-} ]]; then
        log "WARNING: CIVITAI_TOKEN is not set; most Civitai downloads will fail without it"
    fi
    [[ $DRY_RUN == 1 ]] || : > "$FAIL_LOG"
    install_idle_watchdog

    # Avoid "dubious ownership" git errors (provisioning runs as root)
    export GIT_CONFIG_GLOBAL=/tmp/temporary-git-config
    git config --file "$GIT_CONFIG_GLOBAL" --add safe.directory '*'

    install_tools

    # Downloads run in the background while nodes install
    run_downloads &
    local dl_pid=$!

    local repo
    declare -A seen=()
    for repo in "${NODES[@]}"; do
        [[ -n ${seen[$repo]:-} ]] && continue
        seen[$repo]=1
        install_node "$repo"
    done

    local wf
    for wf in "${WORKFLOWS[@]}"; do
        dl_url "$wf" "$WF_DIR"
    done

    log "waiting for model downloads to finish..."
    wait "$dl_pid"

    if [[ -s $FAIL_LOG ]]; then
        log "Finished WITH FAILURES (see ${FAIL_LOG}):"
        cat "$FAIL_LOG"
    else
        log "Provisioning complete. ComfyUI will start now."
    fi
    # Exit 0 so a single bad Civitai id does not block ComfyUI from starting.
    return 0
}

if [[ -f /.noprovisioning ]]; then
    log "/.noprovisioning present, skipping"
    exit 0
fi
main "$@"
