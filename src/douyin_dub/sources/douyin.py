"""Tự tải video Douyin không qua yt-dlp (yt-dlp hay đòi cookie "fresh" của douyin.com).

Cách làm: link chia sẻ (v.douyin.com/xxx, douyin.com/video/ID, ...?modal_id=ID) → ID video
→ trang chia sẻ bản mobile iesdouyin.com/share/video/ID (có sẵn dữ liệu video trong window._ROUTER_DATA)
→ link file gốc (bản không logo nếu có) → tải về.

Cookie (không bắt buộc): file cookies.txt kiểu Netscape (xuất bằng extension "Get cookies.txt LOCALLY"),
hoặc chuỗi "a=1; b=2" copy từ DevTools — dùng cho cả cách này lẫn yt-dlp.
"""
from __future__ import annotations

import http.cookiejar
import json
import re
from pathlib import Path

import requests

UA_MOBILE = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1")
DOUYIN_HOST = re.compile(r"^https?://([\w-]+\.)*(douyin\.com|iesdouyin\.com|douyinvod\.com)(/|$)", re.I)
ID_PATTERNS = [r"/video/(\d{8,})", r"/note/(\d{8,})", r"/share/(?:video|note|slides)/(\d{8,})",
               r"[?&](?:modal_id|aweme_id|item_ids|vid)=(\d{8,})"]
TIMEOUT = 20


class FetchError(RuntimeError):
    pass


def is_douyin(url: str) -> bool:
    return bool(DOUYIN_HOST.match(url.strip()))


def find_url(text: str) -> str:
    """Người dùng hay dán cả đoạn chia sẻ ("7.43 复制打开抖音... https://v.douyin.com/xxx/ ...") → lấy riêng link."""
    m = re.search(r"https?://[^\s，,。【】\u3000-\u9fff\uff00-\uffef]+", text)
    if m:
        return m.group(0)
    m = re.search(r"(?:[\w-]+\.)+(?:douyin|iesdouyin|bilibili|b23|youtube|youtu)\.(?:com|tv|be)/[^\s，,。【】\u3000-\u9fff\uff00-\uffef]*", text, re.I)
    return "https://" + m.group(0) if m else text.strip()   # link không có https:// (vd v.douyin.com/xxx)


# ---------------------------------------------------------------- cookie
def load_cookies(path: Path | str | None) -> tuple[http.cookiejar.CookieJar | None, str]:
    """→ (jar, header). File Netscape → jar; chuỗi "a=1; b=2" → header. Không có / hỏng → (None, "")."""
    if not path:
        return None, ""
    p = Path(path)
    if not p.exists():
        return None, ""
    text = p.read_text(encoding="utf-8", errors="ignore").strip()
    if not text:
        return None, ""
    if "\t" not in text:                              # dạng header copy từ DevTools
        return None, re.sub(r"^cookie:\s*", "", text.splitlines()[0], flags=re.I).strip()
    if not text.startswith("#"):                     # thiếu dòng đầu thì MozillaCookieJar không nhận
        text = "# Netscape HTTP Cookie File\n" + text
    jar = http.cookiejar.MozillaCookieJar()
    tmp = p.with_suffix(".parsed.txt")
    tmp.write_text(text + "\n", encoding="utf-8")
    try:
        jar.load(str(tmp), ignore_discard=True, ignore_expires=True)
    except (http.cookiejar.LoadError, OSError):
        return None, ""
    finally:
        tmp.unlink(missing_ok=True)
    return jar, ""


def netscape_file(path: Path | str | None, out: Path) -> Path | None:
    """Ghi cookie ra file Netscape chuẩn (có dòng đầu) cho yt-dlp — yt-dlp không nhận chuỗi "a=1; b=2"
    hay file thiếu dòng "# Netscape HTTP Cookie File"."""
    jar, header = load_cookies(path)
    rows = []
    if jar is not None:
        rows = [(c.domain, c.name, c.value, c.path or "/", c.secure, c.expires or 0) for c in jar]
    elif header:
        for kv in header.split(";"):
            if "=" in kv:
                k, v = kv.split("=", 1)
                rows.append((".douyin.com", k.strip(), v.strip(), "/", False, 0))
    if not rows:
        return None
    lines = ["# Netscape HTTP Cookie File"]
    for dom, name, val, pth, sec, exp in rows:
        lines.append("\t".join([dom, "TRUE" if dom.startswith(".") else "FALSE", pth, "TRUE" if sec else "FALSE",
                                str(int(exp or 0) or 2_000_000_000), name, val]))
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out


def cookie_info(path: Path) -> dict:
    """Tóm tắt file cookie cho trang Cài đặt (không trả giá trị cookie)."""
    jar, header = load_cookies(path)
    if header:
        names = [kv.split("=", 1)[0].strip() for kv in header.split(";") if "=" in kv]
        return {"set": True, "kind": "header", "count": len(names), "douyin": True}
    if jar is None:
        return {"set": path.exists(), "kind": "invalid" if path.exists() else "", "count": 0, "douyin": False}
    doms = [c.domain for c in jar]
    return {"set": True, "kind": "netscape", "count": len(doms),
            "douyin": any("douyin" in d for d in doms)}


def session(cookies: Path | str | None = None) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA_MOBILE, "Accept-Language": "zh-CN,zh;q=0.9",
                      "Referer": "https://www.douyin.com/"})
    jar, header = load_cookies(cookies)
    if jar is not None:
        for c in jar:
            s.cookies.set_cookie(c)
            if c.domain.lstrip(".").endswith("douyin.com") and "iesdouyin" not in c.domain:
                s.cookies.set(c.name, c.value, domain=".iesdouyin.com", path="/")   # trang chia sẻ nằm ở iesdouyin.com
    elif header:
        s.headers["Cookie"] = header
    return s


# ---------------------------------------------------------------- link → video
def video_id(url: str, s: requests.Session) -> str:
    """ID video từ link; link rút gọn (v.douyin.com) thì đi theo chuyển hướng để lấy."""
    for pat in ID_PATTERNS:
        m = re.search(pat, url)
        if m:
            return m.group(1)
    try:
        r = s.get(url, allow_redirects=True, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise FetchError(f"không mở được link ({type(e).__name__})") from e
    seen = [h.headers.get("Location", "") for h in r.history] + [r.url]
    for u in seen:
        for pat in ID_PATTERNS:
            m = re.search(pat, u or "")
            if m:
                return m.group(1)
    if r.status_code == 404:
        raise FetchError("link không tồn tại hoặc đã hết hạn (404)")
    raise FetchError(f"không tìm ra mã video trong link (trang trả về {r.url[:80]})")


def _router_data(html: str) -> dict:
    m = re.search(r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*</script>", html, re.S)
    if not m:
        raise FetchError("trang chia sẻ Douyin không có dữ liệu video (Douyin đổi giao diện hoặc chặn IP — thử tắt VPN)")
    try:
        return json.loads(m.group(1))
    except json.JSONDecodeError as e:
        raise FetchError("dữ liệu video trên trang chia sẻ bị hỏng") from e


def item_info(vid: str, s: requests.Session) -> dict:
    """Dữ liệu 1 video từ trang chia sẻ mobile."""
    try:
        r = s.get(f"https://www.iesdouyin.com/share/video/{vid}/", timeout=TIMEOUT)
    except requests.RequestException as e:
        raise FetchError(f"không mở được trang chia sẻ Douyin ({type(e).__name__})") from e
    if r.status_code != 200:
        raise FetchError(f"trang chia sẻ Douyin trả lỗi {r.status_code}")
    data = _router_data(r.text)
    for v in (data.get("loaderData") or {}).values():
        res = (v or {}).get("videoInfoRes") if isinstance(v, dict) else None
        if not res:
            continue
        items = res.get("item_list") or []
        if items:
            return items[0]
        reason = " ".join(str(f.get("filter_reason") or f.get("detail_msg") or "") for f in res.get("filter_list") or [])
        raise FetchError("video đã bị xoá, để riêng tư hoặc bị giới hạn"
                         + (f" ({reason.strip()})" if reason.strip() else ""))
    raise FetchError("trang chia sẻ không có thông tin video")


def candidates(item: dict) -> list[str]:
    """Các link file video, ưu tiên bản không logo."""
    v = item.get("video") or {}
    if not v or (item.get("images") and not (v.get("play_addr") or {}).get("url_list")):
        raise FetchError("đây là bài đăng ảnh, không phải video")
    pa = v.get("play_addr") or {}
    urls = pa.get("url_list") or []
    out = [u.replace("/playwm/", "/play/") for u in urls if "/playwm/" in u]
    uri = pa.get("uri") or ""
    if uri and not uri.startswith("http"):
        out.append(f"https://aweme.snssdk.com/aweme/v1/play/?video_id={uri}&ratio=1080p&line=0")
    out += [u for u in urls if "/playwm/" not in u]
    out += [u for u in urls if "/playwm/" in u]       # cuối cùng mới đành lấy bản có logo
    seen, uniq = set(), []
    for u in out:
        if u and u not in seen:
            seen.add(u)
            uniq.append(u)
    if not uniq:
        raise FetchError("không có link file video")
    return uniq


def download(url: str, out: Path, s: requests.Session, on_progress=None) -> None:
    tmp = out.with_suffix(".part")
    try:
        with s.get(url, stream=True, allow_redirects=True, timeout=TIMEOUT) as r:
            if r.status_code != 200:
                raise FetchError(f"tải file lỗi {r.status_code}")
            if "text/html" in r.headers.get("Content-Type", "") or "json" in r.headers.get("Content-Type", ""):
                raise FetchError("link file trả về trang web, không phải video")
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(1 << 16):
                    f.write(chunk)
                    got += len(chunk)
                    if on_progress and total:
                        on_progress(got / total)
        if got < 50_000:
            raise FetchError(f"file tải về quá nhỏ ({got} byte), không phải video")
        tmp.replace(out)
    except requests.RequestException as e:
        raise FetchError(f"mất kết nối khi tải ({type(e).__name__})") from e
    finally:
        tmp.unlink(missing_ok=True)


def douyin_info(url: str, cookies: Path | str | None = None) -> dict:
    """Chỉ lấy thông tin (tiêu đề, tác giả), không tải video — cho dự án đã tải từ trước khi app biết lưu tiêu đề gốc."""
    s = session(cookies)
    vid = video_id(find_url(url), s)
    item = item_info(vid, s)
    return {"id": vid, "title": item.get("desc", ""), "author": (item.get("author") or {}).get("nickname", "")}


def douyin(url: str, out: Path, cookies: Path | str | None = None, on_progress=None, log=print) -> dict:
    """Tải video Douyin về `out`. Trả thông tin ngắn (id, tiêu đề, tác giả). Lỗi → FetchError (câu tiếng Việt)."""
    s = session(cookies)
    url = find_url(url)
    vid = video_id(url, s)
    item = item_info(vid, s)
    urls = candidates(item)
    last = None
    for i, u in enumerate(urls, 1):
        try:
            download(u, out, s, on_progress)
            log(f"  → tải trực tiếp từ Douyin (video {vid}, nguồn {i}/{len(urls)}"
                + (", bản có logo" if "/playwm/" in u else "") + ")")
            return {"id": vid, "title": item.get("desc", ""), "author": (item.get("author") or {}).get("nickname", "")}
        except FetchError as e:
            last = e
            log(f"  ! nguồn {i}/{len(urls)} hỏng: {e}")
    raise FetchError(f"mọi link file đều hỏng ({last})")
