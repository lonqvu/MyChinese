# Giọng đọc: VieNeu, clone giọng, ngữ điệu

← [README](../README.md)

## Giọng đọc: VieNeu thay Edge
**VieNeu-TTS v3 Turbo** bật sẵn: lần mở app đầu tiên tự cài thư viện và tải model (~600MB, 1 lần). Video mới mặc định
đọc bằng giọng có sẵn của VieNeu (nam/nữ luân phiên theo người nói), chạy trên máy: không cần mạng, không bị Microsoft
chặn (lỗi `ConnectionClosedBeforeAudio`). Gõ `giọng gốc` sau link = Seed-VC, `clone` = VieNeu bắt chước giọng gốc.
Tắt VieNeu: menu **5**.
25 giọng VieNeu (Bắc / Trung / Nam) có trong **Thư viện giọng** để nghe thử và chọn cho từng người.
Chưa bật VieNeu hoặc VieNeu lỗi → tự dùng Edge như cũ. Chỉnh trong `.env`: `TTS_BASE`, `VIENEU_VOICES`, `VIENEU_BACKEND`.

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
