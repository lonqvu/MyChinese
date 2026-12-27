"""Video giả lập cho bài thử (không dùng video thật của người dùng)."""
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_CANDIDATES = ["/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", "C:/Windows/Fonts/msyh.ttc",
                   "/System/Library/Fonts/PingFang.ttc"]


def cjk_font() -> str | None:
    return next((f for f in FONT_CANDIDATES if Path(f).exists()), None)


def _encode(frames: Path, fps: int, seconds: float, out: Path) -> Path:
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-framerate", str(fps), "-i", str(frames / "%04d.png"),
                    "-f", "lavfi", "-i", f"sine=frequency=330:duration={seconds}", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", "-r", "25", "-c:a", "aac", "-shortest", str(out)], check=True)
    return out


SHOP_SUBS = ["老板", "福福这打火机怎么卖", "一块", "少点呗五毛", "哪都是卖一块", "小本生意"]


def shop(out: Path) -> Path:
    """Cảnh tiệm tạp hoá dọc 720x1280: phụ đề Trung giữa dưới, cùng hàng có biển dọc 育果 / 福酒 và nhãn 特价
    (chữ của cảnh, không phải lời thoại). Mỗi câu phụ đề hiện 2 giây."""
    F = cjk_font()
    big, vf, lab = (ImageFont.truetype(F, s) for s in (54, 44, 40))
    fr = out.parent / "shop_frames"
    fr.mkdir(parents=True, exist_ok=True)
    for k in range(len(SHOP_SUBS) * 8):                 # 4 khung/giây
        im = Image.new("RGB", (720, 1280), (90, 80, 70))
        d = ImageDraw.Draw(im)
        d.rectangle((45, 980, 95, 1200), fill=(230, 200, 40))
        for i, ch in enumerate("育果"):
            d.text((70, 1030 + i * 52), ch, font=vf, fill=(200, 20, 20), anchor="mm")
        for i, ch in enumerate("福酒"):
            d.text((22, 1040 + i * 52), ch, font=vf, fill=(250, 250, 250), anchor="mm")
        d.text((672, 1080), "特价", font=lab, fill=(255, 60, 60), anchor="mm")
        d.text((360, 1080), SHOP_SUBS[k // 8], font=big, fill=(240, 240, 240), anchor="mm",
               stroke_width=2, stroke_fill=(40, 40, 40))
        im.save(fr / f"{k:04d}.png")
    return _encode(fr, 4, len(SHOP_SUBS) * 2, out)


MEME_CAPS = [(0, 4, "托人如果学没了就垫给父亲当医药费"), (4, 8, "当你听说你的考研对手是学霸")]


def meme(out: Path) -> Path:
    """Meme ngang 1280x720, 8 giây: chữ vàng viền đen ở trên + nhãn 保险 trên tờ giấy trắng."""
    F = cjk_font()
    big, small = ImageFont.truetype(F, 52), ImageFont.truetype(F, 40)
    fr = out.parent / "meme_frames"
    fr.mkdir(parents=True, exist_ok=True)
    for i in range(80):                                 # 10 khung/giây
        t = i / 10
        im = Image.new("RGB", (1280, 720), (200, 212, 225))
        d = ImageDraw.Draw(im)
        for x in range(0, 1280, 160):
            d.rectangle([x + 20, 140, x + 90, 600], fill=(110, 140, 190))
        d.ellipse([220, 380, 470, 660], fill=(205, 170, 120))
        d.ellipse([850, 360, 1080, 660], fill=(120, 100, 80))
        d.rectangle([420, 520, 540, 640], fill=(250, 250, 250))
        d.text((440, 555), "保险", font=small, fill=(10, 10, 10))
        cap = next(c for a, b, c in MEME_CAPS if a <= t < b)
        tw = d.textlength(cap, font=big)
        d.text(((1280 - tw) / 2, 40), cap, font=big, fill=(255, 225, 0), stroke_width=4, stroke_fill=(0, 0, 0))
        im.save(fr / f"{i:04d}.png")
    return _encode(fr, 10, 8, out)


def frame_png(out: Path) -> Path:
    """Khung đăng video 1080x1920: tiêu đề 2 dòng ở trên, lỗ trong suốt ở giữa để đặt video."""
    F = cjk_font()
    im = Image.new("RGBA", (1080, 1920), (20, 24, 40, 255))
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(F, 72)
    d.text((540, 170), "旧标题第一行", font=f, fill=(255, 230, 80), anchor="mm")
    d.text((540, 270), "旧标题第二行", font=f, fill=(255, 255, 255), anchor="mm")
    d.rectangle((0, 420, 1079, 1500), fill=(0, 0, 0, 0))
    im.save(out)
    return out


VN_FONT = str(Path(__file__).resolve().parent.parent / "web" / "fonts" / "BeVietnamPro-SemiBold.ttf")


def channel_frame_png(out: Path) -> Path:
    """Khung giống khung thật của người dùng: dưới video có ô vàng "TẬP 01" + 2 đường kẻ vàng hai bên, dòng
    "@kenhcuaban", dòng "THEO DÕI ĐỂ XEM PHẦN TIẾP THEO" và đường cong vàng ở góc phải."""
    gold, ink = (236, 196, 60, 255), (25, 25, 25, 255)
    im = Image.new("RGBA", (1080, 1920), (18, 18, 20, 255))
    d = ImageDraw.Draw(im)
    big, small = ImageFont.truetype(VN_FONT, 46), ImageFont.truetype(VN_FONT, 30)
    d.text((540, 150), "Cụ ông liều mạng tặng khăn", font=big, fill=(255, 255, 255), anchor="mm")
    d.text((540, 215), "len cho người mình thương", font=big, fill=(240, 200, 60), anchor="mm")
    d.rectangle((40, 330, 1039, 1440), fill=(0, 0, 0, 0))
    d.rectangle((150, 1528, 360, 1532), fill=gold)                       # đường kẻ trái
    d.rectangle((720, 1528, 930, 1532), fill=gold)                       # đường kẻ phải
    d.rounded_rectangle((395, 1495, 685, 1565), radius=35, fill=gold)    # ô nhãn tập
    d.text((540, 1530), "TẬP 01", font=big, fill=ink, anchor="mm")
    d.text((540, 1625), "@kenhcuaban", font=big, fill=(255, 255, 255), anchor="mm")
    d.text((540, 1700), "T H E O   D Õ I   Đ Ể   X E M   P H Ầ N   T I Ế P   T H E O", font=small,
           fill=(235, 235, 235), anchor="mm")
    d.arc((700, 1500, 1040, 1860), start=0, end=90, fill=gold, width=6)  # đường cong góc phải dưới
    im.save(out)
    return out


def panel_frame_png(out: Path) -> Path:
    """Khung kiểu "mèo": tiêu đề chữ nâu đậm trong ô màu kem có viền vàng, biểu tượng tròn ở mép phải ô,
    hình trang trí bên trái đè lên đầu ô, nền khung tối."""
    im = Image.new("RGBA", (1080, 1920), (28, 28, 28, 255))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle((200, 100, 1050, 230), radius=60, fill=(255, 244, 205), outline=(250, 200, 30), width=10)
    d.ellipse((950, 125, 1030, 205), fill=(240, 150, 140))                     # biểu tượng trong ô
    d.ellipse((20, 70, 230, 260), fill=(200, 200, 205))                        # hình trang trí đè đầu ô
    d.text((590, 165), "TIÊU ĐỀ VIDEO Ở ĐÂY", font=ImageFont.truetype(VN_FONT, 58), fill=(60, 30, 20), anchor="mm")
    d.rounded_rectangle((30, 250, 1050, 1690), radius=50, fill=(250, 200, 30))
    d.rounded_rectangle((42, 262, 1038, 1678), radius=42, fill=(0, 0, 0, 0))
    im.save(out)
    return out
