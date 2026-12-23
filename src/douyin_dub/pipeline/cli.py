"""Chạy pipeline từ dòng lệnh: đọc tham số, chạy các bước theo thứ tự (bước độc lập chạy song song)."""
import argparse
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from douyin_dub import paths
from douyin_dub.pipeline import config as cfg
from douyin_dub.pipeline.asr import step_asr
from douyin_dub.pipeline.config import DEVICE, SCREEN_VOICES, SUBS_FOLLOW_SCREEN
from douyin_dub.pipeline.ingest import step_ingest
from douyin_dub.pipeline.mix import step_mix
from douyin_dub.pipeline.package import step_package
from douyin_dub.pipeline.prosody import step_prosody
from douyin_dub.pipeline.render import step_render
from douyin_dub.pipeline.screen.detect import step_hardsub
from douyin_dub.pipeline.screen.source import step_screen
from douyin_dub.pipeline.seedvc import seedvc_python
from douyin_dub.pipeline.separate import step_separate
from douyin_dub.pipeline.subtitle import step_subtitle
from douyin_dub.pipeline.sync import step_sync
from douyin_dub.pipeline.terms import step_terms
from douyin_dub.pipeline.translate import fill_restored, step_translate
from douyin_dub.pipeline.tts import step_tts
from douyin_dub.pipeline.util import free_gpu, read_json, reset_progress
from douyin_dub.pipeline.voices import step_voices

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def log_environment(a):
    """Đầu mỗi lần chạy: ghi máy / phiên bản / cấu hình vào nhật ký (không ghi API key) để tra lỗi."""
    import platform
    info = [f"Python {platform.python_version()} · {platform.system()} {platform.release()}", f"Thiết bị: {DEVICE}"]
    try:
        import torch
        info.append(f"torch {torch.__version__}" + (f" · GPU {torch.cuda.get_device_name(0)} "
                    f"{torch.cuda.get_device_properties(0).total_memory / 2**30:.0f}GB" if torch.cuda.is_available() else ""))
    except Exception:  # noqa: BLE001
        info.append("torch: chưa cài")
    try:
        v = subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.split("\n")[0]
        info.append(v.replace("ffmpeg version", "ffmpeg").split(" Copyright")[0])
    except Exception:  # noqa: BLE001
        info.append("ffmpeg: KHÔNG TÌM THẤY")
    info.append(f"Giọng: {cfg.TTS_ENGINE}{' / ' + a.voice if getattr(a, 'voice', None) else ''} · AI chính: {os.getenv('LLM_PROVIDER', 'anthropic')}"
                + (f" · AI phụ: {os.getenv('LLM_LIGHT_PROVIDER')}" if os.getenv("LLM_LIGHT_PROVIDER") else ""))
    info.append(f"Tuỳ chọn: {' '.join(sys.argv[2:])}")
    print("ℹ " + "\nℹ ".join(info), flush=True)


_TL = threading.local()


class _SplitOut:
    """stdout dùng chung: luồng chạy nền ghi vào bộ đệm riêng (in ra lúc tới lượt bước đó), luồng chính in thẳng.
    → nhật ký và thanh % vẫn theo đúng thứ tự từng bước."""

    def __init__(self, real):
        self.real = real

    def write(self, text):
        buf = getattr(_TL, "buf", None)
        if buf is not None:
            buf.append(text)
            return len(text)
        return self.real.write(text)

    def flush(self):
        if getattr(_TL, "buf", None) is None:
            self.real.flush()

    def __getattr__(self, name):
        return getattr(self.real, name)


def parallel_plan(names: list[str]) -> tuple[list[str], dict]:
    """Thứ tự chạy + bước nào chạy nền, bắt đầu sau bước nào (None = ngay từ đầu).
    - hardsub (OCR, CPU) chạy cùng lúc separate + asr (GPU); dời điểm chờ xuống sau asr.
    - terms (gọi Claude qua mạng) chạy cùng lúc prosody + voices (GPU/CPU); chờ trước translate.
      (translate không song song được với prosody: bản dịch dùng nhãn cảm xúc của prosody.)
    - package (AI phụ viết tiêu đề) chạy ngay sau translate, cùng lúc tts → render."""
    order, bg = list(names), {}
    if os.getenv("PARALLEL_STEPS", "1") == "0":
        return order, bg
    if "hardsub" in order and "asr" in order and order.index("hardsub") < order.index("asr"):
        order.remove("hardsub")
        order.insert(order.index("asr") + 1, "hardsub")
        bg["hardsub"] = "ingest" if "ingest" in order else None
    if "terms" in order and "prosody" in order and order.index("prosody") < order.index("terms"):
        order.remove("terms")
        order.insert(order.index("translate") if "translate" in order else len(order), "terms")
        deps = [x for x in ("asr", "hardsub", "screen") if x in order and order.index(x) < order.index("prosody")]
        bg["terms"] = max(deps, key=order.index) if deps else None
    if "package" in order and "translate" in order and order.index("translate") < order.index("package"):
        bg["package"] = "translate"              # tiêu đề/mô tả chỉ cần bản dịch → viết trong lúc lồng tiếng, xuất video
    return order, bg


STEPS = ["ingest", "separate", "hardsub", "asr", "screen", "prosody", "voices", "terms", "translate", "tts", "sync", "subtitle", "mix", "render", "package"]


REBUILD = ["tts", "sync", "subtitle", "mix", "render"]     # chạy lại sau khi sửa tay segments.vi.json


SUBS_SKIP = {"voices", "tts", "sync", "mix"}             # --subs-only: chỉ phụ đề, không lồng tiếng


SCREEN_SKIP = {"separate", "asr", "prosody", "voices"}   # --text-from screen: lời lấy từ chữ, không cần nghe


def main():
    p = argparse.ArgumentParser(description="Video tiếng Trung → thuyết minh tiếng Việt")
    p.add_argument("src", help="file mp4 hoặc URL (Douyin/Bilibili/YouTube…)")
    p.add_argument("--out", default="jobs/job01", help="thư mục job")
    p.add_argument("--glossary", help="file JSON {\"师父\": \"sư phụ\", ...}")
    p.add_argument("--orig-voice-vol", type=float, default=0.12,
                   help="âm lượng giọng gốc (0 = bỏ hẳn, ~0.1-0.15 = kiểu thuyết minh)")
    p.add_argument("--burn-subs", action="store_true", help="in cứng phụ đề Việt vào video")
    p.add_argument("--cookies-from-browser", help="vd: firefox — lấy cookie từ trình duyệt cho yt-dlp")
    p.add_argument("--cookies", help="file cookies.txt (Netscape) hoặc chuỗi cookie — dùng khi tải Douyin")
    p.add_argument("--ai", choices=["chatgpt"], help="dùng ChatGPT/Codex làm AI chính cho lần chạy này; mặc định dùng cấu hình trong Cài đặt")
    p.add_argument("--only", choices=STEPS, help="chỉ chạy 1 bước (để test từng phần)")
    p.add_argument("--steps", help="chạy các bước chỉ định, cách nhau dấu phẩy, vd: tts,sync,render")
    p.add_argument("--until", choices=STEPS, help="chạy từ đầu tới bước này rồi dừng (vd: translate để xem bản dịch trước)")
    p.add_argument("--force", action="store_true", help="chạy lại kể cả khi đã có output")
    p.add_argument("--rebuild", action="store_true",
                   help="sau khi sửa tay segments.vi.json: làm lại phụ đề + TTS + mix + render")
    p.add_argument("--no-review", action="store_true", help="bỏ lượt soát bản dịch (rẻ hơn, kém hơn)")
    p.add_argument("--no-sync", action="store_true", help="bỏ bước AI kiểm tra & sửa đồng bộ thời gian")
    p.add_argument("--single-speaker", action="store_true",
                   help="cả video chỉ 1 người nói: bỏ qua phân tích nhân vật, dùng 1 giọng cho mọi câu")
    p.add_argument("--text-from", choices=["auto", "speech", "screen"], default="auto",
                   help="lấy lời để dịch từ: auto (giọng nói; video không có lời nói mà có chữ Trung thì tự đọc chữ) | "
                        "speech (giọng nói) | screen (chữ Trung in trên video)")
    p.add_argument("--meme", action="store_true",
                   help="video meme / toàn chữ: lời lấy từ chữ trên hình, chữ Việt in đè đúng chỗ chữ Trung, kiểu chữ meme")
    p.add_argument("--subs-only", action="store_true",
                   help="chỉ dịch + in phụ đề tiếng Việt, giữ nguyên tiếng gốc (bỏ giọng mẫu, lồng tiếng, khớp thời gian, trộn âm)")
    p.add_argument("--tts", choices=["edge", "piper", "clone", "eleven", "vc"], default="edge",
                   help="edge: giọng Microsoft | piper: offline | clone: VieNeu clone giọng từng người | "
                        "eleven: ElevenLabs clone giọng từng người (cần ELEVENLABS_API_KEY) | "
                        "vc: TTS + Seed-VC đổi sang giọng người gốc (cần GPU)")
    p.add_argument("--voice", help="giọng chung cho cả video, mã trong voices_lib (vd preset:be-gai, google, "
                                   "edge:vi-VN-HoaiMyNeural). Giọng riêng từng người: speakers.json → \"tts\"")
    a = p.parse_args()
    if a.ai == "chatgpt":
        os.environ["LLM_PROVIDER"] = "codex"
    cfg.TTS_ENGINE = a.tts
    cfg.SUBS_ONLY = a.subs_only
    cfg.MEME = a.meme
    cfg.TEXT_FROM = "screen" if cfg.MEME else a.text_from
    cfg.SINGLE_SPEAKER = a.single_speaker
    cfg.DEFAULT_VOICE = a.voice or None
    if cfg.TTS_ENGINE == "vc" and seedvc_python() == sys.executable:      # không thấy venv của Seed-VC
        print("! Chưa cài Seed-VC (mục Thành phần) → tạm dùng giọng edge. Cài xong bấm Làm lại giọng + video.")
        cfg.TTS_ENGINE = "edge"

    wd = Path(a.out)
    wd.mkdir(parents=True, exist_ok=True)
    cfg.WD = wd                                    # ai.prompts lấy prompt riêng của dự án (nếu có) từ thư mục này
    glossary = read_json(Path(a.glossary)) if a.glossary else {}

    run = {
        "ingest":    lambda f: step_ingest(a.src, wd, a.cookies_from_browser, f, a.cookies),
        "separate":  lambda f: step_separate(wd, f, dub=a.orig_voice_vol == 0),
        "hardsub":   lambda f: step_hardsub(wd, f),
        "asr":       lambda f: (step_asr(wd, f), free_gpu()),
        "screen":    lambda f: step_screen(wd, f),
        "prosody":   lambda f: (step_prosody(wd, f), free_gpu()),
        "voices":    lambda f: step_voices(wd, f),
        "terms":     lambda f: step_terms(wd, glossary, f),
        "translate": lambda f: step_translate(wd, not a.no_review, f),
        "subtitle":  lambda f: step_subtitle(wd, f),
        "tts":       lambda f: step_tts(wd, f),
        "sync":      lambda f: None if a.no_sync else step_sync(wd, f),
        "mix":       lambda f: step_mix(wd, a.orig_voice_vol, f),
        "render":    lambda f: step_render(wd, a.burn_subs, f, a.subs_only),
        "package":   lambda f: step_package(wd, f),
    }
    log_environment(a)
    free = paths.disk_free_gb(wd)
    print(f"ℹ Ổ chứa dự án còn trống {free:.1f} GB · file tạm: {paths.TMP}", flush=True)
    if free < 3:
        raise SystemExit(f"✖ Ổ đĩa chứa app chỉ còn {free:.1f} GB trống (cần ít nhất 3 GB để tải model và xử lý video). "
                         "Dọn bớt rồi chạy lại.")

    def run_steps(names: list[str], force: bool) -> list:
        """Chạy từng bước; mỗi bước ghi ✓ + thời gian, lỗi thì ghi ✖ + traceback đầy đủ rồi dừng.
        Bước nào chạy được song song (parallel_plan) thì chạy nền, tới lượt mới in nhật ký của nó."""
        import traceback
        if a.only:
            order, bg = list(names), {}
        else:
            order, bg = parallel_plan(names)
        if bg and not isinstance(sys.stdout, _SplitOut):
            sys.stdout = _SplitOut(sys.stdout)
        print("@@PLAN " + ",".join(order), flush=True)
        jobs = {}

        def background(name, box):
            _TL.buf = box["buf"]
            try:
                run[name](force)
            except BaseException as e:  # noqa: BLE001
                box["err"] = (e, traceback.format_exc().rstrip())
            box["t1"] = time.time()

        def launch(after):
            for name, trig in bg.items():
                if trig == after and name not in jobs:
                    box = {"buf": [], "err": None, "t0": time.time(), "t1": None}
                    box["th"] = threading.Thread(target=background, args=(name, box), daemon=True, name=name)
                    box["th"].start()
                    jobs[name] = box

        launch(None)
        timings = []
        for name in order:
            t0 = time.time()
            reset_progress()
            box = jobs.get(name)
            try:
                if box:
                    box["th"].join()
                    sys.stdout.real.write("".join(box["buf"]))
                    sys.stdout.flush()
                    if box["err"]:
                        e, tb = box["err"]
                        print(f"✖ LỖI ở bước {name} sau {box['t1'] - box['t0']:.0f}s: {type(e).__name__}: {e}", flush=True)
                        print(tb, flush=True)
                        raise SystemExit(1)
                else:
                    run[name](force)
            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except BaseException as e:  # noqa: BLE001
                print(f"✖ LỖI ở bước {name} sau {time.time() - t0:.0f}s: {type(e).__name__}: {e}", flush=True)
                print(traceback.format_exc().rstrip(), flush=True)
                raise SystemExit(1)
            if box:
                took, waited = box["t1"] - box["t0"], time.time() - t0
                timings.append((name, took))
                print(f"✓ {name} xong ({took:.1f}s, chạy song song — phải chờ thêm {waited:.1f}s)", flush=True)
            else:
                timings.append((name, time.time() - t0))
                print(f"✓ {name} xong ({time.time() - t0:.1f}s)", flush=True)
            launch(name)
        return timings

    def plan(names: list[str]) -> list[str]:
        skip = (SUBS_SKIP if a.subs_only else set()) | (SCREEN_SKIP if cfg.TEXT_FROM == "screen" else set())
        if cfg.TEXT_FROM == "screen" and not cfg.MEME and SCREEN_VOICES:     # vẫn nghe giọng để biết câu chữ nào ai nói
            skip -= {"separate", "asr"}
        return [n for n in names if n not in skip]

    if cfg.MEME:
        print("ℹ Video meme: lấy lời từ chữ trên hình, in chữ Việt đè đúng chỗ chữ Trung", flush=True)
    if cfg.TEXT_FROM == "screen":
        print("ℹ Lấy lời từ chữ Trung trên video: " + ("vẫn nghe giọng để biết ai nói câu nào; bỏ đo ngữ điệu, giọng mẫu"
              if SCREEN_VOICES and not cfg.MEME else "bỏ tách giọng, nhận dạng lời nói, đo ngữ điệu, giọng mẫu"), flush=True)
    if a.subs_only:
        print("ℹ Chế độ chỉ phụ đề: bỏ giọng mẫu, lồng tiếng, khớp thời gian, trộn âm — giữ nguyên tiếng gốc"
              + ("; có phụ đề Trung in sẵn thì chữ Việt theo đúng từng dòng chữ gốc" if SUBS_FOLLOW_SCREEN and not cfg.MEME else ""),
              flush=True)
    if a.rebuild:
        fill_restored(wd)                      # câu bạn bấm Thêm lại mà chưa gõ bản dịch → AI dịch trước
        names = plan(REBUILD)
        timings = run_steps(names, True)
    else:
        if a.only:
            names = [a.only]
        elif a.steps:
            bad = [x for x in a.steps.split(",") if x not in STEPS]
            if bad:
                raise SystemExit(f"Bước không hợp lệ: {bad}. Các bước: {', '.join(STEPS)}")
            names = [x for x in STEPS if x in a.steps.split(",")]          # luôn chạy theo đúng thứ tự
        else:
            names = STEPS[:STEPS.index(a.until) + 1] if a.until else STEPS
        names = plan(names)
        if not names:
            raise SystemExit("Chế độ chỉ phụ đề không có bước nào trong số đã chọn để chạy.")
        timings = run_steps(names, a.force)
    slow = [f"{n} {t:.0f}s" for n, t in timings if t >= 1]
    if slow:
        print(f"⏱ Thời gian: {', '.join(slow)} — tổng {sum(t for _, t in timings):.0f}s")
    if names[-1] not in ("render", "package"):
        print(f"\n✅ Xong các bước: {', '.join(names)}")
        return
    print(f"\n✅ Xong: {wd / 'output.mp4'}")
