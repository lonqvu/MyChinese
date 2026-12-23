# douyin_dub — Video tiếng Trung → thuyết minh / lồng tiếng / phụ đề Việt (chạy local, GPU)

Thả video Douyin (hoặc dán link) → app nghe lời / đọc chữ Trung trên hình → AI dịch theo nhân vật, xưng hô →
lồng tiếng hoặc in phụ đề tiếng Việt → bạn duyệt → đóng gói để đăng. Điều khiển được qua Telegram.

## Bắt đầu (Windows)
> Để cả thư mục app ở ổ bạn muốn (vd `D:\DouyinDub`). Python, thư viện, model, file tạm đều nằm trong thư mục đó, không dùng ổ C.
> Dung lượng: ~7GB cho app, thêm ~1GB nếu bật Seed-VC (dùng chung torch với app), 5–10GB cho model Ollama.

Bấm đúp **`DouyinDub.bat`** → hiện menu (10 giây không chọn thì tự mở app):

| Phím | Làm gì |
|---|---|
| **1** | Mở app (lần đầu tự cài hết) |
| 2 | Dịch 1 video bằng dòng lệnh |
| 3 | Cài / sửa thư viện (chọn CUDA 12.8 cho RTX 20–50xx, 12.6 cho card cũ) |
| 4 | Cài / sửa Seed-VC (đổi giọng) |
| 5 | Bật / tắt VieNeu-TTS (giọng đọc mặc định, mặc định bật) |
| 6 | Cập nhật yt-dlp (khi tải Douyin lỗi) |
| 7 | Kiểm tra máy (GPU, ffmpeg, thư viện) |
| 8 | Tải sẵn model |
| 9 | Dọn file tạm + cache thừa |
| C | Dọn bản cũ trên ổ C |

Kéo thả file video vào `DouyinDub.bat` = dịch luôn file đó. Linux/WSL2: `bash douyin.sh`.

Trong app: **Cài đặt** → chọn AI dịch (mặc định ChatGPT Go/Plus qua Codex CLI; hoặc Claude Code, Claude API, GPT API, Ollama) → **Dự án** → thả video / dán link → **▶ Bắt đầu**.
Đóng cửa sổ đen là tắt app. Gỡ: xoá thư mục + icon Desktop.

## Hướng dẫn chi tiết
| Tài liệu | Nội dung |
|---|---|
| [docs/cai-dat.md](docs/cai-dat.md) | Cài thư viện, mọi thứ nằm trong thư mục app, GPU, Ollama, Colab, lỗi hay gặp |
| [docs/dich-video.md](docs/dich-video.md) | Dòng lệnh, sửa tay bản dịch, xưng hô, khớp thời gian, prompt AI, tuỳ chọn, file trong dự án |
| [docs/phu-de-va-meme.md](docs/phu-de-va-meme.md) | Video có phụ đề Trung in sẵn, video meme / toàn chữ |
| [docs/giong-doc.md](docs/giong-doc.md) | VieNeu, clone giọng từng người, Seed-VC, ngữ điệu, so sánh giọng |
| [docs/dang-video-telegram.md](docs/dang-video-telegram.md) | Duyệt + đăng, khung và tiêu đề, hồ sơ kênh, thông báo và điều khiển qua Telegram |
| [docs/phat-trien.md](docs/phat-trien.md) | Cho người sửa code: cấu trúc code, chạy bài thử, quy ước |

## Cấu trúc thư mục
```
DouyinDub.bat / douyin.sh   menu duy nhất (Windows / Linux, WSL2)
src/douyin_dub/             code — xem docs/phat-trien.md
  pipeline/                 các bước xử lý 1 video (mỗi bước 1 file), config.py = mọi cài đặt .env
  web/                      máy chủ cho giao diện (API chia theo nhóm)
  ai/ voice/ sources/       gọi AI + prompt · giọng đọc, Seed-VC · tải Douyin, theo dõi kênh
  publish.py telegram_bot.py notify.py profiles.py
web/                        giao diện (index.html, app.css, js/)
prompts/                    prompt AI mặc định
setup/                      cài đặt: manager.py (mọi việc cài), lock/ (thư viện khoá phiên bản), bootstrap.ps1
tests/                      bài thử tự động (pytest)
docs/                       hướng dẫn chi tiết
extras/                     script phụ (so sánh giọng)
.venv/ seed-vc/ cache/ tools/ models/ jobs/   tạo ra khi chạy, không có trong git
```
