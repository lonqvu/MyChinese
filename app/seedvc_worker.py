"""Tiến trình Seed-VC thường trực: nạp model 1 lần, nhận nhiều yêu cầu đổi giọng qua stdin.

Chạy bằng Python của venv Seed-VC, cwd = thư mục seed-vc:
    seed-vc/.venv/Scripts/python.exe <app>/seedvc_worker.py
Mỗi dòng stdin là 1 JSON: {"source": ..., "target": ..., "output": <thư mục>, "steps": 30}
Trả về 1 dòng "@@DONE {json}" (hoặc "@@ERR ...") sau mỗi yêu cầu. Dòng khác là log của Seed-VC.

Không sửa code Seed-VC: chỉ nhớ kết quả load_models() để inference.main() khỏi nạp lại model mỗi câu.
"""
import json
import os
import sys
import traceback
from argparse import Namespace

sys.path.insert(0, os.getcwd())
import inference  # noqa: E402  (inference.py của Seed-VC)

_orig_load = inference.load_models
_cache = {}


def _cached_load(args):
    key = (bool(args.f0_condition), args.checkpoint, args.config, bool(args.fp16))
    if key not in _cache:
        _cache[key] = _orig_load(args)
    inference.fp16 = args.fp16
    return _cache[key]


inference.load_models = _cached_load


def run(req: dict):
    before = set(os.listdir(req["output"])) if os.path.isdir(req["output"]) else set()
    args = Namespace(source=req["source"], target=req["target"], output=req["output"],
                     diffusion_steps=int(req.get("steps", 30)), length_adjust=1.0, inference_cfg_rate=0.7,
                     f0_condition=True, auto_f0_adjust=True, semi_tone_shift=0,
                     checkpoint=None, config=None, fp16=True)
    inference.main(args)
    new = [f for f in os.listdir(req["output"]) if f.endswith(".wav") and f not in before]
    return os.path.join(req["output"], new[0]) if new else None


print("@@READY", flush=True)
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    try:
        out = run(json.loads(line))
        print("@@DONE " + json.dumps({"wav": out}), flush=True)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        print("@@ERR " + f"{type(e).__name__}: {e}".replace("\n", " "), flush=True)
