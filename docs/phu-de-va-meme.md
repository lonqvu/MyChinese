# Phụ đề Trung in sẵn và video meme

← [README](../README.md)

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

### Không dịch thiếu, không thêm thừa chữ
Lời lấy từ phụ đề in sẵn đi qua 4 lớp:

| Lớp | Làm gì | Tắt bằng |
|---|---|---|
| 1. Sửa chữ Trung | **Chữ trên hình là chính, lời nghe được chỉ để so.** Mẩu 1 chữ bị tách (多少 / 个) ghép lại; chữ đọc nhầm hiển nhiên thành cụm vô nghĩa (也不兴定 → 也不一定, không cần lời nghe được) hoặc dòng khác hẳn nghĩa lời nghe được (我送入 → 我送人) thì AI thay đúng chữ sai, không bổ sung / viết lại câu. Câu đã sửa hiện chữ cũ bên cạnh: *(trên hình: ~~…~~)* | `ZH_FIX=0` |
| 2. Soát bản dịch | Câu thiếu số, quá ngắn so với câu gốc, hoặc có tên Hán Việt lạ không có trong bộ quy ước → AI dịch lại; vẫn sai → nhãn **Bản dịch cần xem** | `TRANSLATE_CHECK=0` |
| 3. Bỏ chữ thừa | Chữ nhỏ + lệch khỏi giữa, logo kênh cuối video, dòng chữ lặp lại nhiều lần mà không ai nói | — |
| 4. Chữ đã bỏ | Mọi dòng bị bỏ liệt kê cuối tab Lời thoại, kèm lý do. Bỏ nhầm → **Thêm lại**, rồi gõ bản dịch hoặc bấm **Làm lại video** để AI dịch | — |

Phần so với lời nghe được của lớp 1 và việc bỏ chữ lặp cần app nghe giọng (`SCREEN_VOICES=1`, mặc định bật).

Video lồng tiếng / thuyết minh (lời lấy theo giọng nói để khớp thời gian): phụ đề trên hình vẫn là bản chính để dịch,
lời nghe được chỉ dùng để chia vế. Tab Lời thoại hiện phụ đề trên hình, kèm *(nghe được: …)* để so.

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
