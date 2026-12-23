"""Các bước xử lý 1 video: tiếng Trung → lồng tiếng / thuyết minh / phụ đề tiếng Việt.

Chạy:  python -m douyin_dub.pipeline <file mp4 hoặc link> --out jobs/<tên> [--burn-subs] [--subs-only] [--meme] ...
(app đặt sẵn PYTHONPATH=src; tự chạy tay thì thêm PYTHONPATH=src). Xem tham số: --help.

Các bước, theo thứ tự (mỗi bước ghi file vào thư mục dự án; chạy lại thì bỏ qua bước đã có kết quả,
--force để chạy lại):
  [1]  ingest.py          lấy video (file mp4, hoặc tải từ link)
  [2]  separate.py        tách giọng / nhạc nền (Demucs)
  [2b] screen/detect.py   dò chữ Trung in trên hình: dải phụ đề, chữ meme / nhãn
  [3]  asr.py             nhận dạng lời nói tiếng Trung + mốc thời gian + người nói (FunASR)
  [3e] screen/source.py   chọn nguồn lời: giọng nói, hoặc chữ trên hình (screen/lines.py đọc từng dòng)
  [3c] prosody.py         ngữ điệu, cảm xúc của người gốc
       voices.py          giọng mẫu từng người (để clone / đổi giọng)
  [3b] terms.py           AI đọc cả bài: tóm tắt, tên riêng, nhân vật, xưng hô (hanviet.py sửa âm Hán Việt)
  [4]  translate.py       dịch 2 lượt theo từng vế → soát → rút gọn
  [6]  tts.py             lồng tiếng (elevenlabs.py, seedvc.py: clone / đổi giọng)
  [6b] sync.py            AI sửa câu cho khớp thời gian
  [5]  subtitle.py        phụ đề vi.srt / vi.ass (overlay.py: chữ Việt in đè, che chữ Trung)
  [7]  mix.py             trộn nhạc nền + giọng Việt (+ giọng gốc nhỏ)
  [8]  render.py          xuất output.mp4
  [9]  package.py         tiêu đề, mô tả, hashtag

Dùng chung: config.py (cài đặt .env + chế độ lần chạy), cli.py (tham số, thứ tự, chạy song song),
mode.py, segments.py, speakers.py, util.py; gọi AI ở douyin_dub.ai.llm.
"""
