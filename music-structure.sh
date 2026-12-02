#!/bin/bash
# =============================================================================
#  vast.ai music structure API provisioning script
#  All-In-One (all-in-one-infer): sections with labels, beats, downbeats, BPM
#
#  Use with the vastai/pytorch image. Set this file's raw URL as the
#  template's PROVISIONING_SCRIPT env var.
#
#  Installs all-in-one-infer (pure-PyTorch All-In-One: no NATTEN or madmom
#  builds) into /venv/main, starts music-structure-api.py on 127.0.0.1:18010
#  under supervisor, and the instance's auth proxy publishes it on port 8010
#  (Bearer token). When the model is loaded, the URL and key are written to
#
#      cat /workspace/structure-api-info.txt      (Jupyter terminal or SSH)
#
#  Environment variables:
#    STRUCTURE_MODEL   harmonix-all (default) or harmonix-fold0 … harmonix-fold7
#    STRUCTURE_MAX_MB  largest upload in MB (default 300)
#    AIO_VERSION       pin all-in-one-infer, e.g. "3.1.0" (default: latest)
#    REPO_RAW          where music-structure-api.py and idle-watchdog.sh are downloaded from
#    IDLE_STOP_MIN     destroy the instance after this many idle minutes (see idle-watchdog.sh)
#                      (default: this repository's main branch)
#    HF_TOKEN          optional, HuggingFace token
#    DRY_RUN           "1" to print what would happen without doing it
#
#  Use commas, never semicolons, in template env values.
# =============================================================================

set -uo pipefail

WORKSPACE=${WORKSPACE:-/workspace}
APP_DIR="${WORKSPACE}/music-structure"
INFO="${WORKSPACE}/structure-api-info.txt"
FAIL_LOG="${WORKSPACE}/provisioning_failures.txt"
REPO_RAW=${REPO_RAW:-https://raw.githubusercontent.com/CrookedDuck/cloud_ai_templates/main}
AIO_VERSION=${AIO_VERSION:-}
DRY_RUN=${DRY_RUN:-0}
PY=/venv/main/bin/python

log() { printf '[provision %s] %s\n' "$(date +%H:%M:%S)" "$*"; }
fail() { log "FAILED: $*"; echo "$*" >> "$FAIL_LOG"; }
run() { if [[ $DRY_RUN == 1 ]]; then log "DRY_RUN: $*"; else "$@"; fi; }

log "STRUCTURE_MODEL=${STRUCTURE_MODEL:-harmonix-all}"
[[ -x $PY ]] || PY=$(command -v python3)
run mkdir -p "$APP_DIR" "${WORKSPACE}/hf-cache"

# -----------------------------------------------------------------------------
#  Python packages (torch comes with the image and is not replaced)
# -----------------------------------------------------------------------------
install_torchaudio_shim() {
    local site
    site=$($PY -c "import sysconfig; print(sysconfig.get_paths()['purelib'])") || return 1
    mkdir -p "${site}/torchaudio" || return 1
    cat > "${site}/torchaudio/__init__.py" << 'PYEOF'
"""Minimal stand-in for torchaudio, written by music-structure.sh.

No torchaudio build exists for this torch version. Only load() is provided,
backed by soundfile (wav, flac, ogg and, with libsndfile >= 1.1, mp3).
"""
import soundfile as _sf
import torch as _torch

__version__ = "0.0.0+soundfile-shim"


def load(path, *args, **kwargs):
    data, sr = _sf.read(str(path), dtype="float32", always_2d=True)
    return _torch.from_numpy(data.T).contiguous(), sr
PYEOF
    $PY -c "import torchaudio" || return 1
}

install_packages() {
    local pkg="all-in-one-infer"
    [[ -n $AIO_VERSION ]] && pkg="all-in-one-infer==${AIO_VERSION}"
    if [[ $DRY_RUN != 1 ]] && $PY -c "import allin1_infer" 2>/dev/null && [[ -z $AIO_VERSION ]]; then
        log "all-in-one-infer already installed"
    else
        log "Installing ${pkg}"
        run $PY -m pip install -q --no-cache-dir "$pkg" || return 1
    fi
    # torchaudio must match the image's torch build.
    if [[ $DRY_RUN != 1 ]] && ! $PY -c "import torchaudio" 2>/dev/null; then
        local tv cu
        tv=$($PY -c "import torch; print(torch.__version__.split('+')[0])")
        cu=$($PY -c "import torch; print('cu' + (torch.version.cuda or '').replace('.', '') if torch.version.cuda else 'cpu')")
        log "Installing torchaudio ${tv} (${cu})"
        # Try the matching CUDA build, then PyPI, then the CPU build (torchaudio
        # needs no GPU code here). Never let pip replace the image's torch.
        local ok=0 src
        for src in "--index-url https://download.pytorch.org/whl/${cu}" "" "--index-url https://download.pytorch.org/whl/cpu"; do
            # shellcheck disable=SC2086
            if $PY -m pip install --no-cache-dir --no-deps "torchaudio==${tv}" $src >> "${WORKSPACE}/torchaudio-install.log" 2>&1 \
                && $PY -c "import torchaudio" >> "${WORKSPACE}/torchaudio-install.log" 2>&1; then
                ok=1; break
            fi
            log "torchaudio ${tv} not available from ${src:-PyPI}, trying the next source"
        done
        if [[ $ok != 1 ]]; then
            # Newer torch releases have no torchaudio build. all-in-one-infer only
            # uses torchaudio.load for compressed input; wav and flac are read with
            # soundfile. A small soundfile-backed stand-in covers that call.
            log "No torchaudio build matches torch ${tv}; installing a soundfile-based stand-in"
            install_torchaudio_shim || return 1
        fi
    fi
}
install_packages || fail "Python packages (all-in-one-infer / torchaudio)"

# -----------------------------------------------------------------------------
#  The API server
# -----------------------------------------------------------------------------
if ! run curl -fsSL "${REPO_RAW}/music-structure-api.py" -o "${APP_DIR}/music-structure-api.py"; then
    fail "download of music-structure-api.py from ${REPO_RAW}"
fi

if [[ $DRY_RUN == 1 ]]; then
    log "DRY_RUN: would write supervisor services music-structure and structure-api-check"
    exit 0
fi

cat > /opt/supervisor-scripts/music-structure.sh << EOF
#!/bin/bash
# Started by supervisor. Generated by music-structure.sh.
source /etc/environment 2>/dev/null || true
export HF_HOME="${WORKSPACE}/hf-cache"
export STRUCTURE_PORT=18010
export STRUCTURE_WORK="${APP_DIR}/tmp"
cd "${APP_DIR}"
exec ${PY} -u "${APP_DIR}/music-structure-api.py"
EOF
chmod +x /opt/supervisor-scripts/music-structure.sh

cat > /etc/supervisor/conf.d/music-structure.conf << 'EOF'
[program:music-structure]
environment=PROC_NAME="%(program_name)s"
command=/opt/supervisor-scripts/music-structure.sh
autostart=true
autorestart=true
startsecs=5
stopasgroup=true
killasgroup=true
stdout_logfile=/dev/stdout
stdout_logfile_maxbytes=0
redirect_stderr=true
EOF

# Once per boot: wait for the model, then write the connection details.
cat > /opt/structure-api-check.sh << 'EOF'
#!/bin/bash
# Generated by music-structure.sh.
source /etc/environment 2>/dev/null || true
INFO="${WORKSPACE:-/workspace}/structure-api-info.txt"
log() { printf '[structure-api %s] %s\n' "$(date +%H:%M:%S)" "$*"; }
deadline=$(( $(date +%s) + 30 * 60 ))
status=""
until [[ $status == ok ]]; do
    status=$(curl -fs http://127.0.0.1:18010/health 2>/dev/null |
             python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])' 2>/dev/null)
    if [[ $status == error ]] || (( $(date +%s) > deadline )); then
        log "Model not ready (${status:-no answer}). Check: supervisorctl tail -f music-structure"
        echo "Model not ready. Check the log: supervisorctl tail -f music-structure" > "$INFO"
        exit 1
    fi
    [[ $status == ok ]] || sleep 10
done
device=$(curl -fs http://127.0.0.1:18010/health | python3 -c 'import json,sys; print(json.load(sys.stdin)["device"])')
ip=${PUBLIC_IPADDR:-<instance IP>}
port=${VAST_TCP_PORT_8010:-}
if [[ -z $port ]]; then
    log "Port 8010 is not exposed on this instance: add -p 8010:8010 to the template's Docker options and rent again"
    port="<NOT EXPOSED: add -p 8010:8010 to the template's ports and rent a new instance>"
fi
umask 077
cat > "$INFO" << INFO_EOF
Music structure API (All-In-One)
================================
Status     : ready on ${device}

Base URL   : http://${ip}:${port}
API key    : ${OPEN_BUTTON_TOKEN:-<see the Open button link: ...?token=...>}
             (sent as "Authorization: Bearer <key>")

HTTPS with a valid certificate: Instance Portal -> Tunnels -> the
trycloudflare.com link for port 8010 (same key; the link changes on each start).

Test from your computer:
  curl http://${ip}:${port}/health -H "Authorization: Bearer <key>"
  curl http://${ip}:${port}/analyze -H "Authorization: Bearer <key>" --data-binary @song.flac

IP, port and key belong to this instance: after a restart or on a new
instance, read this file again.
INFO_EOF
log "Ready. Connection details written to ${INFO}"
EOF
chmod 700 /opt/structure-api-check.sh

cat > /etc/supervisor/conf.d/structure-api-check.conf << 'EOF'
[program:structure-api-check]
command=/opt/structure-api-check.sh
autostart=true
autorestart=false
startsecs=0
stdout_logfile=/dev/stdout
stdout_logfile_maxbytes=0
redirect_stderr=true
EOF

# Idle watchdog: destroys the instance after IDLE_STOP_MIN minutes without use
# (off unless IDLE_STOP_MIN is set; the launcher sets it). See idle-watchdog.sh.
if curl -fsSL "${REPO_RAW}/idle-watchdog.sh" -o /opt/idle-watchdog.sh; then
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
else
    fail "download of idle-watchdog.sh from ${REPO_RAW}"
fi

supervisorctl reread >/dev/null && supervisorctl update >/dev/null || fail "supervisor services"

if [[ -s $FAIL_LOG ]]; then
    log "Finished with failures, see ${FAIL_LOG}"
else
    log "Done. The model loads in the background (first start downloads its weights)."
    log "Follow it with: supervisorctl tail -f music-structure"
    log "When it is ready, the API URL and key are in ${INFO}"
fi
