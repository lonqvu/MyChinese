#!/usr/bin/env bash
# Douyin Dub cho Linux / WSL2 — file duy nhất cần chạy:  bash douyin.sh   (hiện menu)
# Chạy thẳng:  bash douyin.sh start | install | seedvc | check | clean | dub video.mp4 --burn-subs
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
export UV_CACHE_DIR="$ROOT/cache/uv" UV_PYTHON_INSTALL_DIR="$ROOT/cache/python" \
       UV_PYTHON_PREFERENCE=only-managed UV_LINK_MODE=hardlink PYTHONIOENCODING=utf-8 \
       UV_PYTHON_INSTALL_BIN=0 UV_PYTHON_BIN_DIR="$ROOT/cache/python/bin" UV_TOOL_DIR="$ROOT/cache/uv-tools" \
       UV_TOOL_BIN_DIR="$ROOT/cache/uv-tools/bin" UV_NO_CONFIG=1 PYTHONNOUSERSITE=1 \
       TMPDIR="$ROOT/cache/tmp"
unset PYTHONHOME PYTHONPATH VIRTUAL_ENV
mkdir -p "$ROOT/cache/tmp"

UV="$(ls "$ROOT"/tools/uv/uv "$ROOT"/tools/uv/bin/uv 2>/dev/null | head -1 || true)"
[ -n "$UV" ] || UV="$(command -v uv || true)"
if [ -z "$UV" ]; then
  echo "Lần đầu: tải uv vào tools/uv ..."
  curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR="$ROOT/tools/uv" UV_NO_MODIFY_PATH=1 sh
  UV="$(ls "$ROOT"/tools/uv/uv "$ROOT"/tools/uv/bin/uv 2>/dev/null | head -1)"
fi
command -v ffmpeg >/dev/null || echo "⚠ Thiếu ffmpeg: sudo apt install ffmpeg"

m() { "$UV" run --no-project --python 3.11 --quiet "$ROOT/setup/manager.py" "$@"; }

if [ $# -gt 0 ]; then
  if [ -f "$1" ]; then m dub "$@"; else m "$@"; fi
  exit $?
fi

while true; do
  cat <<'MENU'
==================================================
                DOUYIN DUB
==================================================
  1. Mở ứng dụng (giao diện web)
  2. Dịch 1 video bằng dòng lệnh
  3. Cài / sửa thư viện
  4. Cài / sửa Seed-VC (giọng giống người gốc)
  5. Bật / tắt VieNeu
  6. Cập nhật yt-dlp
  7. Kiểm tra máy
  8. Tải sẵn model
  9. Dọn dẹp
  0. Thoát
MENU
  read -rp "Chọn [1]: " opt; opt="${opt:-1}"
  case "$opt" in
    1) m start; exit $? ;;
    2) read -rp "File video hoặc link: " src; read -rp "Tuỳ chọn [--burn-subs]: " o; m dub "$src" ${o:---burn-subs} || true ;;
    3) m install || true ;;
    4) m seedvc || true ;;
    5) read -rp "on/off: " v; m vieneu "${v:-on}" || true ;;
    6) m ytdlp || true ;;
    7) m check || true ;;
    8) m models || true ;;
    9) m clean || true ;;
    0) exit 0 ;;
  esac
  read -rp "Enter để quay lại menu..." _
done
