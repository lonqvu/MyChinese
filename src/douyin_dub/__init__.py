"""Douyin Dub — video tiếng Trung → lồng tiếng / thuyết minh / phụ đề tiếng Việt.

Các phần:
  pipeline/   các bước xử lý 1 video (tải → đọc chữ / nghe lời → dịch → lồng tiếng → xuất video)
  web/        máy chủ cho giao diện web (FastAPI) — giao diện nằm ở thư mục web/ gốc
  ai/         gọi AI (ChatGPT, Claude, Ollama…) và prompt tuỳ chỉnh
  voice/      thư viện giọng đọc, Seed-VC
  sources/    tải video Douyin, theo dõi kênh
  publish.py  đóng gói video đã duyệt, khung + tiêu đề
  telegram_bot.py, notify.py   điều khiển và báo tin qua Telegram

Import gói này trước tiên: `paths` đưa cache, file tạm, model về thư mục app (không ghi ra ổ C).
"""
from douyin_dub import paths  # noqa: F401
