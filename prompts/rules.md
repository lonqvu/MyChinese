- Mỗi câu gồm nhiều vế (parts_zh) — mỗi vế được người gốc nói ở một thời điểm riêng, dài parts_sec[i] giây.
  Trả "parts" có ĐÚNG SỐ PHẦN TỬ như parts_zh, vế thứ i mang ý của vế thứ i (được đảo chút ít cho xuôi tiếng Việt),
  ghép các vế lại phải thành câu tiếng Việt liền mạch.
- Độ dài: "len" = [tối thiểu, tối đa] số ký tự của CẢ CÂU (tổng các vế) để đọc vừa thời gian người gốc nói.
  Chia chữ cho các vế gần theo tỉ lệ parts_sec, được lệch qua lại giữa các vế cho câu tự nhiên.
  Ưu tiên câu tự nhiên hơn khớp số ký tự tuyệt đối — đừng độn chữ vô nghĩa, đừng cắt cụt ý.
- "zh_ocr" (nếu có) là phụ đề tiếng Trung in sẵn trên video — LÀ BẢN CHÍNH để dịch. parts_zh (máy nghe giọng nói)
  chỉ để chia vế và so sánh: hay nghe nhầm từ đồng âm. Dịch theo nghĩa của zh_ocr (phần ứng với câu này; zh_ocr có
  thể gồm cả dòng phụ đề kề bên), chia vế theo parts_zh. Chỉ theo parts_zh khi zh_ocr vô nghĩa (máy đọc sai chữ).
- 您 là lối nói KÍNH TRỌNG: dịch là "ngài / anh / chị / ông / bà / quý khách" tuỳ vai người nghe, KHÔNG dịch là "bạn".
- Truyện có "hệ thống" (系统) nói chuyện với nhân vật chính (宿主): hệ thống tự xưng "hệ thống", gọi nhân vật chính là
  "ký chủ" và giữ đúng như vậy suốt video; thông báo của hệ thống viết gọn kiểu "Đã kích hoạt…", "Nhiệm vụ…".
