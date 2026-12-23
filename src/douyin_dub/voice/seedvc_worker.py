"""Tiến trình Seed-VC thường trực: nạp model 1 lần, nhận nhiều yêu cầu đổi giọng qua stdin.

Chạy bằng Python của venv Seed-VC, cwd = thư mục seed-vc:
    seed-vc/.venv/Scripts/python.exe <app>/src/douyin_dub/voice/seedvc_worker.py
Mỗi dòng stdin là 1 JSON: {"source": ..., "target": ..., "output": <thư mục>, "steps": 30}
Trả về 1 dòng "@@DONE {json}" (hoặc "@@ERR ...") sau mỗi yêu cầu. Dòng khác là log của Seed-VC.

Không sửa code Seed-VC: chỉ bọc kết quả load_models() để
  - model nạp 1 lần cho mọi câu;
  - phần phân tích GIỌNG MẪU (whisper, cao độ RMVPE, dấu giọng CAMPPlus) — giống hệt nhau ở mọi câu cùng
    người nói — tính 1 lần rồi dùng lại. Câu nguồn mỗi lần mỗi khác nên vẫn tính bình thường.
"""
import hashlib
import json
import os
from collections import OrderedDict
import sys
import traceback
from argparse import Namespace

sys.path.insert(0, os.getcwd())
import inference  # noqa: E402  (inference.py của Seed-VC)

_orig_load = inference.load_models
_cache = {}
STATS = {"hit": 0, "miss": 0}


def _key(x) -> str:
    """Vân tay nội dung 1 tensor / mảng numpy (đủ nhanh: giọng mẫu ≤25s âm thanh)."""
    t = x.detach().float().cpu().numpy() if hasattr(x, "detach") else x
    return f"{getattr(t, 'shape', '')}:{hashlib.blake2b(t.tobytes(), digest_size=16).hexdigest()}"


def _memo(fn, size=16):
    """Nhớ kết quả theo nội dung đầu vào (inference.main chỉ đọc kết quả, không sửa tại chỗ).
    Chỉ GIỮ kết quả của đầu vào gặp từ lần thứ 2 trở đi (= giọng mẫu) → câu nguồn, mỗi câu 1 lần,
    không chiếm VRAM."""
    store, seen = OrderedDict(), OrderedDict()

    def wrapped(x, *a, **kw):
        k = (_key(x), a, tuple(sorted(kw.items())))
        if k in store:
            store.move_to_end(k)
            STATS["hit"] += 1
            return store[k]
        STATS["miss"] += 1
        r = fn(x, *a, **kw)
        if k in seen:
            store[k] = r
            if len(store) > size:
                store.popitem(last=False)
        else:
            seen[k] = True
            if len(seen) > 512:
                seen.popitem(last=False)
        return r
    return wrapped


class _MemoModule:
    """Bọc model torch (CAMPPlus) — gọi như hàm, các thuộc tính khác chuyển thẳng cho model gốc."""

    def __init__(self, m):
        self._m, self._call = m, _memo(m)

    def __call__(self, x, *a, **kw):
        return self._call(x, *a, **kw)

    def __getattr__(self, name):
        return getattr(self._m, name)


_FORCE_FP32 = {"on": False}


def _patch_whisper():
    """inference.py luôn nạp Whisper ở float16 (bất kể --fp16) → trên GTX 16xx ra NaN. Khi tắt fp16, ép float32."""
    try:
        import torch
        import transformers
    except ImportError:
        return
    orig = transformers.WhisperModel.from_pretrained.__func__

    def from_pretrained(cls, *a, **kw):
        if _FORCE_FP32["on"]:
            kw["torch_dtype"] = torch.float32
        return orig(cls, *a, **kw)
    transformers.WhisperModel.from_pretrained = classmethod(from_pretrained)


_patch_whisper()


def _cached_load(args):
    key = (bool(args.f0_condition), args.checkpoint, args.config, bool(args.fp16))
    if key not in _cache:
        if _cache:                                     # đổi fp16 ↔ fp32: bỏ bộ model cũ, GPU 6GB không chứa nổi 2 bộ
            _cache.clear()
            try:
                import gc
                import torch
                gc.collect()
                torch.cuda.empty_cache()
            except Exception:  # noqa: BLE001
                pass
        _FORCE_FP32["on"] = not args.fp16
        model, semantic_fn, f0_fn, vocoder_fn, campplus, mel_fn, mel_args = _orig_load(args)
        _cache[key] = (model, _memo(semantic_fn), _memo(f0_fn) if f0_fn else f0_fn,
                       vocoder_fn, _MemoModule(campplus), mel_fn, mel_args)
    inference.fp16 = args.fp16
    return _cache[key]


inference.load_models = _cached_load


def run(req: dict):
    before = set(os.listdir(req["output"])) if os.path.isdir(req["output"]) else set()
    args = Namespace(source=req["source"], target=req["target"], output=req["output"],
                     diffusion_steps=int(req.get("steps", 30)), length_adjust=1.0, inference_cfg_rate=0.7,
                     f0_condition=True, auto_f0_adjust=True, semi_tone_shift=0,
                     checkpoint=None, config=None, fp16=bool(req.get("fp16", True)))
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
        print("@@DONE " + json.dumps({"wav": out, "cache": STATS}), flush=True)
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        print("@@ERR " + f"{type(e).__name__}: {e}".replace("\n", " "), flush=True)
