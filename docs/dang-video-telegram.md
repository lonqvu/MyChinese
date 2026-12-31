# Duyệt, đăng video, hồ sơ kênh, Telegram

← [README](../README.md)

## AI dịch (ChatGPT) + duyệt trước khi đăng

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

## Khung bao quanh video khi Duyệt
Cài đặt → **Video đã duyệt** → **Khung video (ảnh PNG)**: dán đường dẫn ảnh PNG có **vùng trong suốt** ở chỗ đặt video
(vd khung 1080×1920 tự thiết kế), bấm **Kiểm tra khung** để xem app đặt video vào đâu, rồi **Lưu cài đặt**. Từ đó mỗi lần
bấm **Duyệt**, app ghép video vào khung (chạy nền 1-3 phút) rồi mới để video vào thư mục đăng. Thư mục và file video đặt tên theo lúc duyệt, vd `Video_29-12-2026_14-05-33`
(lưu lại / ghép lại khung thì dùng lại tên cũ).
Trang dự án và danh sách hiện tiến trình (`⏳ Đang ghép khung 45%` → `✓ Đã ghép khung và lưu xong`); Telegram nhắn khi
xong hoặc lỗi. Máy tắt / app tắt giữa chừng: mở lại app là tự ghép lại (video trong Drive chỉ xuất hiện khi đã chép
xong, không có file dở). Google Drive chưa mở lúc khởi động → hiện "Chờ Google Drive", lần mở app sau làm tiếp. Video khác tỷ lệ
chỗ trống thì phần dư lấp bằng chính video làm mờ. Để trống = không khung (`FRAME_IMAGE` trong `.env`).

Khung có in sẵn **chữ tiêu đề mẫu** phía trên chỗ đặt video: app tự dò chữ đó, xoá đi rồi viết **tiêu đề của từng video**
vào đúng chỗ (giữ màu từng dòng — vd dòng 1 trắng, dòng 2 vàng — căn giữa, tự co chữ / xuống dòng cho vừa). Chữ phía dưới
video (vd "TẬP 01") và chữ nhỏ giữ nguyên. Tắt: **Tiêu đề in trên khung** → Giữ nguyên (`FRAME_TITLE=0`).

## Hồ sơ cấu hình (mỗi kênh đăng 1 bộ tuỳ chọn)

Mở bảng **Dịch video**, chọn tuỳ chọn (meme / thường, lồng tiếng / thuyết minh / chỉ phụ đề, giọng, văn phong, ghi chú AI)
→ **Lưu thành hồ sơ…** (vd `TikTok A`). Dùng:
- web: chọn hồ sơ ở đầu bảng Dịch video;
- Telegram: `link @TikTok A` (gõ thêm chữ khác vẫn áp thêm), `/hoso` xem danh sách;
- theo dõi kênh Douyin: Cài đặt → Theo dõi kênh → chọn hồ sơ cho từng kênh, hoặc `/theodoi link-kênh @TikTok A`.

Tin chờ duyệt ghi rõ **Đăng lên: TikTok A**; video đã duyệt nằm trong `publish_queue/TikTok A/`.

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
