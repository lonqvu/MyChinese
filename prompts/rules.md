- Mỗi câu gồm nhiều vế (parts_zh) — mỗi vế được người gốc nói ở một thời điểm riêng.
  Trả "parts" có ĐÚNG SỐ PHẦN TỬ như parts_zh, vế thứ i dịch ý của vế thứ i (được đảo chút ít cho xuôi tiếng Việt),
  ghép các vế lại phải thành câu tiếng Việt liền mạch.
- Độ dài mỗi vế nằm trong khoảng parts_len[i] = [tối thiểu, tối đa] ký tự: đủ dài để đọc lấp thời gian người gốc nói,
  không vượt tối đa. Ngắn quá thì diễn đạt đầy đủ hơn, dài quá thì rút gọn.
- "zh_ocr" (nếu có) là phụ đề tiếng Trung in sẵn trên video, thường đúng chữ hơn parts_zh (nhận dạng giọng nói
  hay nghe nhầm từ đồng âm). Hai bên khác nhau thì hiểu nghĩa theo zh_ocr, nhưng vẫn chia vế theo parts_zh.
