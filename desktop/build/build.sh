#!/usr/bin/env bash
# Build the Upgrade desktop app (no Docker needed on the user's computer).
#
#   desktop/build/build.sh windows   -> dist/Upgrade-Setup-<version>.exe  (built on Linux)
#   desktop/build/build.sh linux     -> dist/upgrade-linux/                (same layout, for testing)
#   STAGE_ONLY=1 desktop/build/build.sh windows   -> only dist/upgrade-windows/, no installer
#
# Requirements on the build machine (Linux): uv, npm, curl, unzip, zstd, and
# for the Windows installer nsis (makensis). Run from anywhere inside the repo.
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
OLLAMA_VERSION="${OLLAMA_VERSION:-v0.40.21}"
MSVC_VERSION="14.51.36231"
MSVC_WHEEL="msvc_runtime-$MSVC_VERSION-cp312-cp312-win_amd64.whl"
MODEL_NAME="qwen2.5:1.5b"
MODEL_URL="https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"
MODEL_FILE="qwen2.5-1.5b-instruct-q4_k_m.gguf"
# Embedding model for the Knowledge Base (768 dims, zero-padded to 1536 by the backend).
EMBED_NAME="nomic-embed-text"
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
mkdir -p "$STAGE"/{app,frontend,node,ollama,models,launcher}

# --------------------------------------------------------------------------- #
say "Downloading runtimes and the model (cached in $CACHE)"
fetch "$MODEL_URL" "$MODEL_FILE"
fetch "$EMBED_URL" "$EMBED_FILE"
fetch "https://github.com/ollama/ollama/releases/download/$OLLAMA_VERSION/ollama-linux-amd64.tar.zst" "ollama-linux-amd64-$OLLAMA_VERSION.tar.zst"
if [ "$TARGET" = windows ]; then
  fetch "https://github.com/ollama/ollama/releases/download/$OLLAMA_VERSION/ollama-windows-amd64.zip" "ollama-windows-amd64-$OLLAMA_VERSION.zip"
  fetch "https://www.python.org/ftp/python/$PY_VERSION/python-$PY_VERSION-embed-amd64.zip" "python-$PY_VERSION-embed-amd64.zip"
  fetch "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-win-x64.zip" "node-v$NODE_VERSION-win-x64.zip"
else
  fetch "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.xz" "node-v$NODE_VERSION-linux-x64.tar.xz"
fi

# Linux Ollama is always needed: it builds the model store at build time.
BUILD_OLLAMA="$CACHE/ollama-linux-$OLLAMA_VERSION"
if [ ! -x "$BUILD_OLLAMA/bin/ollama" ]; then
  mkdir -p "$BUILD_OLLAMA"
  tar --zstd -xf "$CACHE/ollama-linux-amd64-$OLLAMA_VERSION.tar.zst" -C "$BUILD_OLLAMA" \
    --exclude='*cuda*' --exclude='*rocm*' --exclude='*mlx*'
fi

# --------------------------------------------------------------------------- #
say "Python runtime and backend dependencies"
REQ_IN="$STAGE/requirements.in"
sed -n '/^dependencies = \[/,/^\]/p' "$REPO/pyproject.toml" | grep -oE '"[^"]+"' | tr -d '"' > "$REQ_IN"
printf 'pgserver==0.1.4\npystray>=0.19\n' >> "$REQ_IN"

if [ "$TARGET" = windows ]; then
  PLATFORM=x86_64-pc-windows-msvc
  mkdir -p "$STAGE/python"
  unzip -q "$CACHE/python-$PY_VERSION-embed-amd64.zip" -d "$STAGE/python"
  # The ._pth file is the embeddable Python's sys.path (PYTHONPATH is ignored).
  printf 'python312.zip\n.\nLib\\site-packages\n..\\app\nimport site\n' > "$STAGE/python/python312._pth"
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
say "Node.js and Ollama runtimes"
if [ "$TARGET" = windows ]; then
  unzip -q -j "$CACHE/node-v$NODE_VERSION-win-x64.zip" "node-v$NODE_VERSION-win-x64/node.exe" -d "$STAGE/node"
  # CPU and Vulkan only: the NVIDIA CUDA libraries add ~2 GB.
  unzip -q "$CACHE/ollama-windows-amd64-$OLLAMA_VERSION.zip" -d "$STAGE/ollama" -x 'lib/ollama/cuda_*' 'lib/ollama/rocm*'
else
  mkdir -p "$STAGE/node/bin"
  tar -xJf "$CACHE/node-v$NODE_VERSION-linux-x64.tar.xz" -C "$STAGE/node/bin" --strip-components=2 "node-v$NODE_VERSION-linux-x64/bin/node"
  cp -a "$BUILD_OLLAMA/." "$STAGE/ollama/"
fi

if [ "$TARGET" = windows ]; then
  # Visual C++ runtime, app-local: pymupdf, onnxruntime, spaCy, numba and Ollama's
  # Vulkan backend need msvcp140*.dll, which not every PC has installed. Python
  # looks for an extension module's DLLs next to python.exe.
  if [ ! -s "$CACHE/$MSVC_WHEEL" ]; then
    fetch "$(curl -fs "https://pypi.org/pypi/msvc-runtime/$MSVC_VERSION/json" \
      | python3 -c 'import json,sys; print(next(u["url"] for u in json.load(sys.stdin)["urls"] if u["filename"].endswith("cp312-cp312-win_amd64.whl")))')" "$MSVC_WHEEL"
  fi
  rm -rf "$OUT/msvc" && mkdir -p "$OUT/msvc"
  unzip -q -j "$CACHE/$MSVC_WHEEL" "msvc_runtime-$MSVC_VERSION.data/data/Scripts/*.dll" -d "$OUT/msvc"
  cp --update=none "$OUT"/msvc/*.dll "$STAGE/python/"
  cp --update=none "$OUT"/msvc/msvcp140*.dll "$OUT"/msvc/vcruntime140*.dll "$OUT"/msvc/concrt140.dll "$STAGE/ollama/lib/ollama/vulkan/"
  rm -rf "$OUT/msvc"
fi

# --------------------------------------------------------------------------- #
say "Bundled models ($MODEL_NAME, $EMBED_NAME)"
PORT=11499
OLLAMA_MODELS="$STAGE/models" OLLAMA_HOST="127.0.0.1:$PORT" "$BUILD_OLLAMA/bin/ollama" serve >"$OUT/ollama-build.log" 2>&1 &
OPID=$!
trap 'kill $OPID 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do curl -sf "127.0.0.1:$PORT/api/version" >/dev/null && break; sleep 1; done
printf 'FROM %s\n' "$CACHE/$MODEL_FILE" > "$OUT/Modelfile"
OLLAMA_HOST="127.0.0.1:$PORT" "$BUILD_OLLAMA/bin/ollama" create "$MODEL_NAME" -f "$OUT/Modelfile" >/dev/null
printf 'FROM %s\n' "$CACHE/$EMBED_FILE" > "$OUT/Modelfile"
OLLAMA_HOST="127.0.0.1:$PORT" "$BUILD_OLLAMA/bin/ollama" create "$EMBED_NAME" -f "$OUT/Modelfile" >/dev/null
kill $OPID; wait $OPID 2>/dev/null || true
trap - EXIT
rm -f "$OUT/Modelfile"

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
