#!/usr/bin/env bash
# Build the llama_cpp Python package (llama-cpp-python bindings + llama.cpp
# libraries) that runs the desktop app's bundled models inside the backend.
#
#   desktop/build/build_llama_cpp.sh windows|linux <output dir>
#
# Writes <output dir>/llama_cpp, ready to copy into site-packages. llama.cpp is
# built with every x86-64 CPU variant as a separate backend library; the best one
# for the user's CPU is picked at run time (src/llms/local_engine.py loads them).
# The Windows build is cross-compiled with MinGW-w64 (posix threads), with the
# GCC runtime linked in statically, so it needs only DLLs that ship with Windows.
#
# Needs: git, cmake, ninja, a C/C++ compiler and, for windows, g++-mingw-w64-x86-64-posix.
set -euo pipefail

TARGET="$1"
DEST="$2"
LLAMA_CPP_PYTHON_REPO="https://github.com/abetlen/llama-cpp-python"
LLAMA_CPP_PYTHON_COMMIT="c4efd1b38fdf97a6c6c132ae5fa8c80f6bfbd400"  # 0.3.38
WORK="${WORK:-$(dirname "$DEST")/llama-cpp-build}"

mkdir -p "$WORK"
SRC="$WORK/llama-cpp-python"
if [ ! -d "$SRC/.git" ]; then
  git clone -q --filter=blob:none "$LLAMA_CPP_PYTHON_REPO" "$SRC"
fi
git -C "$SRC" checkout -q "$LLAMA_CPP_PYTHON_COMMIT"
git -C "$SRC" submodule update -q --init --depth 1 vendor/llama.cpp

COMMON=(
  -G Ninja -DCMAKE_BUILD_TYPE=Release -DBUILD_SHARED_LIBS=ON
  -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_TOOLS=OFF
  -DLLAMA_BUILD_SERVER=OFF -DLLAMA_BUILD_COMMON=OFF -DLLAMA_CURL=OFF -DLLAMA_OPENSSL=OFF
  -DGGML_NATIVE=OFF -DGGML_BACKEND_DL=ON -DGGML_CPU_ALL_VARIANTS=ON -DGGML_OPENMP=OFF
)
BUILD="$WORK/build-$TARGET"
if [ "$TARGET" = windows ]; then
  # Older MinGW-w64 headers lack THREAD_POWER_THROTTLING_STATE (Windows 10 SDK has it).
  cat > "$WORK/mingw_compat.h" <<'EOF'
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#ifndef THREAD_POWER_THROTTLING_CURRENT_VERSION
typedef struct _THREAD_POWER_THROTTLING_STATE { ULONG Version; ULONG ControlMask; ULONG StateMask; } THREAD_POWER_THROTTLING_STATE;
#define THREAD_POWER_THROTTLING_CURRENT_VERSION 1
#define THREAD_POWER_THROTTLING_EXECUTION_SPEED 0x1
#endif
#endif
EOF
  cmake -S "$SRC/vendor/llama.cpp" -B "$BUILD" "${COMMON[@]}" \
    -DCMAKE_SYSTEM_NAME=Windows -DCMAKE_SYSTEM_PROCESSOR=x86_64 \
    -DCMAKE_C_COMPILER=x86_64-w64-mingw32-gcc-posix -DCMAKE_CXX_COMPILER=x86_64-w64-mingw32-g++-posix \
    -DCMAKE_RC_COMPILER=x86_64-w64-mingw32-windres \
    -DCMAKE_C_FLAGS="-include $WORK/mingw_compat.h" \
    -DCMAKE_SHARED_LINKER_FLAGS="-static -Wl,--exclude-libs,ALL" \
    -DCMAKE_MODULE_LINKER_FLAGS="-static -Wl,--exclude-libs,ALL" >/dev/null
else
  cmake -S "$SRC/vendor/llama.cpp" -B "$BUILD" "${COMMON[@]}" -DCMAKE_INSTALL_RPATH='$ORIGIN' \
    -DCMAKE_BUILD_WITH_INSTALL_RPATH=ON >/dev/null
fi
cmake --build "$BUILD" --target llama ggml -j"$(nproc)" >/dev/null
# The CPU backends are separate targets (ggml-cpu-<variant>).
cmake --build "$BUILD" -j"$(nproc)" -- -k 0 >/dev/null 2>&1 || true

rm -rf "$DEST/llama_cpp"
mkdir -p "$DEST"
cp -r "$SRC/llama_cpp" "$DEST/"
rm -rf "$DEST/llama_cpp/server" "$DEST/llama_cpp/__pycache__"
mkdir -p "$DEST/llama_cpp/lib"
if [ "$TARGET" = windows ]; then
  cp "$BUILD"/bin/*.dll "$DEST/llama_cpp/lib/"
else
  cp -P "$BUILD"/bin/*.so* "$DEST/llama_cpp/lib/"
fi
cp "$SRC/LICENSE.md" "$DEST/llama_cpp/LICENSE.md"
cp "$SRC/vendor/llama.cpp/LICENSE" "$DEST/llama_cpp/lib/LICENSE-llama.cpp.txt"

n=$(ls "$DEST/llama_cpp/lib" | grep -c 'ggml-cpu-' || true)
[ "$n" -ge 2 ] || { echo "ERROR: no llama.cpp CPU backends were built" >&2; exit 1; }
echo "llama_cpp for $TARGET: $(ls "$DEST/llama_cpp/lib" | wc -l) libraries ($n CPU variants)"
