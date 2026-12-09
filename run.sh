#!/usr/bin/env bash
# Ví dụ:  ./run.sh video.mp4 --out jobs/job1 --burn-subs --tts vc
DIR="$(cd "$(dirname "$0")" && pwd)"
exec "$DIR/.venv/bin/python" "$DIR/douyin_dub.py" "$@"
