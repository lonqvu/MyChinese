# douyin_dub — Video tiếng Trung → thuyết minh / lồng tiếng Việt (chạy local, GPU)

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

## Cấu trúc thư mục
```
DouyinDub.bat / douyin.sh   menu duy nhất
src/douyin_dub/             code chạy — xem phần "Code" bên dưới
tests/                      bài thử tự động (pytest)
setup/manager.py            MỌI việc cài đặt: ensure, install, seedvc, vieneu, ytdlp, check, models, clean
setup/lock/                 danh sách thư viện đã khoá phiên bản (*.in = yêu cầu, *-windows/linux.txt = bản khoá)
setup/bootstrap.ps1         tải uv + ffmpeg lần đầu
web/ prompts/ extras/       giao diện, prompt mặc định, script phụ (so sánh giọng)
.venv/ seed-vc/ cache/ tools/ jobs/   tạo ra khi chạy, không có trong git
```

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

## Dùng bằng dòng lệnh
```bat
DouyinDub.bat dub video.mp4 --burn-subs --tts vc
```
Kết quả ở `jobs\<tên video>\`. Các ví dụ `dub ...` bên dưới chạy như vậy (Linux: `bash douyin.sh dub ...`).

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

## Giọng đọc: VieNeu thay Edge
**VieNeu-TTS v3 Turbo** bật sẵn: lần mở app đầu tiên tự cài thư viện và tải model (~600MB, 1 lần). Video mới mặc định
đọc bằng giọng có sẵn của VieNeu (nam/nữ luân phiên theo người nói), chạy trên máy: không cần mạng, không bị Microsoft
chặn (lỗi `ConnectionClosedBeforeAudio`). Gõ `giọng gốc` sau link = Seed-VC, `clone` = VieNeu bắt chước giọng gốc.
Tắt VieNeu: menu **5**.
25 giọng VieNeu (Bắc / Trung / Nam) có trong **Thư viện giọng** để nghe thử và chọn cho từng người.
Chưa bật VieNeu hoặc VieNeu lỗi → tự dùng Edge như cũ. Chỉnh trong `.env`: `TTS_BASE`, `VIENEU_VOICES`, `VIENEU_BACKEND`.

## Chất lượng âm thanh / hình ảnh
- Câu đọc được **cắt lặng đầu/cuối** trước khi khớp thời gian → giọng vào đúng lúc, ít phải đọc nhanh (tối đa `MAX_SPEEDUP`, mặc định 1.25x).
- Mọi câu đưa về **cùng mức to**, có fade 2 đầu, nén đỉnh mềm → không câu to câu nhỏ, không rè.
- **Nhạc nền tự nhỏ khi có lời** (`DUCK_RATIO`), chuẩn hoá độ to 2 lượt về `MIX_LUFS` (-14).
- Lồng tiếng trên GPU tách giọng bằng `htdemucs_ft` (ít tiếng Trung lọt vào nhạc nền). Tải trước: menu 8.
- Xuất video `VIDEO_QUALITY=high` (x264 CRF 18 / NVENC CQ 19), yuv420p, faststart; phụ đề font Be Vietnam Pro.
- Đặt các biến trên trong `.env` để chỉnh lại (xem `.env.example`).

## Lỗi hay gặp
| Lỗi | Cách sửa |
|---|---|
| Kiểm tra máy báo GPU ❌ | Menu 3 → chọn đúng bản CUDA (card cũ GTX 10xx: 12.6). Cập nhật driver NVIDIA |
| `CUDA out of memory` | Đóng app dùng GPU (game, trình duyệt có tăng tốc), hoặc `DEVICE=cpu` cho lần chạy đó |
| Burn phụ đề lỗi `No such filter: subtitles` | ffmpeg thiếu libass → `winget install Gyan.FFmpeg` |
| Seed-VC lỗi (`fbgemm.dll`, `No module named`, lỗi CUDA) | Menu 4: cài đủ, tự bù module thiếu, chạy thử thật. Log: `cache/install.log` |
| Cài lỗi do mạng / không tải được model | Bật VPN rồi chạy lại menu đó; phần đã cài không phải tải lại |
| Tải Douyin lỗi | Thêm `--cookies-from-browser chrome`, hoặc tải video về tay rồi đưa file mp4 |

## Quy trình sửa tay (khuyên dùng)
```bash
# 1. Chạy tới bước trích thuật ngữ
dub video.mp4 --out job1 --only ingest
dub video.mp4 --out job1 --only separate
dub video.mp4 --out job1 --only asr
dub video.mp4 --out job1 --only terms
# 2. Mở job1/terms.json, sửa tên riêng / xưng hô cho đúng ý
# 3. Dịch (2 lượt: dịch nháp → soát lại)
dub video.mp4 --out job1 --only translate
# 4. Xem job1/segments.vi.json, sửa tay ở "vi_parts" (từng vế, giữ nguyên số vế)
#    hoặc sửa cả câu ở "vi" (khi đó câu đó đọc 1 lần, không căn theo vế)
# 5. Ra video
dub video.mp4 --out job1 --burn-subs
# 6. Sửa thêm câu nào trong segments.vi.json → build lại phần audio + video, không dịch lại
dub video.mp4 --out job1 --burn-subs --rebuild
```
Sửa `terms.json` sau khi đã dịch thì chạy `--only translate --force` rồi `--rebuild`.

### Xưng hô theo nhân vật
Trước khi dịch, AI đọc cả bài và chốt **bộ quy ước** (`sheet.json`): ai là ai, xưng hô cố định cho từng cặp người nói.
App tự làm 3 lớp để xưng hô đúng mà không phải sửa tay:
1. **Nghe giọng**: luôn tách giọng người nói (`vspk`), kể cả khi chọn *1 người nói* (giọng đọc vẫn 1 người) hoặc
   lời lấy từ *chữ trên video* (app vẫn nghe tiếng để biết dòng chữ nào của giọng nào, `asr_voices.json`;
   tắt bằng `SCREEN_VOICES=0` cho nhanh hơn).
2. **Chốt vai**: video có từ 2 giọng, AI thêm 1 lượt (prompt `roles`) đọc kịch bản kèm nhãn giọng A/B…, đặt tên nhân vật
   ("Sếp", "Nhân viên"...), chốt **người nói và người nghe của từng câu**, rồi dịch từng câu theo đúng cặp xưng hô đó.
3. **Soát sau khi dịch**: câu nào dùng đại từ lệch quy ước của cặp who → to (vd nhân viên nói với sếp mà xưng "tao")
   được gửi AI sửa lại (prompt `fix_address`), chỉ sửa xưng hô, giữ nguyên số đoạn.

Trên web: trang dự án → tab **Xưng hô** — sửa mô tả nhân vật, xưng hô từng cặp (ô trống = AI tự chọn), đổi người nói /
người nghe từng câu nếu AI đoán sai, rồi **Lưu và dịch lại**. Dự án làm từ bản cũ có nút **AI đoán ai nói câu nào**.

### Khung bao quanh video khi Duyệt
Cài đặt → **Video đã duyệt** → **Khung video (ảnh PNG)**: dán đường dẫn ảnh PNG có **vùng trong suốt** ở chỗ đặt video
(vd khung 1080×1920 tự thiết kế), bấm **Kiểm tra khung** để xem app đặt video vào đâu, rồi **Lưu cài đặt**. Từ đó mỗi lần
bấm **Duyệt**, app ghép video vào khung (chạy nền 1-3 phút) rồi mới để `video.mp4` vào thư mục đăng. Video khác tỷ lệ
chỗ trống thì phần dư lấp bằng chính video làm mờ. Để trống = không khung (`FRAME_IMAGE` trong `.env`).

Khung có in sẵn **chữ tiêu đề mẫu** phía trên chỗ đặt video: app tự dò chữ đó, xoá đi rồi viết **tiêu đề của từng video**
vào đúng chỗ (giữ màu từng dòng — vd dòng 1 trắng, dòng 2 vàng — căn giữa, tự co chữ / xuống dòng cho vừa). Chữ phía dưới
video (vd "TẬP 01") và chữ nhỏ giữ nguyên. Tắt: **Tiêu đề in trên khung** → Giữ nguyên (`FRAME_TITLE=0`).

## Phụ đề Trung in cứng
### Phụ đề in sẵn: đọc nhanh, dịch đúng
- **Đọc chữ nhanh**: chỉ đọc lại khi nét chữ trong dải phụ đề đổi (nền video chạy cũng không sao), không phóng to ảnh
  dải chữ. Tắt bỏ khung bằng `OCR_SKIP_SAME=0`. Mỗi hàng chữ được đọc lại nguyên hàng nên không rơi chữ cuối (了).
- **Câu bị cắt nhiều dòng**: mỗi dòng phụ đề dịch riêng, AI được dặn đọc dòng trước / sau để hiểu trọn câu.
  Có thể bật ghép các dòng liền nhau cùng giọng thành 1 câu (`SCREEN_GROUP=3`), nhưng mặc định tắt vì máy nhận giọng
  hay gộp nhiều người thành 1 giọng.
- **Tên riêng đúng Hán Việt**: tên AI phiên âm sai (土总 → "sếp Tô") được sửa theo âm Hán Việt thật của chữ (→ "sếp Thổ"),
  áp cho cả bảng nhân vật và bản dịch. Dữ liệu ở `src/douyin_dub/data/hanviet.json` (nguồn: `src/douyin_dub/data/HANVIET_SOURCES.md`).
- 您 không dịch thành "bạn"; truyện "hệ thống" giữ cách gọi "ký chủ" suốt video.
- Chọn **meme** nhưng video thật ra là phim có phụ đề (đa số chữ nằm ở 1 dải cố định) → app vẫn chốt nhân vật và
  xưng hô từng câu. Phim có phụ đề nên chọn **Chỉ phụ đề** kiểu thường để có thêm nhận giọng.

**Chỉ phụ đề + video có phụ đề Trung in sẵn**: lời và mốc thời gian lấy theo đúng từng dòng chữ Trung (đọc 4 khung/giây),
nên chữ Việt hiện / tắt cùng lúc chữ gốc, không sót câu nào máy nghe nhầm hay bỏ qua. Độ dài câu tính theo tốc độ đọc chữ
(`SUB_READ_CPS`, mặc định 20 ký tự/giây), chỉ rút gọn câu quá dài. Muốn theo giọng nói như cũ: `SUBS_FOLLOW_SCREEN=0`.

Bước `hardsub` tự dò bằng OCR (1 frame/giây). Nếu video có phụ đề Trung in sẵn thì khi `--burn-subs`
sẽ làm mờ dải đó và đặt phụ đề Việt vào đúng chỗ. Không có thì tự bỏ qua. Kết quả ở `hardsub.json`
(sửa tay được nếu muốn chỉnh vùng che, hoặc ghi `{}` để tắt).

## Video meme / toàn chữ

Chọn **Video meme / toàn chữ** khi dịch (hoặc gõ `meme` kèm link trên Telegram). App đọc chữ Trung ở mọi chỗ trên hình
(4 khung/giây, `MEME_FPS`), dịch theo kiểu meme, làm mờ chữ Trung và in chữ Việt đè **đúng chỗ**:
- chữ chạy trên hình → vùng mờ và chữ Việt chạy theo cùng quỹ đạo;
- chữ nhỏ trên đồ vật (vd 保险 trên tờ giấy) chỉ in, không đọc;
- mặc định chỉ phụ đề (giữ nhạc gốc), muốn có giọng đọc thì chọn kiểu âm thanh khác;
- che chữ Trung bằng **ô nền trắng bó sát** (nới vừa đủ nếu câu Việt dài hơn), chữ Việt **đen**; muốn làm mờ như cũ:
  Cài đặt → Phụ đề → **Che chữ Trung trong video meme** → Làm mờ (`MEME_COVER=blur`);
- chữ 1 ký tự (vd 我) cũng được dịch nếu đứng yên trên hình ≥ 3 khung đọc liên tiếp.

Mọi video (meme hay thường): chữ Việt lấy **màu chữ + màu viền của chữ Trung gốc** (vd chữ đen viền vàng → chữ Việt
đen viền vàng). Tắt bằng `SUB_MATCH_STYLE=0`.

## Hồ sơ cấu hình (mỗi kênh đăng 1 bộ tuỳ chọn)

Mở bảng **Dịch video**, chọn tuỳ chọn (meme / thường, lồng tiếng / thuyết minh / chỉ phụ đề, giọng, văn phong, ghi chú AI)
→ **Lưu thành hồ sơ…** (vd `TikTok A`). Dùng:
- web: chọn hồ sơ ở đầu bảng Dịch video;
- Telegram: `link @TikTok A` (gõ thêm chữ khác vẫn áp thêm), `/hoso` xem danh sách;
- theo dõi kênh Douyin: Cài đặt → Theo dõi kênh → chọn hồ sơ cho từng kênh, hoặc `/theodoi link-kênh @TikTok A`.

Tin chờ duyệt ghi rõ **Đăng lên: TikTok A**; video đã duyệt nằm trong `publish_queue/TikTok A/`.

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
dub video.mp4 --out job1 --only voices     # rồi NGHE voices/spk*.wav
dub video.mp4 --out job1 --tts clone --burn-subs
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
| `--tts vc` | edge-tts đọc tiếng Việt (đúng thanh điệu) → Seed-VC đổi âm sắc sang giọng người gốc | GPU, menu 4 |
| `--tts clone` | VieNeu-TTS clone trực tiếp | menu 5 |

```bash
export ELEVENLABS_API_KEY=...
dub video.mp4 --out job1 --tts eleven --burn-subs
# hoặc
dub video.mp4 --out job1 --tts vc --burn-subs
```
Seed-VC chạy với `--f0-condition True --auto-f0-adjust True`: giữ đường cao độ của câu tiếng Việt (không sai dấu),
chỉ đưa về tầm giọng người gốc.

`--tts edge` / `--tts piper` không clone được, nhưng vẫn gán mỗi người một giọng / độ cao giọng khác nhau.

## Ngữ điệu (prosody)
Bước `prosody` đo từng câu gốc so với mức bình thường của chính người nói: nhanh/chậm, to/nhỏ, cao/trầm,
và cảm xúc (SenseVoice: HAPPY/ANGRY/SAD…). Bước dịch dùng cảm xúc để chọn từ + dấu câu,
bước TTS chỉnh tốc độ / cao độ / âm lượng theo đó. Chỉ chuyển đặc trưng tổng thể, không chép đường cao độ
(tiếng Trung và tiếng Việt đều có thanh điệu, chép sẽ sai dấu).

## So sánh giọng đọc (clone giọng)
```bash
# VieNeu: menu 5. ElevenLabs (tuỳ chọn): đặt ELEVENLABS_API_KEY trong .env
.venv\Scripts\python.exe extras\compare_voices.py jobs\job1 --n 8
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
!pip -q install -r setup/lock/app-linux.txt
import os; os.environ["ANTHROPIC_API_KEY"] = "sk-ant-..."
!PYTHONPATH=src python -m douyin_dub.pipeline video.mp4 --out jobs/test01 --burn-subs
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

### AI dịch (ChatGPT) + duyệt trước khi đăng

- **Mặc định mọi việc AI dùng ChatGPT** (gói Go/Plus qua Codex CLI, không cần API key): bảng tên riêng, dịch, soát,
  đồng bộ, tiêu đề / mô tả / hashtag. Cài ở Thành phần → Codex CLI, rồi mở PowerShell gõ `codex login` một lần.
  Bản cũ được tự chuyển sang ChatGPT 1 lần khi mở app; muốn dùng lại Claude thì đổi ở Cài đặt (app giữ lựa chọn đó).
- ChatGPT hết hạn mức mà máy có Claude Code → câu đó tự chuyển sang Claude Code (`LLM_FALLBACK=0` để tắt).
- Vẫn có thể tách **AI phụ** riêng cho tiêu đề / mô tả (`LLM_LIGHT_PROVIDER`), để trống = dùng AI chính.
- Video xong → **chờ duyệt**: bot gửi video + 3 tiêu đề + mô tả, nút ✅ Duyệt / 🗑 Bỏ / chọn tiêu đề / AI viết lại.
  Sửa tay: `/tieude`, `/mota`. Danh sách chờ: `/cho`. Trên web có nút **Duyệt đăng**.
- **Chưa duyệt thì không bao giờ đăng** (`src/douyin_dub/publish.py` kiểm tra `review == "approved"`). Hiện duyệt xong video được
  đóng gói vào `publish_queue/<ngày>_<dự án>/` (video, tiêu đề + mô tả, phụ đề); đăng tự động lên nền tảng sẽ thêm sau.
- **Lấy video trên điện thoại qua Google Drive**: cài Google Drive cho máy tính (Drive for desktop), đăng nhập, rồi
  Cài đặt → **Video đã duyệt** → *Tìm Google Drive trên máy* → Lưu. Duyệt xong, video + tiêu đề/mô tả được chép vào
  thư mục đó (`PUBLISH_DIR`), Drive tự tải lên; mở app Google Drive trên điện thoại là có bản gốc để đăng.
  Drive chưa mở thì video vẫn để tạm trong `publish_queue/` và tin báo nói rõ.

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
Máy đã cài bản cũ (ffmpeg/uv/Ollama trên ổ C, file tạm đầy ổ C): tắt app, mở menu → **C**.

Seed-VC (đổi giọng) lỗi: menu **4**, chạy lại bao nhiêu lần cũng được.
App kiểm tra dung lượng trống trước mỗi video và báo ở thanh bên trái khi ổ còn dưới 5 GB.
