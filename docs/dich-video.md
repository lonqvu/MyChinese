# Dịch video: các bước, sửa tay, tuỳ chọn

← [README](../README.md)

## Dùng bằng dòng lệnh
```bat
DouyinDub.bat dub video.mp4 --burn-subs --tts vc
```
Kết quả ở `jobs\<tên video>\`. Các ví dụ `dub ...` bên dưới chạy như vậy (Linux: `bash douyin.sh dub ...`).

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

## Tuỳ chỉnh prompt AI

- Trang **Prompt AI** (thanh bên trái): sửa từng prompt (dịch, soát, bảng tên riêng, sửa đồng bộ, tiêu đề…),
  bấm biến `{{style}}`, `{{terms}}`, `{{items}}`… để chèn, **Xem trước** prompt thật với dữ liệu 1 dự án trước khi lưu.
- **Áp dụng cho**: Mọi dự án (lưu ở `prompts_custom/`) hoặc chỉ 1 dự án (lưu ở `jobs/<id>/prompts/`).
  Mặc định nằm ở `prompts/` (đừng sửa trực tiếp, cập nhật app sẽ ghi đè). Nút **Khôi phục mặc định** để quay lại.
- Phần bắt AI trả JSON được app tự thêm vào cuối → sửa prompt thoải mái không làm hỏng việc đọc kết quả.
- **Văn phong** (Tự nhiên, Thuyết minh phim, Hài hước GenZ, Kiếm hiệp, Review, Thiếu nhi + tự thêm) và
  **Ghi chú cho AI** chọn khi thêm video. Trên Telegram: gõ kèm link, vd `link hài hước genz, mèo xưng tui`.

## Tuỳ chọn
| Option | Ý nghĩa |
|---|---|
| `--orig-voice-vol 0.12` | Giữ giọng Trung rất nhỏ kiểu thuyết minh. `0` = bỏ hẳn (lồng tiếng) |
| `--burn-subs` | In cứng phụ đề Việt vào video |
| `--glossary g.json` | Bảng tên riêng/xưng hô bạn tự nhập: `{"师父": "sư phụ"}`. Luôn ưu tiên hơn bảng AI tự trích |
| `--rebuild` | Làm lại phụ đề + TTS + mix + render sau khi sửa tay `segments.vi.json` |
| `--no-review` | Bỏ lượt soát bản dịch (rẻ hơn, chất lượng kém hơn) |
| `LLM_MODEL` (env) | Đổi model dịch |

## File trong thư mục job
```
input.mp4 → audio/vocals.wav, no_vocals.wav → hardsub.json → segments.zh.json → terms.json → segments.vi.json
→ vi.srt → tts/*.wav + manifest.json → audio/final.wav → output.mp4
```

## Chất lượng âm thanh / hình ảnh
- Câu đọc được **cắt lặng đầu/cuối** trước khi khớp thời gian → giọng vào đúng lúc, ít phải đọc nhanh (tối đa `MAX_SPEEDUP`, mặc định 1.25x).
- Mọi câu đưa về **cùng mức to**, có fade 2 đầu, nén đỉnh mềm → không câu to câu nhỏ, không rè.
- **Nhạc nền tự nhỏ khi có lời** (`DUCK_RATIO`), chuẩn hoá độ to 2 lượt về `MIX_LUFS` (-14).
- Lồng tiếng trên GPU tách giọng bằng `htdemucs_ft` (ít tiếng Trung lọt vào nhạc nền). Tải trước: menu 8.
- Xuất video `VIDEO_QUALITY=high` (x264 CRF 18 / NVENC CQ 19), yuv420p, faststart; phụ đề font Be Vietnam Pro.
- Đặt các biến trên trong `.env` để chỉnh lại (xem `.env.example`).
