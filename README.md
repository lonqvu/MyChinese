# douyin_dub — Video tiếng Trung → thuyết minh / lồng tiếng Việt (chạy local, GPU)

## Bắt đầu (Windows)
> Để cả thư mục app ở ổ bạn muốn (vd `D:\DouyinDub`): Python, thư viện, model đều nằm trong `cache\` của thư mục đó,
> không dùng ổ C (trừ uv/ffmpeg/Claude Code ~300MB). Dung lượng cần: ~10GB, thêm ~5GB nếu cài Seed-VC, 5–10GB cho model Ollama.

1. Giải nén, bấm đúp **`DouyinDub.bat`**.
   - Lần đầu: tự cài hết (uv, Python 3.11, ffmpeg, PyTorch GPU, thư viện) ~10–20 phút, tạo icon **Douyin Dub** ngoài Desktop.
   - Các lần sau: mở giao diện ngay trên trình duyệt.
2. **Cài đặt** → chọn cách dịch: **Claude Pro/Max** (dùng gói đang trả, cài Claude Code ở mục Thành phần rồi gõ `claude` trong PowerShell để đăng nhập), Claude API, GPT, hoặc Ollama (miễn phí, chạy trên GPU).
3. Tab **🎬 Dịch video** → thả video / dán link → chọn giọng → **▶ Bắt đầu**.

| Màn hình | Dùng để |
|---|---|
| Dự án | Thả video / dán link để dịch; danh sách video đã dịch, trạng thái, số câu cần xem |
| Một dự án | Xem video (tiếng Việt / bản gốc), tiến độ 5 giai đoạn, sửa từng câu với vạch đồng bộ, nghe từng câu, người nói, tải video |
| Thành phần | Cài Seed-VC, VieNeu, Ollama + model dịch, tải sẵn model, kiểm tra máy |
| Cài đặt | API key Claude / GPT / ElevenLabs, chọn AI dịch, GPU/CPU |

Đóng cửa sổ đen (console) là tắt ứng dụng. Gỡ: xoá thư mục + icon Desktop.
Cài lại / sửa lỗi cài: `install.bat`. Linux/WSL2: `bash start.sh`.

## Dùng bằng dòng lệnh (tuỳ chọn)
```bat
run.bat video.mp4 --burn-subs --tts vc
```

## Dịch hoàn toàn local bằng Ollama (không tốn tiền API)
1. Cài https://ollama.com → `ollama pull qwen2.5:14b` (VRAM 12GB+) hoặc `qwen2.5:7b` (8GB)
2. `.env`: `LLM_PROVIDER=ollama`
Chất lượng dịch thấp hơn Claude/GPT một chút; Ollama và các bước GPU khác chạy lần lượt nên không tranh VRAM
(nếu thiếu VRAM: đóng Ollama trước bước TTS, hoặc dùng model 7b).

## GPU dùng ở đâu
| Bước | GPU | VRAM ước tính |
|---|---|---|
| separate (Demucs) | ✅ | 3–4 GB |
| asr / prosody (FunASR) | ✅ | 1–2 GB |
| tts `--tts vc` (Seed-VC, môi trường riêng `seed-vc/.venv`) | ✅ | 4–6 GB |
| translate với Ollama | ✅ | 5–10 GB tuỳ model |
| render (ffmpeg) | CPU | — |
Ép chạy CPU: đặt `DEVICE=cpu` trong `.env`.

## Lỗi hay gặp
| Lỗi | Cách sửa |
|---|---|
| `check_env` báo GPU ❌ | Cài lại torch: `uv pip install --python .venv\Scripts\python.exe --reinstall torch torchaudio --index-url https://download.pytorch.org/whl/cu128` |
| `CUDA out of memory` | Đóng app dùng GPU (game, trình duyệt có tăng tốc), hoặc `DEVICE=cpu` cho lần chạy đó |
| Burn phụ đề lỗi `No such filter: subtitles` | ffmpeg thiếu libass → `winget install Gyan.FFmpeg` |
| Seed-VC lỗi khi cài | Chạy lại setup; hoặc dùng `--tts eleven` / `--tts edge` |
| Tải Douyin lỗi | Thêm `--cookies-from-browser chrome`, hoặc tải video về tay rồi đưa file mp4 |

## Quy trình sửa tay (khuyên dùng)
```bash
# 1. Chạy tới bước trích thuật ngữ
python douyin_dub.py video.mp4 --out job1 --only ingest
python douyin_dub.py video.mp4 --out job1 --only separate
python douyin_dub.py video.mp4 --out job1 --only asr
python douyin_dub.py video.mp4 --out job1 --only terms
# 2. Mở job1/terms.json, sửa tên riêng / xưng hô cho đúng ý
# 3. Dịch (2 lượt: dịch nháp → soát lại)
python douyin_dub.py video.mp4 --out job1 --only translate
# 4. Xem job1/segments.vi.json, sửa tay ở "vi_parts" (từng vế, giữ nguyên số vế)
#    hoặc sửa cả câu ở "vi" (khi đó câu đó đọc 1 lần, không căn theo vế)
# 5. Ra video
python douyin_dub.py video.mp4 --out job1 --burn-subs
# 6. Sửa thêm câu nào trong segments.vi.json → build lại phần audio + video, không dịch lại
python douyin_dub.py video.mp4 --out job1 --burn-subs --rebuild
```
Sửa `terms.json` sau khi đã dịch thì chạy `--only translate --force` rồi `--rebuild`.

## Phụ đề Trung in cứng
Bước `hardsub` tự dò bằng OCR (1 frame/giây). Nếu video có phụ đề Trung in sẵn thì khi `--burn-subs`
sẽ làm mờ dải đó và đặt phụ đề Việt vào đúng chỗ. Không có thì tự bỏ qua. Kết quả ở `hardsub.json`
(sửa tay được nếu muốn chỉnh vùng che, hoặc ghi `{}` để tắt).

## Khớp thời gian theo từng vế
ASR trả mốc thời gian từng chữ → mỗi câu tách thành các vế (theo dấu câu). Bước dịch dịch theo từng vế,
độ dài mỗi vế tính theo tốc độ đọc thật của giọng TTS (tự đo, lưu ở `tts_cps.json`). Bước TTS đặt từng vế
đúng lúc người gốc nói vế đó: dài quá thì tăng tốc (≤1.35x), ngắn quá thì giãn chậm (≥0.85x).
Phụ đề cũng hiện theo từng vế nên dòng ngắn, đúng lúc.

## AI reviewer đồng bộ (bước `sync`)
Sau khi đọc TTS, đo từng vế: giọng Việt phải lấp ≥70% thời gian người gốc nói vế đó và không đè sang vế sau >0.2s
(điểm kết thúc đo từ chính audio gốc, nên bắt được cả lúc người nói kéo dài chữ cuối).
Vế lệch → AI reviewer viết lại đúng số ký tự cần (dài hơn / ngắn hơn, giữ nghĩa, nối mạch vế trước/sau)
→ đọc lại → đo lại, tối đa 3 vòng. Kết quả ở `sync_report.json`; vế vẫn lệch nằm trong `needs_review` để người xem.
Tắt bằng `--no-sync`. Phụ đề được tạo SAU bước này nên luôn khớp với câu đã sửa.

## Nhiều người nói — clone giọng từng người
1. Bước `asr` tách người nói (FunASR cam++) → mỗi câu có `spk`.
2. Bước `voices` chọn những câu sạch nhất của TỪNG người (đủ dài, to rõ, không sát câu người khác)
   → `voices/spk0.wav`, `spk1.wav`... (6-12s/người) + lời gốc `spk*.txt`.
3. `--tts clone`: câu của ai đọc bằng giọng clone của người đó.
```bash
python douyin_dub.py video.mp4 --out job1 --only voices     # rồi NGHE voices/spk*.wav
python douyin_dub.py video.mp4 --out job1 --tts clone --burn-subs
```
Máy nhận nhầm người → sửa `job1/speakers.json` rồi chạy lại từ bước voices:
```json
{"merge": {"3": 1},                       // người 3 thực ra là người 1
 "voice": {"0": "giong_thuyet_minh.wav"},  // người 0 dùng giọng mẫu do bạn chọn
 "names": {"0": "MC", "1": "Khách mời"}}
```
### Giọng giống người gốc nhất
| Engine | Cách làm | Cần |
|---|---|---|
| `--tts eleven` | ElevenLabs clone giọng từng người (1 lần/người, lưu `voices/eleven_ids.json`) rồi đọc tiếng Việt bằng `eleven_v3` | `ELEVENLABS_API_KEY` (trả phí theo ký tự) |
| `--tts vc` | edge-tts đọc tiếng Việt (đúng thanh điệu) → Seed-VC đổi âm sắc sang giọng người gốc | GPU, `git clone https://github.com/Plachtaa/seed-vc` + `pip install -r seed-vc/requirements.txt`, đặt `SEEDVC_DIR` |
| `--tts clone` | VieNeu-TTS clone trực tiếp | `pip install vieneu` |

```bash
export ELEVENLABS_API_KEY=...
python douyin_dub.py video.mp4 --out job1 --tts eleven --burn-subs
# hoặc
export SEEDVC_DIR=./seed-vc
python douyin_dub.py video.mp4 --out job1 --tts vc --burn-subs
```
Seed-VC chạy với `--f0-condition True --auto-f0-adjust True`: giữ đường cao độ của câu tiếng Việt (không sai dấu),
chỉ đưa về tầm giọng người gốc.

`--tts edge` / `--tts piper` không clone được, nhưng vẫn gán mỗi người một giọng / độ cao giọng khác nhau.

## Ngữ điệu (prosody)
Bước `prosody` đo từng câu gốc so với mức bình thường của chính người nói: nhanh/chậm, to/nhỏ, cao/trầm,
và cảm xúc (SenseVoice: HAPPY/ANGRY/SAD…). Bước dịch dùng cảm xúc để chọn từ + dấu câu,
bước TTS chỉnh tốc độ / cao độ / âm lượng theo đó. Chỉ chuyển đặc trưng tổng thể, không chép đường cao độ
(tiếng Trung và tiếng Việt đều có thanh điệu, chép sẽ sai dấu). Cần: `pip install praat-parselmouth`.

## So sánh giọng đọc (clone giọng)
```bash
pip install git+https://github.com/tronghieuit/v-tts.git    # V-TTS
pip install vieneu                                           # VieNeu-TTS
export ELEVENLABS_API_KEY=...                                # tuỳ chọn
python compare_voices.py job1 --n 8
```
Ra `job1/compare/nghe_thu.wav` (mỗi câu: gốc → giọng phẳng → prosody → V-TTS → VieNeu) và `index.html`.

## Tuỳ chọn
| Option | Ý nghĩa |
|---|---|
| `--orig-voice-vol 0.12` | Giữ giọng Trung rất nhỏ kiểu thuyết minh. `0` = bỏ hẳn (lồng tiếng) |
| `--burn-subs` | In cứng phụ đề Việt vào video |
| `--glossary g.json` | Bảng tên riêng/xưng hô bạn tự nhập: `{"师父": "sư phụ"}`. Luôn ưu tiên hơn bảng AI tự trích |
| `--rebuild` | Làm lại phụ đề + TTS + mix + render sau khi sửa tay `segments.vi.json` |
| `--no-review` | Bỏ lượt soát bản dịch (rẻ hơn, chất lượng kém hơn) |
| `LLM_MODEL` (env) | Đổi model dịch |

## Chạy trên Google Colab (GPU free)
Runtime → Change runtime type → T4 GPU, rồi:
```
!apt -qq install -y ffmpeg
!pip -q install -r requirements.txt
import os; os.environ["ANTHROPIC_API_KEY"] = "sk-ant-..."
!python douyin_dub.py video.mp4 --out jobs/test01 --burn-subs
```

## File trong thư mục job
```
input.mp4 → audio/vocals.wav, no_vocals.wav → hardsub.json → segments.zh.json → terms.json → segments.vi.json
→ vi.srt → tts/*.wav + manifest.json → audio/final.wav → output.mp4
```

## Thông báo Telegram

Cài đặt → Thông báo Telegram:
1. Nhắn `@BotFather` lệnh `/newbot`, copy token.
2. Dán token, bấm **Kết nối**.
3. Mở bot, bấm **Start**, bấm **Kết nối** lần nữa (app tự lấy chat_id), rồi **Gửi thử**.

Xong/lỗi đều có tin nhắn; video ≤ 50MB được gửi kèm.
Mạng VNPT/Viettel đang chặn Telegram: bật VPN cho cả máy, hoặc điền proxy (`socks5://...` / `http://...`).

### Điều khiển qua Telegram

Kết nối xong (mục trên) là nhắn bot được luôn, chỉ đúng tài khoản đã bấm Start mới ra lệnh được:

| Gửi | Bot làm gì |
|---|---|
| Link Douyin/Bilibili/YouTube | Tạo dự án, hỏi: **Làm tất cả** / **Dịch xong thì dừng để xem** / **Làm tới bước…** |
| Video (≤ 20MB) | Như trên. Video lớn hơn thì gửi link hoặc thả vào giao diện web |
| `/ds` | 10 dự án gần nhất |
| `/xem 2` | Tình trạng dự án số 2, kèm nút Chạy tiếp / Chọn bước / Gửi video |
| `/tiep 2` | Chạy tiếp phần còn dở |
| `/buoc 2 dich doc xuat` | Chạy đúng các bước này (`doc-xuat` = từ Đọc tới Xuất, `all` = tất cả) |
| `/buoc 2` | Bàn phím tick chọn bước |
| `/sua 2 5 lời mới` | Sửa câu 5 của dự án 2 |
| `/lamlai 2` | Làm lại giọng + video sau khi sửa lời (không dịch lại) |
| `/dung 2`, `/video 2` | Dừng / gửi lại video |

Bỏ số dự án = dự án mới nhất. Tên bước: `lay tach phude nghe ngudieu giong thuatngu dich doc dongbo srt tron xuat`.
Dự án mới tạo từ Telegram dùng lại tuỳ chọn (giọng, thuyết minh/lồng tiếng…) của dự án gần nhất.
App phải đang mở trên máy thì bot mới trả lời.

### Chia việc cho 2 AI + duyệt trước khi đăng

- **AI chính** (Claude Pro qua Claude Code): bảng tên riêng, dịch, soát, đồng bộ.
- **AI phụ** (ChatGPT Go qua Codex CLI): viết tiêu đề, mô tả, hashtag (bước `[9]`). Cài ở Thành phần → Codex CLI,
  rồi mở PowerShell gõ `codex login` một lần. AI phụ lỗi/hết hạn mức thì tự chuyển sang AI chính.
- Video xong → **chờ duyệt**: bot gửi video + 3 tiêu đề + mô tả, nút ✅ Duyệt / 🗑 Bỏ / chọn tiêu đề / AI viết lại.
  Sửa tay: `/tieude`, `/mota`. Danh sách chờ: `/cho`. Trên web có nút **Duyệt đăng**.
- **Chưa duyệt thì không bao giờ đăng** (`publish.py` kiểm tra `review == "approved"`). Hiện duyệt xong video được
  đóng gói vào `publish_queue/<ngày>_<dự án>/` (video, tiêu đề + mô tả, phụ đề); đăng tự động lên nền tảng sẽ thêm sau.

### Tuỳ chỉnh prompt AI

- Trang **Prompt AI** (thanh bên trái): sửa từng prompt (dịch, soát, bảng tên riêng, sửa đồng bộ, tiêu đề…),
  bấm biến `{{style}}`, `{{terms}}`, `{{items}}`… để chèn, **Xem trước** prompt thật với dữ liệu 1 dự án trước khi lưu.
- **Áp dụng cho**: Mọi dự án (lưu ở `prompts_custom/`) hoặc chỉ 1 dự án (lưu ở `jobs/<id>/prompts/`).
  Mặc định nằm ở `prompts/` (đừng sửa trực tiếp, cập nhật app sẽ ghi đè). Nút **Khôi phục mặc định** để quay lại.
- Phần bắt AI trả JSON được app tự thêm vào cuối → sửa prompt thoải mái không làm hỏng việc đọc kết quả.
- **Văn phong** (Tự nhiên, Thuyết minh phim, Hài hước GenZ, Kiếm hiệp, Review, Thiếu nhi + tự thêm) và
  **Ghi chú cho AI** chọn khi thêm video. Trên Telegram: gõ kèm link, vd `link hài hước genz, mèo xưng tui`.

### Mọi thứ nằm trong thư mục app (không dùng ổ C)

| Thứ | Ở đâu |
|---|---|
| Python, thư viện | `.venv`, `cache\uv`, `cache\python` |
| Model AI | `cache\modelscope`, `cache\huggingface`, `cache\torch`, `cache\ollama` |
| **File tạm** | `cache\tmp` (tự dọn file cũ hơn 1 ngày khi mở app) |
| ffmpeg, uv, Ollama | `tools\ffmpeg`, `tools\uv`, `tools\ollama` |

Vẫn ở ổ C (cài chung cho cả máy): Claude Code, Node.js, Codex CLI.
Máy đã cài bản cũ (ffmpeg/uv/Ollama trên ổ C, file tạm đầy ổ C): tắt app rồi chạy **`DonDepOC.bat`**.

Seed-VC (đổi giọng) lỗi / thiếu thư viện (`fbgemm.dll`, `No module named ...`, lỗi CUDA/nvrtc với card RTX 50xx): chạy **`SuaSeedVC.bat`**. Nó cài đủ mọi thứ, tự cài bù module thiếu, rồi chạy thử đổi giọng thật; chạy lại bao nhiêu lần cũng được. Log: `cache/sua_seedvc.log`.
App kiểm tra dung lượng trống trước mỗi video và báo ở thanh bên trái khi ổ còn dưới 5 GB.
