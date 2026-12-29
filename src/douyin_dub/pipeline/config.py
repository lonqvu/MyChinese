"""Cài đặt của pipeline: đọc từ .env (sửa trong Cài đặt của app), kèm chế độ của lần chạy hiện tại.

Các giá trị viết HOA đọc 1 lần lúc nạp. Riêng phần "chế độ lần chạy" (MEME, SUBS_ONLY, TEXT_FROM, WD…)
do cli.main() đặt theo tham số dòng lệnh — module khác đọc qua `cfg.MEME` để luôn thấy giá trị mới nhất."""
import os
from pathlib import Path

from douyin_dub import paths

try:                                   # đọc key / cấu hình từ file .env (nếu có)
    from dotenv import load_dotenv
    load_dotenv(paths.ROOT / ".env")
except ImportError:
    pass


# ---------------- Chế độ của lần chạy — cli.main() đặt theo tham số dòng lệnh; module khác đọc qua cfg.<TÊN>
WD: Path | None = None              # thư mục dự án đang chạy (đặt trong main)
MEME = False               # --meme: video meme/chữ — lời lấy từ chữ trên hình, chữ Việt in đè đúng chỗ chữ Trung,
                           # kiểu chữ meme (đậm, màu, viền dày), chữ nhỏ trên đồ vật chỉ in không đọc
TEXT_FROM = "auto"         # --text-from: auto | speech (giọng nói) | screen (chữ Trung in trên video)
SUBS_ONLY = False          # --subs-only (đặt trong main)
SINGLE_SPEAKER = False      # --single-speaker: cả video coi là 1 người nói (bỏ kết quả phân tích nhân vật)
TTS_ENGINE = "edge"                 # edge | piper | clone  (đặt bằng --tts)
DEFAULT_VOICE: str | None = None    # --voice: giọng chung cho cả video (mã trong voices_lib), None = theo --tts
BLUR_MODE = os.getenv("BLUR_MODE", "soft")      # soft: mép mờ tạo trong ffmpeg (nhanh) | geq: kiểu cũ (chậm, chắc)


# ---------------- Chung


def _device() -> str:
    if os.getenv("DEVICE"):
        return os.environ["DEVICE"]
    try:
        import torch
        return "cuda:0" if torch.cuda.is_available() else "cpu"
    except ImportError:
        return "cpu"


DEVICE = _device()
SR = 44100
VI_CHARS_PER_SEC = 14          # tốc độ đọc tiếng Việt ước lượng
MAX_SPEEDUP = float(os.getenv("MAX_SPEEDUP") or "1.25")   # tăng tốc TTS tối đa (1.35 nghe đã gấp); dài hơn → AI viết lại câu ngắn hơn
VOICES = ["vi-VN-HoaiMyNeural", "vi-VN-NamMinhNeural"]   # luân phiên theo người nói


# ---------------- [2] Tách giọng
DEMUCS_MODEL = os.getenv("DEMUCS_MODEL") or "auto"   # auto | htdemucs (nhanh) | htdemucs_ft (sạch hơn, chậm ~4x)


# ---------------- [2b] [3e] Chữ trên hình: dò phụ đề, đọc chữ, meme
SCREEN_FPS = float(os.getenv("SCREEN_FPS", "4"))     # số khung/giây khi đọc chữ để lấy lời (dày → mốc hiện/tắt chuẩn hơn)
MEME_FPS = float(os.getenv("MEME_FPS") or "4")      # meme: số khung/giây đọc chữ (dày → theo kịp chữ chạy)
OCR_SKIP_SAME = os.getenv("OCR_SKIP_SAME", "1") != "0"   # khung có nét chữ y hệt khung vừa đọc → không đọc lại
SCREEN_VOICES = os.getenv("SCREEN_VOICES", "1") != "0"    # lời từ chữ: vẫn tách + nghe giọng để biết ai nói câu nào
MISSED_FROM_OCR = os.getenv("MISSED_FROM_OCR", "1") != "0"   # bổ sung câu bị nhận dạng giọng nói bỏ sót từ phụ đề in sẵn
TITLE_FROM = (os.getenv("TITLE_FROM") or "goc").strip().lower()   # goc = dịch sát tiêu đề trên link gốc; ai = AI tự viết
ZH_FIX = os.getenv("ZH_FIX", "1") != "0"                       # AI sửa dòng chữ trên hình đọc sai khác hẳn nghĩa lời nghe được

# Chỉ phụ đề + video có phụ đề Trung in sẵn → lời và mốc hiện/tắt lấy theo đúng từng dòng chữ Trung (không mất ý,
# chữ Việt hiện lâu đúng bằng chữ gốc). 0 = theo giọng nói như cũ.
SUBS_FOLLOW_SCREEN = os.getenv("SUBS_FOLLOW_SCREEN", "1") != "0"
SUB_READ_CPS = float(os.getenv("SUB_READ_CPS") or "16")   # chỉ phụ đề: tốc độ đọc chữ (ký tự/giây) để tính độ dài câu
SCREEN_EXTRA_TEXT = os.getenv("SCREEN_EXTRA_TEXT", "0") == "1"   # video có phụ đề lời thoại: lấy cả chữ ngoài dải phụ đề
OVERLAY_MIN_H = float(os.getenv("OVERLAY_MIN_H") or "0.7")   # chữ trên hình thấp hơn 0.7 × phụ đề = chữ có sẵn trong cảnh → bỏ

# ghép tối đa ngần này dòng phụ đề liền nhau (cùng giọng) thành 1 câu. Mặc định TẮT (1): máy nhận giọng hay gộp nhiều
# người thành 1 giọng → ghép nhầm lời của nhiều người vào 1 câu, dịch sai hẳn.
SCREEN_GROUP = int(os.getenv("SCREEN_GROUP") or "1")
MEME_COLOR = os.getenv("MEME_COLOR", "FFE100").lstrip("#")     # màu chữ meme khi không đo được màu gốc (RRGGBB)
MEME_COVER = (os.getenv("MEME_COVER") or "box").lower()   # meme: box = ô nền trắng bó sát chữ Trung + chữ Việt đen | blur = làm mờ
SUB_MATCH_STYLE = os.getenv("SUB_MATCH_STYLE", "1") != "0"   # chữ Việt dùng màu chữ / màu viền như chữ Trung gốc
SUB_SCALE = float(os.getenv("SUB_SCALE") or "0.8")     # cỡ chữ Việt so với chữ Trung gốc (câu Việt dài gấp ~2 → nhỏ hơn)


# ---------------- [3c] Ngữ điệu
PITCH_FOLLOW = float(os.getenv("PITCH_FOLLOW", "0.4"))   # chỉ theo 40% độ cao/thấp của câu gốc → giọng giữ đồng nhất


# ---------------- [4] Dịch
LLM_PARALLEL = int(os.getenv("LLM_PARALLEL", "3"))   # số lượt gọi AI cùng lúc khi soát video dài nhiều đoạn (Pro chịu được 2-3)
TRANSLATE_WHOLE = int(os.getenv("TRANSLATE_WHOLE", "80"))   # ≤ số câu này: dịch/soát cả bài trong 1 lượt gọi AI
TRANSLATE_CHUNK = int(os.getenv("TRANSLATE_CHUNK", "50"))   # video dài hơn: chia đoạn cỡ này, dịch nối tiếp
TRANSLATE_CHECK = os.getenv("TRANSLATE_CHECK", "1") != "0"  # soát bản dịch: thiếu số / quá ngắn / tên riêng lạ → dịch lại


# ---------------- [5] Phụ đề
SUB_DASH = os.getenv("SUB_DASH", "1") != "0"    # gạch "– " đầu dòng khi đổi người nói liền nhau
SUB_READABLE = os.getenv("SUB_READABLE", "1") != "0"     # dòng hiện quá ngắn → kéo dài / hiện chung với dòng sau
SUB_SHOW_CPS = float(os.getenv("SUB_SHOW_CPS") or "15")  # tốc độ đọc phụ đề thoải mái (ký tự/giây)
SUB_FONT = os.getenv("SUB_FONT", "")      # trống = Be Vietnam Pro (đi kèm app); hoặc tên font đã cài, vd Arial
FONT_FILE = paths.ROOT / "web" / "fonts" / "BeVietnamPro-SemiBold.ttf"


# ---------------- [6] Lồng tiếng
TTS_BASE = (os.getenv("TTS_BASE") or "auto").lower()   # giọng đọc thường / bản đọc trước cho Seed-VC: auto | vieneu | edge
PIPER_MODEL = os.getenv("PIPER_MODEL", str(paths.ROOT / "models" / "vi_VN-vais1000-medium.onnx"))
ELEVEN_MODEL = os.getenv("ELEVEN_MODEL", "eleven_v3")      # eleven_multilingual_v2 KHÔNG hỗ trợ tiếng Việt
TRIM_SILENCE = os.getenv("TRIM_SILENCE", "1") != "0"        # cắt lặng đầu/cuối câu đọc trước khi khớp thời gian
VOICE_RMS_DB = float(os.getenv("VOICE_RMS_DB") or "-20")      # mọi câu đọc đưa về cùng 1 mức to (dBFS, phần có tiếng)
SEEDVC_DIR = os.getenv("SEEDVC_DIR", str(paths.ROOT / "seed-vc"))
SEEDVC_STEPS = int(os.getenv("SEEDVC_STEPS", "20"))     # bước khuếch tán mỗi câu: 30 = gốc Seed-VC, 20 ≈ nhanh 1.5x, nghe gần như y hệt
SEEDVC_REF_SEC = float(os.getenv("SEEDVC_REF_SEC", "5"))   # giọng mẫu đưa vào Seed-VC: ngắn → mỗi câu nhẹ hơn nhiều
SEEDVC_BATCH = int(os.getenv("SEEDVC_BATCH", "5"))          # số vế gộp vào 1 lần chạy Seed-VC (1 = tắt gộp)
SEEDVC_BATCH_SEC = float(os.getenv("SEEDVC_BATCH_SEC", "20"))  # tổng độ dài tối đa 1 lô (+ giọng mẫu ≤ 30s cửa sổ Seed-VC)


# ---------------- [7] Trộn âm
MIX_LUFS = float(os.getenv("MIX_LUFS") or "-14")           # độ to cuối (TikTok/Douyin/YouTube ≈ -14 LUFS)
VOICE_GAIN = float(os.getenv("VOICE_GAIN") or "1.6")       # giọng Việt so với nhạc nền
DUCK_RATIO = float(os.getenv("DUCK_RATIO") or "3")         # nhạc nền tự nhỏ khi có lời (≈ -9 dB); 1 = tắt


# ---------------- [8] Xuất video
RENDER_STALL_SEC = float(os.getenv("RENDER_STALL_SEC", "180"))
RENDER_START_SEC = float(os.getenv("RENDER_START_SEC", "90"))   # chưa ra nổi khung hình đầu tiên quá lâu → treo
