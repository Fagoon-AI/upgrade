#!/usr/bin/env bash
# Build the Upgrade desktop app (no Docker needed on the user's computer).
#
#   desktop/build/build.sh windows   -> dist/Upgrade-Setup-<version>.exe  (built on Linux)
#   desktop/build/build.sh linux     -> dist/upgrade-linux/                (same layout, for testing)
#   STAGE_ONLY=1 desktop/build/build.sh windows   -> only dist/upgrade-windows/, no installer
#
# Requirements on the build machine (Linux): uv, npm, curl, unzip, git, cmake,
# ninja, a C/C++ compiler, and for Windows also g++-mingw-w64-x86-64-posix and
# nsis (makensis). Run from anywhere inside the repo.
#
# Optional, for Windows: cargo with the x86_64-pc-windows-gnu target
# (rustup target add x86_64-pc-windows-gnu). With it the package gets the native
# companion, desktop/native; without it only the Python one. NATIVE_COMPANION=0
# leaves it out, NATIVE_COMPANION=1 makes a missing cargo an error.
#
# Everything downloaded is cached in $CACHE (default: ~/.cache/upgrade-desktop).
set -euo pipefail

TARGET="${1:-windows}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
CACHE="${CACHE:-$HOME/.cache/upgrade-desktop}"
OUT="${OUT:-$REPO/dist}"
STAGE="$OUT/upgrade-$TARGET"

PY_VERSION="3.12.10"
NODE_VERSION="22.12.0"
MSVC_VERSION="14.51.36231"
MSVC_WHEEL="msvc_runtime-$MSVC_VERSION-cp312-cp312-win_amd64.whl"
# Chat models. The first is the default; the second is smaller and about twice as fast.
MODEL_NAME="qwen2.5:1.5b"
MODEL_URL="https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"
MODEL_FILE="qwen2.5-1.5b-instruct-q4_k_m.gguf"
FAST_NAME="qwen3:0.6b"
FAST_URL="https://huggingface.co/unsloth/Qwen3-0.6B-GGUF/resolve/main/Qwen3-0.6B-Q4_K_M.gguf"
FAST_FILE="Qwen3-0.6B-Q4_K_M.gguf"
# NSIS cannot write an installer over 2 GB. With Live's speech models the Windows
# payload no longer fits both chat models, so the smaller one is left out there
# (FAST_MODEL=1 puts it back; something else of that size then has to go). To add
# it after installing, put the file in models\ and its entry in models\models.json.
if [ "$TARGET" = windows ]; then FAST_MODEL="${FAST_MODEL:-0}"; else FAST_MODEL="${FAST_MODEL:-1}"; fi
# Embedding model for the Knowledge Base (768 dims, zero-padded to 1536 by the backend).
EMBED_NAME="nomic-embed-text"
# Live's offline speech: https://github.com/k2-fsa/sherpa-onnx/releases
SHERPA_MODELS="https://github.com/k2-fsa/sherpa-onnx/releases/download"
WHISPER_SIZE="${WHISPER_SIZE:-base}"            # tiny, base, small, medium: bigger hears better, slower
# The assistant's voices, one per word: id|archive|Name|Accent|gender|speed. The
# first is the default. Both are Piper voices trained on public-domain LibriVox
# recordings (their MODEL_CARD is installed beside them).
VOICES="${VOICES:-john|vits-piper-en_US-john-medium|John|American|male|1.08 cori|vits-piper-en_GB-cori-medium|Cori|British|female|1.0}"
# Hears the wake phrase ("Hey <name>") while the assistant is on standby. English.
WAKE_MODEL="sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
EMBED_URL="https://huggingface.co/nomic-ai/nomic-embed-text-v1.5-GGUF/resolve/main/nomic-embed-text-v1.5.Q8_0.gguf"
EMBED_FILE="nomic-embed-text-v1.5.Q8_0.gguf"
APP_VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$REPO/pyproject.toml" | head -1)"

say() { printf '\n==> %s\n' "$*"; }
fetch() { # url file
  if [ ! -s "$CACHE/$2" ]; then
    echo "downloading $2"
    curl -fL --retry 4 -o "$CACHE/$2.part" "$1" && mv "$CACHE/$2.part" "$CACHE/$2"
  fi
}

mkdir -p "$CACHE" "$OUT"
rm -rf "$STAGE"
mkdir -p "$STAGE"/{app,frontend,node,models,launcher}

# --------------------------------------------------------------------------- #
say "Downloading runtimes and the models (cached in $CACHE)"
fetch "$MODEL_URL" "$MODEL_FILE"
if [ "$FAST_MODEL" = 1 ]; then fetch "$FAST_URL" "$FAST_FILE"; fi
fetch "$EMBED_URL" "$EMBED_FILE"
if [ "$TARGET" = windows ]; then
  fetch "https://www.python.org/ftp/python/$PY_VERSION/python-$PY_VERSION-embed-amd64.zip" "python-$PY_VERSION-embed-amd64.zip"
  fetch "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-win-x64.zip" "node-v$NODE_VERSION-win-x64.zip"
else
  fetch "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.xz" "node-v$NODE_VERSION-linux-x64.tar.xz"
fi

# --------------------------------------------------------------------------- #
say "Python runtime and backend dependencies"
REQ_IN="$STAGE/requirements.in"
sed -n '/^dependencies = \[/,/^\]/p' "$REPO/pyproject.toml" | grep -oE '"[^"]+"' | tr -d '"' > "$REQ_IN"
printf 'pgserver==0.1.4\npystray>=0.19\ndiskcache>=5.6\n' >> "$REQ_IN"
# Live: offline speech in the backend (sherpa-onnx 2 dropped the phonemizer
# the Piper voices need; sentencepiece spells the wake phrase for its model),
# and the companion that controls the computer.
printf 'sherpa-onnx>=1.12,<2\nsentencepiece>=0.2\n' >> "$REQ_IN"
grep -v '^#' "$REPO/desktop/companion/requirements.txt" >> "$REQ_IN"

if [ "$TARGET" = windows ]; then
  PLATFORM=x86_64-pc-windows-msvc
  mkdir -p "$STAGE/python"
  unzip -q "$CACHE/python-$PY_VERSION-embed-amd64.zip" -d "$STAGE/python"
  # The ._pth file is the embeddable Python's sys.path (PYTHONPATH is ignored).
  printf 'python312.zip\n.\nLib\\site-packages\n..\\app\n..\\companion\nimport site\n' > "$STAGE/python/python312._pth"
  SITE="$STAGE/python/Lib/site-packages"
else
  PLATFORM=x86_64-manylinux_2_28
  uv python install "$PY_VERSION" >/dev/null
  PYDIR="$(dirname "$(dirname "$(uv python find "$PY_VERSION")")")"
  cp -a "$PYDIR" "$STAGE/python"
  SITE="$STAGE/python/lib/python3.12/site-packages"
fi
mkdir -p "$SITE"
uv pip compile "$REQ_IN" --python-platform "$PLATFORM" --python-version 3.12 -q -o "$OUT/requirements-$TARGET.txt"
uv pip install --target "$SITE" --python-platform "$PLATFORM" --python-version 3.12 -q -r "$OUT/requirements-$TARGET.txt"
find "$SITE" -name '__pycache__' -type d -prune -exec rm -rf {} +

if [ "$TARGET" = windows ]; then
  # Windows paths are limited to 260 characters, and the install folder takes ~60.
  # Pure-Python packages with very long file names go into a zip on sys.path
  # (paths inside a zip don't count). Bytecode is compiled here, so imports stay fast.
  PY312="$(uv python find 3.12)"
  LONG_PKGS="$(cd "$SITE" && find . -type f | awk 'length($0) > 150' | cut -d/ -f2 | sort -u)"
  for pkg in $LONG_PKGS; do
    if find "$SITE/$pkg" -iname '*.pyd' -o -iname '*.dll' | grep -q .; then
      echo "ERROR: $pkg has long paths and binary modules; it can't be zipped" >&2; exit 1
    fi
    echo "zipping $pkg (long file names)"
    "$PY312" -m compileall -q -b -j 0 "$SITE/$pkg" >/dev/null
    ( cd "$SITE" && "$PY312" -c "import sys,zipfile,os; z=zipfile.ZipFile(os.path.join('..','..','$pkg.zip'),'w',zipfile.ZIP_DEFLATED); [z.write(os.path.join(r,f)) for r,_,fs in os.walk('$pkg') for f in fs]; z.close()" )
    rm -rf "${SITE:?}/$pkg"
    printf '%s.zip\n' "$pkg" >> "$STAGE/python/python312._pth"
  done
  # 'import site' must stay the last line of the ._pth file.
  grep -v '^import site$' "$STAGE/python/python312._pth" > "$STAGE/python/_pth" && echo 'import site' >> "$STAGE/python/_pth"
  mv "$STAGE/python/_pth" "$STAGE/python/python312._pth"
fi
rm -f "$REQ_IN"

# --------------------------------------------------------------------------- #
say "Backend source"
( cd "$REPO" && git ls-files -z src upgrade_mcp alembic alembic.ini scripts pyproject.toml \
  | xargs -0 -I{} cp --parents {} "$STAGE/app/" )

# --------------------------------------------------------------------------- #
say "Frontend (Next.js standalone build)"
( cd "$REPO/frontend" && [ -d node_modules ] || npm ci )
( cd "$REPO/frontend" && NEXT_DESKTOP_BUILD=1 NEXT_TELEMETRY_DISABLED=1 npm run build )
cp -a "$REPO/frontend/.next/standalone/." "$STAGE/frontend/"
mkdir -p "$STAGE/frontend/.next"
cp -a "$REPO/frontend/.next/static" "$STAGE/frontend/.next/static"
cp -a "$REPO/frontend/public" "$STAGE/frontend/public"
rm -f "$STAGE/frontend/public/Upgrade.mp4"          # README video, not used by the app
rm -rf "$STAGE/frontend/node_modules/next/node_modules/@img"  # sharp is unused (images.unoptimized)

# --------------------------------------------------------------------------- #
say "Node.js runtime"
if [ "$TARGET" = windows ]; then
  unzip -q -j "$CACHE/node-v$NODE_VERSION-win-x64.zip" "node-v$NODE_VERSION-win-x64/node.exe" -d "$STAGE/node"
else
  mkdir -p "$STAGE/node/bin"
  tar -xJf "$CACHE/node-v$NODE_VERSION-linux-x64.tar.xz" -C "$STAGE/node/bin" --strip-components=2 "node-v$NODE_VERSION-linux-x64/bin/node"
fi

if [ "$TARGET" = windows ]; then
  # Visual C++ runtime, app-local: pymupdf, onnxruntime, spaCy and numba need
  # msvcp140*.dll, which not every PC has installed. Python
  # looks for an extension module's DLLs next to python.exe.
  if [ ! -s "$CACHE/$MSVC_WHEEL" ]; then
    fetch "$(curl -fs "https://pypi.org/pypi/msvc-runtime/$MSVC_VERSION/json" \
      | python3 -c 'import json,sys; print(next(u["url"] for u in json.load(sys.stdin)["urls"] if u["filename"].endswith("cp312-cp312-win_amd64.whl")))')" "$MSVC_WHEEL"
  fi
  rm -rf "$OUT/msvc" && mkdir -p "$OUT/msvc"
  unzip -q -j "$CACHE/$MSVC_WHEEL" "msvc_runtime-$MSVC_VERSION.data/data/Scripts/*.dll" -d "$OUT/msvc"
  cp --update=none "$OUT"/msvc/*.dll "$STAGE/python/"
  rm -rf "$OUT/msvc"
fi

# --------------------------------------------------------------------------- #
BUNDLED="$MODEL_NAME, $EMBED_NAME"; if [ "$FAST_MODEL" = 1 ]; then BUNDLED="$MODEL_NAME, $FAST_NAME, $EMBED_NAME"; fi
say "Local AI: llama.cpp and the bundled models ($BUNDLED)"
# The backend runs the models itself (src/llms/local_engine.py); no Ollama.
LLAMA_PKG="$CACHE/llama_cpp-$TARGET"
if [ ! -d "$LLAMA_PKG/llama_cpp/lib" ]; then
  WORK="$CACHE/llama-cpp-build" "$REPO/desktop/build/build_llama_cpp.sh" "$TARGET" "$LLAMA_PKG"
fi
rm -rf "${SITE:?}/llama_cpp"
cp -a "$LLAMA_PKG/llama_cpp" "$SITE/"
cp "$CACHE/$MODEL_FILE" "$CACHE/$EMBED_FILE" "$STAGE/models/"
FAST_ENTRY=""
if [ "$FAST_MODEL" = 1 ]; then
  cp "$CACHE/$FAST_FILE" "$STAGE/models/"
  FAST_ENTRY=$(cat <<JSON
  "$FAST_NAME": {"file": "$FAST_FILE", "label": "Qwen3 0.6B (local, fastest)",
                 "n_ctx": 4096, "kv_cache": "q8_0", "preload": true,
                 "template_kwargs": {"enable_thinking": false}},
JSON
)
fi
# Keys are documented in src/llms/local_engine.py. Qwen3 answers without its
# "thinking" step (much faster) and keeps its large context cache at 8 bits.
cat > "$STAGE/models/models.json" <<JSON
{
  "$MODEL_NAME": {"file": "$MODEL_FILE", "label": "Qwen2.5 1.5B (local)",
                   "n_ctx": 8192, "preload": true},
$FAST_ENTRY
  "$EMBED_NAME": {"file": "$EMBED_FILE", "embedding": true}
}
JSON

# --------------------------------------------------------------------------- #
say "Live: offline speech (Whisper $WHISPER_SIZE, the voices, the wake word)"
# Read by src/services/live/speech.py from models/speech/<folder>.
SPEECH="$STAGE/models/speech"
UNPACK="$CACHE/speech-unpacked"
fetch "$SHERPA_MODELS/asr-models/sherpa-onnx-whisper-$WHISPER_SIZE.tar.bz2" "sherpa-onnx-whisper-$WHISPER_SIZE.tar.bz2"
fetch "$SHERPA_MODELS/kws-models/$WAKE_MODEL.tar.bz2" "$WAKE_MODEL.tar.bz2"
fetch "$SHERPA_MODELS/asr-models/silero_vad.onnx" "silero_vad.onnx"
rm -rf "$SPEECH" "$UNPACK"
mkdir -p "$SPEECH/whisper-$WHISPER_SIZE" "$SPEECH/wake-en" "$SPEECH/vad" "$UNPACK"
tar -xjf "$CACHE/sherpa-onnx-whisper-$WHISPER_SIZE.tar.bz2" -C "$UNPACK"
W="$UNPACK/sherpa-onnx-whisper-$WHISPER_SIZE"
cp "$W/$WHISPER_SIZE-encoder.int8.onnx" "$W/$WHISPER_SIZE-decoder.int8.onnx" "$W/$WHISPER_SIZE-tokens.txt" "$SPEECH/whisper-$WHISPER_SIZE/"
tar -xjf "$CACHE/$WAKE_MODEL.tar.bz2" -C "$UNPACK"
K="$UNPACK/$WAKE_MODEL"
cp "$K"/encoder-*.int8.onnx "$K"/decoder-*.int8.onnx "$K"/joiner-*.int8.onnx "$K/tokens.txt" "$K/bpe.model" "$SPEECH/wake-en/"
cp "$CACHE/silero_vad.onnx" "$SPEECH/vad/"
DEFAULT_VOICE=true
for entry in $VOICES; do
  IFS='|' read -r v_id v_archive v_name v_accent v_gender v_speed <<< "$entry"
  fetch "$SHERPA_MODELS/tts-models/$v_archive.tar.bz2" "$v_archive.tar.bz2"
  tar -xjf "$CACHE/$v_archive.tar.bz2" -C "$UNPACK"
  V="$UNPACK/$v_archive"
  mkdir -p "$SPEECH/voice-$v_id"
  cp "$V"/*.onnx "$V/tokens.txt" "$SPEECH/voice-$v_id/"
  if [ -f "$V/MODEL_CARD" ]; then cp "$V/MODEL_CARD" "$SPEECH/voice-$v_id/"; fi
  # One copy of the pronunciation data serves every voice.
  if [ ! -d "$SPEECH/espeak-ng-data" ]; then cp -a "$V/espeak-ng-data" "$SPEECH/"; fi
  printf '{"id": "%s", "name": "%s", "accent": "%s", "gender": "%s", "speed": %s, "default": %s}\n' \
    "$v_id" "$v_name" "$v_accent" "$v_gender" "$v_speed" "$DEFAULT_VOICE" > "$SPEECH/voice-$v_id/voice.json"
  DEFAULT_VOICE=false
done
rm -rf "$UNPACK"

# --------------------------------------------------------------------------- #
say "Live: the companion that sees and controls the computer"
mkdir -p "$STAGE/companion"
cp -a "$REPO/desktop/companion/upgrade_companion" "$REPO/desktop/companion/NOTICE" "$STAGE/companion/"
find "$STAGE/companion" -name '__pycache__' -type d -prune -exec rm -rf {} +
if [ "$TARGET" = windows ] && [ "${NATIVE_COMPANION:-auto}" != 0 ]; then
  # desktop/native: the same job as one small program. The launcher starts it
  # when it is there and the Python one above otherwise.
  if command -v cargo >/dev/null; then
    ( cd "$REPO/desktop/native" && cargo build --release --locked --target x86_64-pc-windows-gnu )
    cp "$REPO/desktop/native/target/x86_64-pc-windows-gnu/release/upgrade.exe" "$STAGE/companion/"
  elif [ "${NATIVE_COMPANION:-auto}" = 1 ]; then
    echo "ERROR: NATIVE_COMPANION=1 but cargo is not installed" >&2; exit 1
  else
    echo "cargo is not installed: the package gets the Python companion only"
  fi
fi

# --------------------------------------------------------------------------- #
say "WhatsApp gateway (links an account by QR code)"
# Found by src/services/deployment/whatsapp_bridge.py beside app/, run with node/.
# Its packages are plain JavaScript and WebAssembly, the same on every system.
mkdir -p "$STAGE/whatsapp-bridge"
cp "$REPO/whatsapp-bridge/bridge.mjs" "$REPO/whatsapp-bridge/package.json" "$REPO/whatsapp-bridge/package-lock.json" \
   "$REPO/whatsapp-bridge/README.md" "$STAGE/whatsapp-bridge/"
( cd "$STAGE/whatsapp-bridge" && npm ci --omit=dev --ignore-scripts --no-audit --no-fund --loglevel=error )

# --------------------------------------------------------------------------- #
say "Launcher"
cp "$REPO/desktop/launcher/upgrade_desktop.py" "$STAGE/launcher/"
cp "$REPO/desktop/assets/upgrade.png" "$REPO/desktop/assets/upgrade.ico" "$STAGE/launcher/"
cp "$REPO/LICENSE" "$STAGE/LICENSE.txt"
if [ "$TARGET" = linux ]; then
  cat > "$STAGE/upgrade" <<'EOF'
#!/bin/sh
here="$(cd "$(dirname "$0")" && pwd)"
exec "$here/python/bin/python3" "$here/launcher/upgrade_desktop.py" "$@"
EOF
  chmod +x "$STAGE/upgrade"
  say "Done: $STAGE  (run $STAGE/upgrade)"
  exit 0
fi

# --------------------------------------------------------------------------- #
if [ -n "${STAGE_ONLY:-}" ]; then say "Done (STAGE_ONLY): $STAGE"; exit 0; fi

say "Checking Windows DLL dependencies"
python3 -c "import pefile" 2>/dev/null || python3 -m pip install -q pefile
python3 "$REPO/desktop/build/check_windows_dlls.py" "$STAGE"

say "Windows installer"
makensis -V2 -DVERSION="$APP_VERSION" -DSTAGE="$STAGE" -DOUTFILE="$OUT/Upgrade-Setup-$APP_VERSION.exe" \
  "$REPO/desktop/build/installer.nsi"
say "Done: $OUT/Upgrade-Setup-$APP_VERSION.exe"
ls -lh "$OUT/Upgrade-Setup-$APP_VERSION.exe"
