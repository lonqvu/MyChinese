"""API giọng đọc: danh mục, nghe thử."""
import re

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from douyin_dub.voice import library as voices_lib
from douyin_dub.web.common import job_dir
from douyin_dub.web.system import addons_state


router = APIRouter()


@router.get("/api/voices")
def list_voices():
    return {"groups": voices_lib.catalog(addons_state()), "sample": voices_lib.SAMPLE_TEXT}


@router.post("/api/voices/preview")
def preview_voice(body: dict):
    """{voice, text?, job?, spk?} → {url}. "Giống người gốc" thì nghe chính giọng mẫu của nhân vật đó."""
    voice = (body.get("voice") or "").strip()
    if voice in ("vc", "clone", "eleven"):
        job, spk = body.get("job"), body.get("spk")
        if job is not None and spk is not None and (job_dir(job) / f"voices/spk{int(spk)}.wav").exists():
            return {"url": f"/api/jobs/{job}/file/voices/spk{int(spk)}.wav", "note": "Giọng gốc của nhân vật — giọng lồng sẽ mang âm sắc này"}
        raise HTTPException(400, "Giọng này nhại theo giọng nhân vật gốc: mở một video đã qua bước Nghe, vào tab Người nói để nghe thử.")
    if not voice or not voices_lib.known(voice):
        raise HTTPException(400, "Không có giọng này")
    try:
        f = voices_lib.preview(voice, body.get("text"))
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if re.search(r"1006|NoAudio|ConnectionClosed|translate\.google|ConnectTimeout|Max retries|getaddrinfo", msg):
            msg = "Không kết nối được dịch vụ giọng đọc (mạng chặn hoặc bị giới hạn tạm thời). Thử lại sau ít phút hoặc đổi VPN. " + msg[:200]
        raise HTTPException(502, f"Không đọc thử được: {msg[:400]}")
    return {"url": f"/api/voices/file/{f.name}"}


@router.get("/api/voices/file/{name}")
def voice_file(name: str):
    f = voices_lib.PREVIEW_DIR / name
    if not re.fullmatch(r"[0-9a-f]{16}\.mp3", name) or not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="audio/mpeg")
