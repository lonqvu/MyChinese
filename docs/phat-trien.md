# Cho người sửa code

← [README](../README.md)

## Cấu trúc code
Toàn bộ code Python là gói `douyin_dub` trong `src/`. App (menu `DouyinDub.bat` → `setup/manager.py`) tự đặt
`PYTHONPATH=src`; tự chạy tay thì thêm biến này:

```bash
PYTHONPATH=src .venv/bin/python -m douyin_dub.web                 # mở giao diện web
PYTHONPATH=src .venv/bin/python -m douyin_dub.pipeline video.mp4 --out jobs/thu --subs-only --burn-subs
```
(Windows: `set PYTHONPATH=src` rồi `.venv\Scripts\python -m douyin_dub.web`.)

```
src/douyin_dub/
  __init__.py        import gói này trước tiên: paths đưa cache / file tạm / model về thư mục app
  paths.py           thư mục gốc, cache/, tools/, file tạm; python_env() cho tiến trình con
  pipeline/          xử lý 1 video — thứ tự các bước xem pipeline/__init__.py
    cli.py           tham số dòng lệnh, chạy các bước (bước độc lập chạy song song)
    config.py        MỌI cài đặt đọc từ .env, chia nhóm theo bước + chế độ lần chạy (cfg.MEME, cfg.SUBS_ONLY…)
    ingest, separate, asr, prosody, voices, terms, translate, tts, sync, subtitle, mix, render, package
                     mỗi bước 1 file, hàm chính là step_<tên>(wd, force)
    screen/          đọc chữ Trung trên hình: detect (dò dải phụ đề), lines (đọc từng dòng), source (chọn lời),
                     clean (sửa chữ đọc sai, bỏ logo / chữ lặp)
    check.py         soát bản dịch: thiếu số, quá ngắn, tên riêng lạ → dịch lại / Cần xem
    overlay.py       chữ Việt in đè, che chữ Trung, phụ đề .ass kiểu meme
    hanviet, seedvc, elevenlabs, speakers, segments, mode, util
  web/               máy chủ FastAPI cho giao diện
    server.py        tạo app, gắn các nhóm API, phục vụ thư mục web/, main()
    jobs, voices, system, settings, publishing, watch    mỗi nhóm API 1 file (APIRouter)
    tasks.py         chạy pipeline nền cho 1 dự án, tiến độ, giải thích lỗi
    common.py        thư mục, .env, JSON dùng chung
    bot_api.py       những hàm máy chủ mà bot Telegram dùng
  ai/llm.py          gọi AI (Codex, Claude Code, API, Ollama) + đọc JSON trong câu trả lời
  ai/prompts.py      prompt tuỳ chỉnh (dự án → prompts_custom/ → prompts/)
  voice/             thư viện giọng đọc; seedvc_worker.py chạy bằng Python của venv Seed-VC
  sources/           tải video Douyin (douyin.py), theo dõi kênh (watcher.py)
  publish.py         đóng gói video đã duyệt, khung + tiêu đề trên khung
  telegram_bot.py    điều khiển qua Telegram; notify.py gửi thông báo
  profiles.py        hồ sơ cấu hình theo kênh; addons.py cài thành phần (gọi setup/manager.py)
  data/              hanviet.json (âm Hán Việt)

web/                 giao diện, không cần build: index.html nạp lần lượt
  js/core.js, status.js, voices.js, new-video.js   tiện ích và phần dùng chung
  js/pages/*.js      mỗi trang 1 file (projects, project, prompts, addons, settings)
  js/main.js         điều hướng + khởi động — nạp cuối cùng
```

Quy ước:
- Mỗi bước pipeline đọc / ghi file trong thư mục dự án (`jobs/<id>/`); chạy lại thì bỏ qua bước đã có kết quả.
- Cài đặt mới: thêm vào `pipeline/config.py` (đúng nhóm, có chú thích), thêm vào `.env.example`, và
  `SETTING_KEYS` trong `web/settings.py` nếu cần sửa trên giao diện.
- Giá trị đổi theo tham số dòng lệnh (`MEME`, `SUBS_ONLY`, `TEXT_FROM`…) luôn đọc qua `cfg.<TÊN>`, không `from config import`.
- Không import vòng giữa các module (bước sau import bước trước, không ngược lại).

## Chạy bài thử
Bài thử dùng video giả lập và AI giả (`tests/fake_llm.py` giả làm máy chủ Ollama) → không cần mạng, không tốn
tiền AI, không đụng tới `jobs/`, `.env` của bạn (chạy trên bản sao app trong thư mục tạm).

```bash
uv pip install --python .venv pytest            # 1 lần
PYTHONPATH=src .venv/bin/python -m pytest        # tất cả (~2 phút)
.venv/bin/python -m pytest -m "not slow"         # bỏ các bài chạy cả pipeline / máy chủ
```

| File | Thử gì |
|---|---|
| `tests/test_llm_json.py` | đọc JSON trong câu trả lời lộn xộn của AI |
| `tests/test_screen_text.py` | chỉ đọc phụ đề, bỏ biển hiệu / nhãn cùng hàng; meme giữ chữ và nhãn |
| `tests/test_end_to_end.py` | chạy pipeline (chỉ phụ đề, meme, lồng tiếng Piper), máy chủ web tạo dự án, khung + tiêu đề |

Cần font chữ Trung (Linux: `apt install fonts-wqy-zenhei`) và ffmpeg; thiếu thì bài thử tương ứng tự bỏ qua.
Bài lồng tiếng cần `piper-tts` và giọng `models/vi_VN-vais1000-medium.onnx` (hoặc biến `PIPER_MODEL`).
