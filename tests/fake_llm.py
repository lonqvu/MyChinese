"""AI giả cho bài thử: giả làm máy chủ Ollama (POST /api/chat), trả lời cố định theo nội dung yêu cầu.

Chạy pipeline với LLM_PROVIDER=ollama, OLLAMA_URL=<địa chỉ máy chủ này> → không cần mạng hay AI thật,
và cùng một video luôn ra đúng cùng một bản dịch (để so kết quả trước / sau khi sửa code).
"""
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

VI = {"老板": "Ông chủ", "一块": "Một tệ", "保险": "Bảo hiểm"}


def _vi(zh: str) -> str:
    return VI.get(zh, "VI:" + zh)


def _items(prompt: str) -> list:
    """Mảng [{"id": ...}] trong yêu cầu (danh sách câu cần dịch / soát / rút gọn)."""
    i = prompt.find('[{"id"')
    if i < 0:
        return []
    try:
        val, _ = json.JSONDecoder().raw_decode(prompt, i)
        return val
    except ValueError:
        return []


def answer(prompt: str) -> str:
    if "TIÊU ĐỀ GỐC:" in prompt:
        return json.dumps({"title": "VI:" + prompt.split("TIÊU ĐỀ GỐC:", 1)[1].split("Chỉ trả về", 1)[0].strip()},
                          ensure_ascii=False)
    if '"titles"' in prompt:
        return json.dumps({"seo_title": "Phim ngắn: tiêu đề SEO thử #hashtag", "keywords": ["phim ngắn", "thử"],
                           "titles": ["Tiêu đề thử 1", "Tiêu đề thử 2", "Tiêu đề thử 3"],
                           "description": "Mô tả thử. Nguồn: video gốc tiếng Trung, đã dịch và thuyết minh tiếng Việt",
                           "hashtags": ["#thu", "#video"]}, ensure_ascii=False)
    if '"characters"' in prompt:
        ids = [int(x) for x in re.findall(r"^\[(\d+)\]", prompt, re.M)]
        return json.dumps({"characters": [{"name": "Khách", "who": "khách"}, {"name": "Chủ tiệm", "who": "chủ"}],
                           "lines": [{"id": i, "who": "Khách", "to": "Chủ tiệm"} for i in ids],
                           "address": [{"from": "Khách", "to": "Chủ tiệm", "self": "tôi", "other": "ông chủ"}]},
                          ensure_ascii=False)
    if '"terms"' in prompt:
        return json.dumps({"summary": "Khách mặc cả ở tiệm tạp hoá", "tone": "hài",
                           "terms": [{"zh": "老板", "vi": "ông chủ"}]}, ensure_ascii=False)
    out = []
    for it in _items(prompt):
        row = {"id": it["id"]}
        if "parts_zh" in it:
            row["parts"] = [_vi(z) for z in it["parts_zh"]]
        elif "parts" in it:
            row["parts"] = list(it["parts"])
        else:
            row["vi"] = _vi(it.get("zh", ""))
        out.append(row)
    return json.dumps(out, ensure_ascii=False)


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        reply = answer(body["messages"][-1]["content"])
        data = json.dumps({"message": {"role": "assistant", "content": reply}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def start() -> tuple[ThreadingHTTPServer, str]:
    """Bật AI giả ở 1 cổng trống, trả (máy chủ, URL)."""
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"
