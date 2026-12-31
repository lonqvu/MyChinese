"""Chạy cả app như người dùng: lệnh pipeline, máy chủ web tạo dự án, đăng video với khung + tiêu đề.
AI là AI giả (fake_llm), video là video giả lập → không cần mạng."""
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

import pytest
from PIL import Image

from conftest import needs_ffmpeg, needs_ocr
from videos import SHOP_SUBS

pytestmark = [pytest.mark.slow, needs_ocr, needs_ffmpeg]


def run_pipeline(app_root, app_env, src, out, *args):
    r = subprocess.run([sys.executable, "-m", "douyin_dub.pipeline", str(src), "--out", str(out), *args],
                       cwd=app_root, env=app_env, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    return r.stdout


def test_subtitles_only_from_screen(app_root, app_env, media):
    job = app_root / "jobs" / "shop"
    run_pipeline(app_root, app_env, media["shop"], job, "--subs-only", "--text-from", "screen", "--burn-subs")
    segs = json.loads((job / "segments.vi.json").read_text())
    assert [s["zh"] for s in segs] == SHOP_SUBS
    assert segs[0]["vi"] == "Ông chủ"
    assert "Ông chủ" in (job / "vi.srt").read_text()
    assert (job / "output.mp4").stat().st_size > 10_000
    # lần xuất trước bị ngắt giữa chừng (tắt app): output.mp4 dở → Chạy tiếp phải xuất lại, không báo xong với file hỏng
    from douyin_dub.pipeline.util import video_ok
    assert video_ok(job / "output.mp4")
    data = (job / "output.mp4").read_bytes()
    (job / "output.mp4").write_bytes(data[: len(data) // 2])
    assert not video_ok(job / "output.mp4")
    out = run_pipeline(app_root, app_env, media["shop"], job, "--subs-only", "--text-from", "screen", "--burn-subs")
    assert "hỏng" in out and video_ok(job / "output.mp4") and not (job / "output.tmp.mp4").exists()


def test_framing_outside_drive_once_and_resume(media, tmp_path, monkeypatch):
    """Ghép khung: ghi trong thư mục dự án (Drive không thấy file đang ghi dở), xong mới chép video.mp4 vào thư mục
    đăng; đang ghép thì không chạy chồng; tắt app giữa chừng → mở lại ghép tiếp."""
    import shutil
    import threading
    from douyin_dub import publish
    from douyin_dub.pipeline.util import video_ok
    d, out = tmp_path / "jobs" / "j1", tmp_path / "Drive" / "j1"
    d.mkdir(parents=True), out.mkdir(parents=True)
    shutil.copy(media["shop"], d / "output.mp4")
    seen, gate = [], threading.Event()
    real = publish.apply_frame

    pcts = []

    def spy(src, png, dst, *a, **k):
        seen.append(dst)
        gate.wait(30)
        prog = k.get("on_progress")
        k["on_progress"] = (lambda f: (pcts.append(f), prog(f))) if prog else None
        real(src, png, dst, *a, **k)
    monkeypatch.setattr(publish, "apply_frame", spy)
    monkeypatch.setattr(publish, "title_frame_for", lambda d_, png, title, env: png)
    (out / "video.tmp.mp4").write_bytes(b"do dang")                    # file tạm kiểu cũ còn sót trong Drive
    assert publish._start_framing(d, d / "output.mp4", media["frame"], out, "T", {})
    assert (d / "framing.json").exists()
    assert not publish._start_framing(d, d / "output.mp4", media["frame"], out, "T", {})   # đang ghép → không chồng
    assert publish.framing_busy(d)
    gate.set()
    publish._FRAMING[str(d.resolve())].join(120)
    assert seen and seen[0].parent == d                                  # ghép trong thư mục dự án, không trong Drive
    assert video_ok(out / "video.mp4") and Image.open(media["frame"]).size == (1080, 1920)
    assert not (out / "video.tmp.mp4").exists() and not (d / "framing.json").exists() and not (d / "framed.mp4").exists()
    assert pcts and max(pcts) > 0.5                                       # có báo % ghép khung
    assert json.loads((d / "state.json").read_text(encoding="utf-8"))["framing_result"]["ok"] is True
    # tắt app giữa chừng: còn framing.json + file dở → mở app ghép lại
    (out / "video.mp4").unlink()
    (out / "video.tmp.mp4").write_bytes(b"do dang")
    (out / "video.mp4.dang_chep").write_bytes(b"chep do")                # máy tắt giữa lúc chép vào Drive
    (d / "framing.json").write_text(json.dumps({"out": str(out), "frame": str(media["frame"]), "title": "T"}))
    # Drive chưa mở lúc khởi động → giữ dấu, không ghép, không xoá
    gone = tmp_path / "Drive_chua_mo" / "j1"
    (d / "framing.json").write_text(json.dumps({"out": str(gone), "frame": str(media["frame"]), "title": "T"}))
    assert publish.resume_framing(tmp_path / "jobs", {}) == 0
    assert json.loads((d / "framing.json").read_text())["phase"] == "cho_drive"
    (d / "framing.json").write_text(json.dumps({"out": str(out), "frame": str(media["frame"]), "title": "T"}))
    assert publish.resume_framing(tmp_path / "jobs", {}) == 1
    publish._FRAMING[str(d.resolve())].join(120)
    assert video_ok(out / "video.mp4") and not (out / "video.tmp.mp4").exists() and not (d / "framing.json").exists()
    assert not (out / "video.mp4.dang_chep").exists()


def test_frame_full_size_video_over_frame(media, tmp_path):
    """FRAME_FIT=full (mặc định): video giữ cỡ (đầy bề ngang), nằm trên khung; fit: thu nhỏ vừa ô như cũ."""
    import subprocess
    import numpy as np
    from douyin_dub import publish
    src = tmp_path / "ngang.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=854x480:d=1",
                    "-pix_fmt", "yuv420p", str(src)], check=True)
    hole = publish.frame_hole(media["frame"])
    for fit in ("full", "fit"):
        out = tmp_path / f"{fit}.mp4"
        publish.apply_frame(src, media["frame"], out, fit)
        png = tmp_path / f"{fit}.png"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(out), "-frames:v", "1", str(png)], check=True)
        a = np.array(Image.open(png).convert("RGB")).astype(int)
        red = (a[:, :, 0] > 180) & (a[:, :, 1] < 80) & (a[:, :, 2] < 80)
        ys, xs = np.where(red)
        cy = hole["y"] + hole["h"] // 2
        if fit == "full":
            assert xs.min() <= 2 and xs.max() >= 1077                     # đầy bề ngang, đè lên viền khung
            assert abs((ys.min() + ys.max()) / 2 - cy) < 6                # giữa chỗ ô video
            assert not red[:hole["y"] - 40].any()                         # tiêu đề trên khung vẫn thấy
        else:
            assert xs.min() >= hole["x"] - 2 and xs.max() <= hole["x"] + hole["w"] + 2


def test_meme(app_root, app_env, media):
    job = app_root / "jobs" / "meme"
    run_pipeline(app_root, app_env, media["meme"], job, "--meme", "--subs-only", "--burn-subs")
    assert "Bảo hiểm" in (job / "vi.ass").read_text()
    assert (job / "output.mp4").stat().st_size > 10_000


def test_web_server_creates_and_runs_job(app_root, app_env, media):
    log = app_root / "server.log"
    p = subprocess.Popen([sys.executable, "-m", "douyin_dub.web", "--no-browser"], cwd=app_root, env=app_env,
                         stdout=open(log, "w"), stderr=subprocess.STDOUT)
    try:
        base = None
        for _ in range(90):
            time.sleep(1)
            m = re.search(r"http://127\.0\.0\.1:\d+", log.read_text())
            if m:
                base = m.group(0)
                break
        assert base, log.read_text()[-2000:]

        def get(path):
            with urllib.request.urlopen(base + path, timeout=60) as r:
                return r.read()

        for path in ("/", "/js/main.js", "/api/jobs", "/api/settings", "/api/prompts", "/api/profiles", "/api/frame_info"):
            get(path)
        bnd = uuid.uuid4().hex
        body = (f'--{bnd}\r\nContent-Disposition: form-data; name="options"\r\n\r\n'
                + json.dumps({"mode": "subs", "text_from": "screen"})
                + f'\r\n--{bnd}\r\nContent-Disposition: form-data; name="file"; filename="shop.mp4"\r\n'
                  "Content-Type: video/mp4\r\n\r\n").encode() + media["shop"].read_bytes() + f"\r\n--{bnd}--\r\n".encode()
        req = urllib.request.Request(base + "/api/jobs", data=body, method="POST",
                                     headers={"Content-Type": f"multipart/form-data; boundary={bnd}"})
        job_id = json.loads(urllib.request.urlopen(req).read())["id"]
        for _ in range(300):
            time.sleep(1)
            job = json.loads(get(f"/api/jobs/{job_id}"))
            if job.get("status") not in ("running", "queued"):
                break
        assert job["status"] == "done", (app_root / "jobs" / job_id / "run.log").read_text()[-3000:]
        segs = json.loads(get(f"/api/jobs/{job_id}/segments"))
        assert [s["zh"] for s in segs] == SHOP_SUBS
    finally:
        p.terminate()
        p.wait(timeout=30)


def test_frame_title_replaced(media, tmp_path):
    from douyin_dub import publish
    png = media["frame"]
    hole = publish.frame_hole(png)
    lines = publish.frame_text_lines(png, hole)
    assert len(lines) == 2
    out = tmp_path / "framed.png"
    publish.frame_with_title(png, "Ông chủ bán bật lửa giá một tệ thôi", out, lines)
    a, b = Image.open(png).convert("RGBA"), Image.open(out).convert("RGBA")
    assert a.size == b.size
    assert a.crop((0, 100, 1080, 330)).tobytes() != b.crop((0, 100, 1080, 330)).tobytes()   # tiêu đề đã thay
    assert b.getpixel((540, 900))[3] == 0                                                     # lỗ đặt video vẫn trong suốt


def test_frame_bottom_episode_and_channel(media, tmp_path):
    """Khung thật của người dùng: bỏ ô "TẬP 01" (cả đường kẻ hai bên), thay "@kenhcuaban" bằng tên kênh mới;
    dòng "THEO DÕI…", đường cong góc và lỗ đặt video giữ nguyên."""
    import numpy as np
    from douyin_dub import publish
    png, out = media["channel_frame"], tmp_path / "bottom.png"
    assert publish.frame_bottom(png, out, episode="bo", channel="meofmeosmeo")
    hole = publish.frame_hole(out)
    texts = [l["text"] for l in publish._lines_below(np.array(Image.open(out).convert("RGBA")), hole)]
    joined = " ".join(texts).replace(" ", "").lower()
    assert "tập" not in joined and "kenhcuaban" not in joined
    assert "@meofmeosmeo" in joined and "theod" in joined
    a, b = np.array(Image.open(png).convert("RGB")).astype(int), np.array(Image.open(out).convert("RGB")).astype(int)
    gold = lambda im, box: int(((im[box[1]:box[3], box[0]:box[2], 0] > 200) & (im[box[1]:box[3], box[0]:box[2], 2] < 120)).sum())  # noqa: E731
    assert gold(b, (395, 1495, 685, 1565)) < 50 and gold(b, (150, 1520, 360, 1540)) < 20 and gold(b, (720, 1520, 930, 1540)) < 20
    assert gold(b, (900, 1700, 1045, 1860)) > 0.9 * gold(a, (900, 1700, 1045, 1860))       # đường cong góc còn nguyên
    assert np.abs(a[1680:1720] - b[1680:1720]).max() < 10                                   # dòng THEO DÕI không đổi
    assert Image.open(out).convert("RGBA").getpixel((540, 900))[3] == 0
    assert not publish.frame_bottom(png, tmp_path / "x.png")                                # không sửa gì → False


def test_frame_title_in_light_panel(media, tmp_path):
    """Khung có ô tiêu đề màu kem, chữ nâu: chữ mới màu nâu (không trắng), nằm gọn trong ô — không đè biểu tượng
    bên phải, hình trang trí bên trái, viền vàng của ô; chỗ xoá lấp màu kem, không lem màu nền tối."""
    import numpy as np
    from douyin_dub import publish
    png, out = media["panel_frame"], tmp_path / "panel.png"
    assert publish.frame_with_title(png, "Cụ ông liều mạng tặng khăn len cho người mình thương", out)
    a, b = np.array(Image.open(png).convert("RGB")).astype(int), np.array(Image.open(out).convert("RGB")).astype(int)
    changed = np.abs(a - b).max(2) > 30
    ys, xs = np.where(changed[:250])
    assert xs.min() > 235 and xs.max() < 945 and ys.min() >= 106 and ys.max() < 224    # chỉ đổi bên trong ô
    assert np.abs(a[95:106, 300:900] - b[95:106, 300:900]).max() < 10                   # viền trên của ô còn nguyên
    new_ink = (b.mean(2) < 120) & (a.mean(2) > 200)                                       # nét tối vẽ lên chỗ từng là nền kem
    assert new_ink[110:225, 235:945].sum() > 2000                                         # chữ mới màu nâu, không phải trắng
    cream = b[110:225, 235:945][~changed[110:225, 235:945]]
    assert np.median(cream.mean(1)) > 200                                                # nền ô vẫn màu kem


def test_frame_title_centered_when_ocr_misses_part(media, tmp_path):
    """OCR chỉ nhận được nửa phải chữ mẫu: vẫn xoá hết chữ mẫu (cả nửa bị sót) và căn tiêu đề giữa ô kem,
    không lệch theo ô chữ OCR; hình trang trí, biểu tượng trong ô giữ nguyên."""
    import numpy as np
    from douyin_dub import publish
    png = media["panel_frame"]
    lines = publish.frame_text_lines(png, publish.frame_hole(png))
    x0, y0, x1, y1 = lines[0]["box"]
    part = [dict(lines[0], box=[(x0 + x1) // 2, y0, x1, y1])]
    out = tmp_path / "part.png"
    assert publish.frame_with_title(png, "Mua bưởi", out, part)
    a = np.array(Image.open(png).convert("RGB")).astype(int)
    b = np.array(Image.open(out).convert("RGB")).astype(int)
    dark_b = b.mean(2) < 120
    ys, xs = np.where(dark_b[110:225, 235:945])
    cx = (xs.min() + xs.max()) / 2 + 235
    assert abs(cx - (235 + 945) / 2) < 40                                   # giữa ô, không lệch sang phải
    full = tmp_path / "full.png"                                            # so với khi OCR nhận đủ chữ mẫu
    assert publish.frame_with_title(png, "Mua bưởi", full)
    c = np.array(Image.open(full).convert("RGB")).astype(int)
    assert (np.abs(b - c).max(2) > 40).sum() < 300                         # nửa bị sót cũng xoá sạch, cùng chỗ đặt chữ
    assert np.abs(a[125:205, 950:1030] - b[125:205, 950:1030]).max() < 10   # biểu tượng trong ô giữ nguyên
    assert np.abs(a[70:260, 20:200] - b[70:260, 20:200]).max() < 10         # hình trang trí bên trái giữ nguyên


def test_opaque_frame_gets_transparent_hole(media, tmp_path):
    """Khung do AI vẽ thường không có vùng trong suốt (giữa trắng đặc, ảnh nhỏ hơn 1080) → app tự làm vùng giữa
    trong suốt, phóng lên 1080 bề ngang."""
    from douyin_dub import publish
    src = Image.open(media["panel_frame"]).convert("RGBA")
    white = Image.new("RGB", src.size, (254, 254, 254))
    white.paste(src, mask=src.getchannel("A"))
    jpg_like = tmp_path / "khung_trang.png"
    white.resize((941, 1672)).save(jpg_like)
    out = tmp_path / "khung_trong.png"
    assert publish.make_transparent_hole(jpg_like, out)
    hole = publish.frame_hole(out)
    assert hole["W"] == 1080 and abs(hole["x"] - 40) <= 6 and abs(hole["y"] - 260) <= 8 and hole["h"] > 1380
    assert Image.open(out).getpixel((540, 1000))[3] == 0 and Image.open(out).getpixel((540, 160))[3] == 255
    assert Image.open(out).size == (1080, 1920)                        # 941x1672 phóng đúng 1080x1920, không ra 1919


def test_opaque_frame_hole_same_color_as_background(tmp_path):
    """Khung 3:4, trong ô đặt video cùng màu nền khung; hình trang trí viền đen đè lên viền vàng của ô (nối thông
    trong/ngoài ô qua nét đen) → vẫn tách đúng ô, không lan ra cả nền."""
    from PIL import ImageDraw
    from douyin_dub import publish
    im = Image.new("RGB", (1086, 1448), (9, 15, 26))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((15, 465, 1070, 1005), radius=50, outline=(254, 206, 52), width=16)
    for cx, cy in ((80, 480), (1005, 985)):                  # bàn chân: viền đen dày nối trong/ngoài ô
        d.ellipse((cx - 40, cy - 40, cx + 40, cy + 40), fill=(255, 255, 255), outline=(0, 0, 8), width=8)
        d.line((cx - 60, cy, cx + 60, cy), fill=(0, 0, 8), width=6)
    src, out = tmp_path / "k.png", tmp_path / "k_trong.png"
    im.save(src)
    assert publish.make_transparent_hole(src, out)
    h = publish.frame_hole(out)
    assert 25 <= h["x"] <= 45 and 470 <= h["y"] <= 495 and 990 <= h["w"] <= 1040 and 490 <= h["h"] <= 535
    assert Image.open(out).getpixel((300, 1200))[3] == 255     # nền ngoài ô không bị làm trong suốt


def _piper_model():
    m = Path(os.environ.get("PIPER_MODEL", "models/vi_VN-vais1000-medium.onnx"))
    return m if importlib.util.find_spec("piper") and m.exists() else None


@pytest.mark.skipif(_piper_model() is None, reason="cần piper-tts và giọng vi_VN-vais1000-medium (PIPER_MODEL)")
def test_dub_with_piper(app_root, app_env, media):
    """Lồng tiếng đủ bước: đọc chữ → dịch → đọc giọng Piper (offline) → khớp thời gian → trộn âm → xuất video."""
    job = app_root / "jobs" / "dub"
    app_env["PIPER_MODEL"] = str(_piper_model().resolve())
    log = run_pipeline(app_root, app_env, media["shop"], job, "--text-from", "screen", "--tts", "piper", "--burn-subs")
    for step in ("tts", "sync", "mix", "render"):
        assert f"✓ {step} xong" in log
    manifest = json.loads((job / "tts" / "manifest.json").read_text())
    assert len(manifest) == len(SHOP_SUBS)
    assert (job / "output.mp4").stat().st_size > 10_000


def test_logo_in_video_corner(media, tmp_path):
    """LOGO_IMAGE: logo nằm ở góc video (mặc định trên phải, cách mép 2%), cỡ theo % bề ngang video."""
    import subprocess
    import numpy as np
    from douyin_dub import publish
    src = tmp_path / "ngang.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=red:s=854x480:d=1",
                    "-pix_fmt", "yuv420p", str(src)], check=True)
    logo_png = tmp_path / "logo.png"
    Image.new("RGBA", (200, 100), (0, 255, 0, 255)).save(logo_png)
    env = {"LOGO_IMAGE": str(logo_png), "LOGO_SIZE": "20"}
    for pos in ("tr", "bl"):
        logo = publish.logo_settings(dict(env, LOGO_POS=pos))
        out = tmp_path / f"{pos}.mp4"
        publish.apply_frame(src, media["frame"], out, "full", logo)
        png = tmp_path / f"{pos}.png"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(out), "-frames:v", "1", str(png)], check=True)
        a = np.array(Image.open(png).convert("RGB")).astype(int)
        red = (a[:, :, 0] > 180) & (a[:, :, 1] < 80) & (a[:, :, 2] < 80)
        green = (a[:, :, 1] > 180) & (a[:, :, 0] < 80) & (a[:, :, 2] < 80)
        hole = publish.frame_hole(media["frame"])        # video đầy bề ngang, giữa chỗ ô video (như frame_filter_full)
        sh = round(480 * 1080 / 854 / 2) * 2
        top = min(max(round(hole["y"] + hole["h"] / 2 - sh / 2), 0), 1920 - sh)
        ry, rx = np.array([top, top + sh - 1]), np.array([0, 1079])
        assert red[top + 5, 5] and red[top + sh - 5, 5]
        gy, gx = np.where(green)
        assert abs((gx.max() - gx.min() + 1) - 216) <= 4                  # 20% của 1080
        if pos == "tr":
            assert abs(gx.max() - (rx.max() - 22)) <= 3 and abs(gy.min() - (ry.min() + 22)) <= 3
        else:
            assert abs(gx.min() - (rx.min() + 22)) <= 3 and abs(gy.max() - (ry.max() - 22)) <= 3
    assert publish.logo_settings({"LOGO_IMAGE": str(tmp_path / "khong_co.png")}) is None
    dflt = publish.logo_settings({})                                       # trống = logo mèo có sẵn trong app
    assert dflt and Path(dflt["path"]).name == "logo.png" and Path(dflt["path"]).is_file() and dflt["size"] == 0.10
    assert publish.logo_settings({"LOGO_IMAGE": "0"}) is None             # 0 = tắt


def test_resume_kills_orphan_ffmpeg_and_skips_other_app(media, tmp_path, monkeypatch):
    """Mở app lại: ffmpeg của lần trước còn chạy (giữ khoá file) → dừng nó rồi ghép lại;
    1 cửa sổ app khác còn đang ghép → không đụng vào; 1 dự án lỗi không chặn dự án khác."""
    import shutil
    import subprocess
    import sys
    from douyin_dub import publish
    jobs = tmp_path / "jobs"
    out = tmp_path / "Drive"
    out.mkdir()
    started = []
    monkeypatch.setattr(publish, "_start_framing", lambda d, *a, **k: started.append(d.name) or True)
    # dự án 1: ffmpeg mồ côi (giả bằng 1 tiến trình ngủ), app cũ đã tắt
    orphan = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    killed = []
    monkeypatch.setattr(publish, "_proc_name", lambda pid: {orphan.pid: "ffmpeg", 4242: "python"}.get(int(pid), ""))
    monkeypatch.setattr(publish, "_kill", lambda pid: killed.append(pid) or orphan.kill())
    for name, info in [("a", {"ffmpeg_pid": orphan.pid, "app_pid": 1}), ("b", {"app_pid": 4242}), ("c", {"out": 5})]:   # c: thư mục đăng hỏng
        d = jobs / name
        d.mkdir(parents=True)
        shutil.copy(media["shop"], d / "output.mp4")
        (d / "framing.json").write_text(json.dumps({"out": str(out), "frame": str(media["frame"]), "title": "T", **info}))
    assert publish.resume_framing(jobs, {}) == 1
    assert started == ["a"] and killed == [orphan.pid]                    # b: app khác đang ghép; c: không ghép, không chặn a
    assert (jobs / "b" / "framing.json").exists()
    orphan.wait(10)
