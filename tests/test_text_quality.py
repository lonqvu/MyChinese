"""Chữ không bị dịch thiếu, không thêm thừa: sửa chữ Trung đọc sai (lớp 1), soát bản dịch (lớp 2),
bỏ logo / chữ lặp (lớp 3), ghi lại chữ đã bỏ để thêm lại (lớp 4). Số liệu lấy từ video thật (柚子, 2:40)."""
import json

from douyin_dub.pipeline import check
from douyin_dub.pipeline.screen import clean


def _seg(i, start, end, zh, band=True):
    return {"id": i, "start": start, "end": end, "zh": zh, "spk": 0, "from_screen": True,
            **({"band": True} if band else {}), "clauses": [{"start": start, "end": end, "speech_end": end, "zh": zh}]}


# ---------------------------------------------------------------- lớp 1
def test_merge_one_char_tail():
    segs = [_seg(0, 144.25, 145.0, "我要20个"), _seg(1, 145.5, 146.0, "多少"), _seg(2, 146.0, 146.5, "个"),
            _seg(3, 147.0, 148.5, "这个大的40一个")]
    assert clean.merge_fragments(segs) == 1
    assert [s["zh"] for s in segs] == ["我要20个", "多少个", "这个大的40一个"]
    assert segs[1]["end"] == 146.5 and segs[1]["clauses"][0]["zh"] == "多少个"


def test_fix_with_speech_screen_first(tmp_path, monkeypatch):
    """Chữ trên hình là chính: chỉ thay chữ đọc sai (我送入 → 我送人). Không bổ sung câu cụt (phần sau nằm ở dòng
    phụ đề kế tiếp), không thêm chữ không có trong lời nghe được."""
    segs = [_seg(0, 109.0, 110.0, "生意哪有这么"), _seg(1, 15.25, 16.0, "我送入"), _seg(2, 21.25, 22.5, "我自己就不吃了")]
    asr = [{"start": 108.9, "end": 110.6, "zh": "生意哪有这么好做的"}, {"start": 15.2, "end": 16.1, "zh": "我送人"},
           {"start": 21.2, "end": 22.6, "zh": "我自己就不吃了"}, {"start": 30, "end": 31, "zh": "来来来来来来来来来来"}]
    rows = [{"id": 0, "zh": "生意哪有这么好做的", "why": "câu bị cụt"},
            {"id": 1, "zh": "我送人", "why": "đọc sai 入"},
            {"id": 2, "zh": "我自己就不吃了吧老板", "why": "AI tự thêm chữ không có trong lời nghe được"}]
    seen = {}
    monkeypatch.setattr(clean, "ask_json_array", lambda p: seen.setdefault("prompt", p) and rows)
    assert clean.fix_with_speech(tmp_path, segs, asr) == 1
    assert [s["zh"] for s in segs] == ["生意哪有这么", "我送人", "我自己就不吃了"]
    assert segs[1]["zh_screen"] == "我送入" and segs[1]["zh_fix"] == "đọc sai 入"
    assert segs[1]["clauses"][0]["zh"] == "我送人" and "zh_screen" not in segs[0]
    assert '"heard"' in seen["prompt"]


def test_fix_obvious_misread_without_speech(tmp_path, monkeypatch):
    """Video thật 1:09: OCR đọc 也不一定 thành 也不兴定. Không có lời nghe được vẫn sửa được chữ đọc nhầm hiển nhiên,
    nhưng chỉ nhận thay tại chỗ 1 chữ — AI viết lại / thêm chữ thì bỏ."""
    segs = [_seg(0, 69.0, 70.0, "也不兴定"), _seg(1, 71.0, 72.0, "我真的服了"), _seg(2, 73.0, 74.0, "你才瞎呢")]
    rows = [{"id": 0, "zh": "也不一定", "why": "一 đọc nhầm thành 兴"},
            {"id": 1, "zh": "我真的服了你", "why": "thêm chữ"},
            {"id": 2, "zh": "你真瞎呢", "why": "đổi chữ trong câu có nghĩa"}]
    monkeypatch.setattr(clean, "ask_json_array", lambda p: rows)
    n = clean.fix_with_speech(tmp_path, segs, [])
    assert [s["zh"] for s in segs][:2] == ["也不一定", "我真的服了"]
    assert segs[0]["zh_screen"] == "也不兴定"
    # câu 4 chữ: luật chỉ chặn được theo số chữ thay (1 chữ) — phần "câu có nghĩa thì không sửa" do prompt
    assert n == 2 and segs[2]["zh"] == "你真瞎呢"
    assert clean.fix_with_speech(tmp_path, [_seg(0, 1, 2, "好吧")], []) == 0   # câu < 3 chữ: không sửa


# ---------------------------------------------------------------- lớp 2
def test_issues_numbers_length_names():
    known = check.known_text({"terms": [{"zh": "老板", "vi": "ông chủ"}]}, {"characters": [{"name": "Tiểu Minh"}]})
    assert check.issues("这个大的40一个", "Cái lớn bốn mươi một quả", known) == []
    assert check.issues("你再给我四个这个20的小柚子", "Lấy thêm bốn quả bưởi hai chục", known) == []
    assert check.issues("这个大的40一个", "Cái lớn một quả", known) == ["thiếu số 40"]
    assert check.issues("你说你做买卖你没有零钱你怨我", "Ừ", known)[0].startswith("bản dịch quá ngắn")
    assert check.issues("海训", "Hải Huấn!", known)[0].startswith(check.NAME_ISSUE)
    assert check.issues("小明你来", "Tiểu Minh, lại đây", known) == []
    assert check.issues("老板柚子怎么卖", "Ông chủ, bưởi bán sao?", known) == []
    assert check.issues("我给我给", "", known) == ["chưa có bản dịch"]


def test_check_translation_redo_then_flag(tmp_path, monkeypatch):
    segs = [_seg(0, 25.5, 26.25, "海训"), _seg(1, 8.25, 9.75, "这个大的40一个"), _seg(2, 112.0, 112.25, "啊训"),
            _seg(3, 1, 2, "太甜了太甜了")]
    final = {0: ["Hải Huấn!"], 1: ["Cái lớn một quả"], 2: ["A Huấn!"], 3: ["Ngọt lắm, ngọt lắm!"]}
    rows = [{"id": 0, "unclear": "chữ trên hình có thể đọc sai"}, {"id": 1, "parts": ["Quả to bốn chục một quả"]},
            {"id": 2, "parts": ["A Huấn!"]}]
    sent = {}
    monkeypatch.setattr(check, "ask_json_array", lambda p: sent.setdefault("p", p) and rows)
    redone, flagged = check.check_translation(tmp_path, segs, final, {}, {}, "", heard={0: "好好好"})
    assert final[1] == ["Quả to bốn chục một quả"] and redone == 1
    assert flagged == 1 and "AI không chắc" in segs[0]["check"] and segs[0]["check_kind"] == "translate"
    assert "check" not in segs[2]              # AI đã xem lại, vẫn giữ tên → coi là tên thật
    assert "check" not in segs[3]
    assert '"problem"' in sent["p"] and '"heard": "好好好"' in sent["p"]


def test_check_translation_no_ai_when_fine(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "ask_json_array", lambda p: (_ for _ in ()).throw(AssertionError("không được gọi AI")))
    segs = [_seg(0, 1, 2, "太甜了太甜了")]
    assert check.check_translation(tmp_path, segs, {0: ["Ngọt quá, ngọt quá!"]}, {}, {}, "") == (0, 0)


# ---------------------------------------------------------------- lớp 3 + 4
def test_drop_outro_logo(tmp_path):
    band = [_seg(i, i * 10.0, i * 10.0 + 2, f"第{i}句话") for i in range(15)]
    logo = _seg(99, 158.0, 160.0, "陈翔六点丰", band=False)
    title = _seg(98, 0.0, 2.0, "柚子的故事", band=False)
    kept = clean.drop_outro(tmp_path, [*band, title, logo], band, 160.5)
    assert logo not in kept and title in kept and len(kept) == 16
    dropped = json.loads((tmp_path / "dropped.json").read_text(encoding="utf-8"))
    assert [d["zh"] for d in dropped] == ["陈翔六点丰"] and dropped[0]["why"] == clean.OUTRO_WHY


def test_drop_repeated_unspoken(tmp_path):
    lines = [_seg(0, 25.5, 26.25, "海训"), _seg(1, 30.5, 32.75, "海训"), _seg(2, 112.0, 112.25, "海训"),
             _seg(3, 13.75, 14.25, "好好好"), _seg(4, 36.0, 36.5, "好好好"), _seg(5, 111.25, 112.0, "好好好")]
    asr = [{"start": 13.7, "end": 14.3, "zh": "好好好"}, {"start": 36, "end": 36.6, "zh": "好好好"},
           {"start": 111.2, "end": 112.1, "zh": "好好好好"}, {"start": 50, "end": 55, "zh": "这个小的给我就得了没事"}]
    kept = clean.drop_repeated(tmp_path, lines, asr)
    assert [s["zh"] for s in kept] == ["好好好"] * 3
    assert len(json.loads((tmp_path / "dropped.json").read_text(encoding="utf-8"))) == 3
    assert clean.drop_repeated(tmp_path, lines, []) == lines          # không có lời nghe được → không bỏ gì


def test_restore_dropped_line(tmp_path, monkeypatch):
    from douyin_dub.web import jobs
    d = tmp_path / "job"
    d.mkdir()
    zh = [_seg(0, 1, 2, "来柚子柚子"), _seg(1, 160, 161, "太贵了")]
    vi = [{**s, "vi": "v", "vi_parts": ["v"]} for s in zh]
    (d / "segments.zh.json").write_text(json.dumps(zh), encoding="utf-8")
    (d / "segments.vi.json").write_text(json.dumps(vi), encoding="utf-8")
    (d / "dropped.json").write_text(json.dumps([{"start": 158.0, "end": 160.0, "zh": "陈翔六点丰", "why": "x"}]),
                                    encoding="utf-8")
    monkeypatch.setattr(jobs, "job_dir", lambda job_id: d)
    monkeypatch.setattr(jobs, "active_task", lambda job_id: None)
    assert [x["zh"] for x in jobs.get_dropped("j")] == ["陈翔六点丰"]
    assert jobs.restore_dropped("j", 0) == {"id": 2}
    assert jobs.get_dropped("j") == []
    segs = json.loads((d / "segments.vi.json").read_text(encoding="utf-8"))
    assert [s["zh"] for s in segs] == ["来柚子柚子", "陈翔六点丰", "太贵了"]
    assert segs[1]["check_kind"] == "restored" and segs[1]["vi"] == ""
    assert [s["id"] for s in json.loads((d / "segments.zh.json").read_text(encoding="utf-8"))] == [0, 2, 1]
    jobs.save_segments("j", {"2": "Trần Tường sáu rưỡi"})
    seg = json.loads((d / "segments.vi.json").read_text(encoding="utf-8"))[1]
    assert seg["vi"] == "Trần Tường sáu rưỡi" and "check" not in seg
