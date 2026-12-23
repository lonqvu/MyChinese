"""Đọc JSON trong câu trả lời của AI (AI hay viết thêm lời, bọc ```json, trả 2 mảng…)."""
import pytest

from douyin_dub.pipeline.core import parse_json_array, parse_json_object


def test_array_with_chatter():
    text = 'Đây là bản dịch:\n```json\n[{"id": 1, "vi": "a"}]\n```\nHết.'
    assert parse_json_array(text) == [{"id": 1, "vi": "a"}]


def test_two_arrays_are_joined():
    assert [r["id"] for r in parse_json_array('[{"id": 1}] rồi sửa: [{"id": 2}]')] == [1, 2]


def test_array_wrapped_in_object():
    assert parse_json_array('{"items": [{"id": 3}]}') == [{"id": 3}]


def test_bracket_inside_explanation_is_skipped():
    assert parse_json_array('Ghi chú [xem dưới]: [{"id": 4}]') == [{"id": 4}]


def test_no_array_raises():
    with pytest.raises(ValueError):
        parse_json_array("không có gì")


def test_object_picks_largest():
    assert parse_json_object('{"a": 1} và {"terms": [1, 2, 3], "summary": "x"}')["summary"] == "x"
