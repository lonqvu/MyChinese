#!/usr/bin/env bash
# Cài đặt trên Linux / WSL2 (NVIDIA GPU).  Chạy:  bash setup_linux.sh
# Tuỳ chọn:  CUDA=cu126 bash setup_linux.sh      NO_SEEDVC=1 bash setup_linux.sh
set -euo pipefail
cd "$(dirname "$0")"
CUDA="${CUDA:-cu128}"
C="$(pwd)/cache"; mkdir -p "$C"
export UV_CACHE_DIR="$C/uv" UV_PYTHON_INSTALL_DIR="$C/python" HF_HOME="$C/huggingface" \
       MODELSCOPE_CACHE="$C/modelscope" TORCH_HOME="$C/torch" XDG_CACHE_HOME="$C/misc" PIP_CACHE_DIR="$C/pip" UV_PYTHON_PREFERENCE=only-managed

need() { command -v "$1" >/dev/null 2>&1 || { echo "THIẾU: $1 -> $2"; exit 1; }; }
need python3 "sudo apt install python3 python3-venv"
need ffmpeg  "sudo apt install ffmpeg"
need git     "sudo apt install git"
need nvidia-smi "Cài driver NVIDIA (WSL2: cài driver trên Windows là đủ)"

echo -e "\n[1/4] Tạo môi trường .venv"
[ -d .venv ] || python3 -m venv .venv
PY=.venv/bin/python
$PY -m pip install -U pip wheel

echo -e "\n[2/4] Cài PyTorch bản GPU ($CUDA)"
$PY -m pip install torch torchaudio --index-url "https://download.pytorch.org/whl/$CUDA"

echo -e "\n[3/4] Cài thư viện"
$PY -m pip install -r requirements.txt

if [ "${NO_SEEDVC:-0}" != "1" ]; then
  echo -e "\n[4/4] Cài Seed-VC (môi trường riêng vì nó cần torch 2.4.0)"
  [ -d seed-vc ] || git clone --depth 1 https://github.com/Plachtaa/seed-vc
  [ -d seed-vc/.venv ] || python3 -m venv seed-vc/.venv
  SPY=seed-vc/.venv/bin/python
  $SPY -m pip install -U pip wheel
  $SPY -m pip install torch==2.4.0 torchvision==0.19.0 torchaudio==2.4.0 --index-url https://download.pytorch.org/whl/cu121
  grep -viE '^\s*(torch|torchvision|torchaudio)\b' seed-vc/requirements.txt > seed-vc/requirements.nontorch.txt
  $SPY -m pip install -r seed-vc/requirements.nontorch.txt
else
  echo -e "\n[4/4] Bỏ qua Seed-VC"
fi

[ -f .env ] || { cp .env.example .env; echo -e "\nĐã tạo .env — mở ra điền API key."; }
echo -e "\nKiểm tra môi trường:"
$PY check_env.py
echo -e "\nTải sẵn model:  .venv/bin/python download_models.py"
echo "Chạy:  ./run.sh video.mp4 --out jobs/job1 --burn-subs"
