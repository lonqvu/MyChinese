"""API đăng video: duyệt, đóng gói lại, khung + tiêu đề."""
import time
from pathlib import Path

from fastapi import APIRouter, HTTPException

from douyin_dub import publish
from douyin_dub.web.common import JOBS, env_values, job_dir, read_json
from douyin_dub.web.tasks import save_job_state


router = APIRouter()


def resume_framing() -> None:
    """Mở app: ghép khung lần trước bị ngắt (tắt app giữa chừng) → ghép lại, chạy nền."""
    import threading

    def run():
        try:
            publish.resume_framing(JOBS, env_values())
        except Exception as e:  # noqa: BLE001
            print(f"! Không ghép lại được khung còn dở: {e}", flush=True)
    threading.Thread(target=run, daemon=True).start()


@router.post("/api/jobs/{job_id}/approve")
def approve_job(job_id: str):
    """Duyệt trên web (tương đương nút Duyệt trên Telegram)."""
    d = job_dir(job_id)
    if not (d / "output.mp4").exists():
        raise HTTPException(400, "Chưa có video thành phẩm")
    save_job_state(d, review="approved", approved_at=time.time())
    return {"ok": True, "where": publish.publish(d, env_values())}


@router.post("/api/jobs/{job_id}/publish")
def republish_job(job_id: str):
    """Video đã duyệt: lưu lại vào thư mục đăng (vd sau khi đổi khung / thư mục) — không đổi trạng thái duyệt."""
    d = job_dir(job_id)
    if not (d / "output.mp4").exists():
        raise HTTPException(400, "Chưa có video thành phẩm")
    if read_json(d / "state.json", {}).get("review") != "approved":
        raise HTTPException(400, "Video chưa được duyệt")
    refresh_source_title(d)
    return {"ok": True, "where": publish.publish(d, env_values())}


def refresh_source_title(d: Path) -> None:
    """Dự án làm trước khi app lưu tiêu đề gốc: trước khi ghép lại khung, lấy tiêu đề trên link gốc + dịch
    (chạy bước Lấy video + Đóng gói KHÔNG ép: giữ video, tiêu đề sửa tay giữ nguyên). Lỗi → giữ tiêu đề cũ."""
    import subprocess
    import sys
    from douyin_dub import addons as ins
    from douyin_dub.web.common import HERE
    from douyin_dub.web.jobs import build_args
    st = read_json(d / "state.json", {}) or {}
    src = str(st.get("source", ""))
    pkg = read_json(d / "package.json", {}) or {}
    if not src.startswith(("http://", "https://")) or pkg.get("source_title_vi"):
        return
    args = build_args(str(d / "input.mp4"), d, st.get("options", {}), ["--steps", "ingest,package"])
    try:
        r = subprocess.run([sys.executable, "-m", "douyin_dub.pipeline", *args], cwd=HERE, env=ins.env_with_dotenv(),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
        for line in (r.stdout + r.stderr).splitlines():
            if "tiêu đề" in line:
                print(f"[lưu lại] {line.strip()}", flush=True)
    except Exception as e:  # noqa: BLE001
        print(f"[lưu lại] không lấy được tiêu đề gốc: {type(e).__name__}: {e}", flush=True)


@router.post("/api/jobs/{job_id}/open_published")
def open_published(job_id: str):
    """Mở thư mục chứa video đã duyệt (Explorer trên Windows) — đúng thư mục đã ghi lúc duyệt."""
    import os
    import subprocess
    import sys
    p = Path(read_json(job_dir(job_id) / "state.json", {}).get("publish_dir") or "")
    if not str(p) or not p.is_dir():
        raise HTTPException(404, "Không thấy thư mục đã lưu (Google Drive chưa mở, hoặc thư mục đã bị xoá / đổi tên).")
    if os.name == "nt":
        os.startfile(str(p))  # noqa: S606
    else:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(p)])
    return {"ok": True}


@router.get("/api/frame_info")
def frame_info(path: str = ""):
    """Cài đặt → khung video: kiểm tra ảnh PNG khung, trả chỗ đặt video (vùng trong suốt)."""
    p = Path(path.strip().strip('"').strip("'")).expanduser() if path.strip() else None
    if not p or not p.is_file():
        return {"ok": False, "error": "Không thấy file ảnh ở đường dẫn này."}
    try:
        p = publish.usable_frame(p)
        hole = publish.frame_hole(p)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}
    try:
        n = len(publish.frame_text_lines(p, hole))
    except Exception:  # noqa: BLE001
        n = 0
    return {"ok": True, **hole, "title_lines": n}


@router.get("/api/frame_preview")
def frame_preview(path: str = "", title: str = "1", episode: str = "", channel: str = ""):
    """Ảnh xem trước: khung + chỗ đặt video (ô xám) — để biết app hiểu đúng khung. title=1: thay tiêu đề mẫu
    trên khung bằng 1 tiêu đề ví dụ (như khi Duyệt)."""
    from io import BytesIO
    from PIL import Image, ImageDraw
    from fastapi.responses import Response
    p = Path(path.strip().strip('"').strip("'")).expanduser()
    try:
        p = publish.usable_frame(p) if p.is_file() else p      # khung giữa màu trắng đặc → tự làm trong suốt
        hole = publish.frame_hole(p)
        fr = Image.open(p).convert("RGBA").resize((hole["W"], hole["H"]))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, str(e))
    if title != "0":
        try:
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                tmp = Path(td) / "khung.png"
                if publish.frame_with_title(p, "Tiêu đề ví dụ của video sẽ nằm ở đây, tự xuống dòng cho vừa", tmp):
                    fr = Image.open(tmp).convert("RGBA")
                    fr.load()
        except Exception:  # noqa: BLE001
            pass
    if episode.strip() or channel.strip():           # chữ phía dưới: bỏ nhãn tập / thay tên kênh
        try:
            import tempfile
            with tempfile.TemporaryDirectory() as td:
                src, tmp = Path(td) / "a.png", Path(td) / "b.png"
                fr.save(src)
                if publish.frame_bottom(src, tmp, episode, channel):
                    fr = Image.open(tmp).convert("RGBA")
                    fr.load()
        except Exception:  # noqa: BLE001
            pass
    bg = Image.new("RGBA", fr.size, (30, 30, 30, 255))
    d = ImageDraw.Draw(bg)
    x, y, w, h = hole["x"], hole["y"], hole["w"], hole["h"]
    d.rectangle((x, y, x + w, y + h), fill=(120, 140, 170, 255))
    d.line((x, y, x + w, y + h), fill=(200, 210, 230, 255), width=6)
    d.line((x + w, y, x, y + h), fill=(200, 210, 230, 255), width=6)
    bg.alpha_composite(fr)
    bg = bg.convert("RGB")
    bg.thumbnail((360, 640))
    buf = BytesIO()
    bg.save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png")


@router.get("/api/publish_dir")
def publish_dir_info(path: str = ""):
    """Cài đặt → thư mục video đã duyệt: gợi ý thư mục Google Drive + kiểm tra đường dẫn đang nhập."""
    p = Path(path.strip().strip('"')).expanduser() if path.strip() else None
    return {"drive": publish.drive_folders(), "default": str(publish.QUEUE),
            "exists": bool(p and p.is_dir()), "path": str(p) if p else ""}
