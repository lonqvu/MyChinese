# Cài đặt, máy và xử lý lỗi

← [README](../README.md)

## Cài thư viện — vì sao không còn lỗi / cài lại
- Mọi thư viện khoá **đúng phiên bản** trong `setup/lock/` (torch 2.7.1, numpy 1.26…) → máy nào cũng ra cùng 1 môi trường.
- `uv pip sync`: cài đúng danh sách khoá, gỡ gói lạ, chạy lại bao nhiêu lần cũng ra cùng kết quả.
- Cài xong ghi dấu `.venv/douyin_install.json`; lần mở sau so dấu → khớp thì bỏ qua (0.1 giây), không cài lại.
- App và Seed-VC dùng chung 1 cache, torch được hard-link → không tốn 2 lần dung lượng.
- Lỗi mạng tự thử lại 3 lần; lỗi file đang bị khoá / hết ổ báo rõ cách sửa.
- Thư viện tuỳ chọn (VieNeu, yt-dlp mới) cũng đi qua manager, không cài lung tung vào `.venv`.

Dòng lệnh (từ thư mục app): `DouyinDub.bat <lệnh>` hoặc `bash douyin.sh <lệnh>`:
```bat
DouyinDub.bat install --cuda cu126   :: đổi bản CUDA
DouyinDub.bat seedvc                 :: cài/sửa Seed-VC, tự chạy thử đổi giọng
DouyinDub.bat vieneu on              :: bật VieNeu (off để gỡ)
DouyinDub.bat status                 :: xem đang cài gì
```
Người phát triển muốn thêm thư viện: sửa `setup/lock/*.in` → `DouyinDub.bat lock` (sinh lại file khoá cho Windows + Linux) → commit.

## Mọi thứ nằm trong thư mục app (không dùng ổ C)

| Thứ | Ở đâu |
|---|---|
| Python, thư viện | `.venv`, `cache\uv`, `cache\python` |
| Model AI | `cache\modelscope`, `cache\huggingface`, `cache\torch`, `cache\ollama` |
| **File tạm** | `cache\tmp` (tự dọn file cũ hơn 1 ngày khi mở app) |
| ffmpeg, uv, Ollama | `tools\ffmpeg`, `tools\uv`, `tools\ollama` |

Vẫn ở ổ C (cài chung cho cả máy): Claude Code, Node.js, Codex CLI.
Máy đã cài bản cũ (ffmpeg/uv/Ollama trên ổ C, file tạm đầy ổ C): tắt app, mở menu → **C**.

Seed-VC (đổi giọng) lỗi: menu **4**, chạy lại bao nhiêu lần cũng được.
App kiểm tra dung lượng trống trước mỗi video và báo ở thanh bên trái khi ổ còn dưới 5 GB.

## GPU dùng ở đâu
| Bước | GPU | VRAM ước tính |
|---|---|---|
| separate (Demucs) | ✅ | 3–4 GB |
| asr / prosody (FunASR) | ✅ | 1–2 GB |
| tts `--tts vc` (Seed-VC, môi trường riêng `seed-vc/.venv`) | ✅ | 4–6 GB |
| translate với Ollama | ✅ | 5–10 GB tuỳ model |
| render (ffmpeg) | CPU | — |
Ép chạy CPU: đặt `DEVICE=cpu` trong `.env`.

## Dịch hoàn toàn local bằng Ollama (không tốn tiền API)
1. Cài https://ollama.com → `ollama pull qwen2.5:14b` (VRAM 12GB+) hoặc `qwen2.5:7b` (8GB)
2. `.env`: `LLM_PROVIDER=ollama`
Chất lượng dịch thấp hơn Claude/GPT một chút; Ollama và các bước GPU khác chạy lần lượt nên không tranh VRAM
(nếu thiếu VRAM: đóng Ollama trước bước TTS, hoặc dùng model 7b).

## Chạy trên Google Colab (GPU free)
Runtime → Change runtime type → T4 GPU, rồi:
```
!apt -qq install -y ffmpeg
!pip -q install -r setup/lock/app-linux.txt
import os; os.environ["ANTHROPIC_API_KEY"] = "sk-ant-..."
!PYTHONPATH=src python -m douyin_dub.pipeline video.mp4 --out jobs/test01 --burn-subs
```

## Lỗi hay gặp
| Lỗi | Cách sửa |
|---|---|
| Kiểm tra máy báo GPU ❌ | Menu 3 → chọn đúng bản CUDA (card cũ GTX 10xx: 12.6). Cập nhật driver NVIDIA |
| `CUDA out of memory` | Đóng app dùng GPU (game, trình duyệt có tăng tốc), hoặc `DEVICE=cpu` cho lần chạy đó |
| Burn phụ đề lỗi `No such filter: subtitles` | ffmpeg thiếu libass → `winget install Gyan.FFmpeg` |
| Seed-VC lỗi (`fbgemm.dll`, `No module named`, lỗi CUDA) | Menu 4: cài đủ, tự bù module thiếu, chạy thử thật. Log: `cache/install.log` |
| Cài lỗi do mạng / không tải được model | Bật VPN rồi chạy lại menu đó; phần đã cài không phải tải lại |
| Tải Douyin lỗi | Thêm `--cookies-from-browser chrome`, hoặc tải video về tay rồi đưa file mp4 |
