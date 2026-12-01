"""结构化看点校验与固定模板测试；无模型或网络调用。

模拟场景：
- 合法 summary/items 与字幕内时间点通过
- 非 JSON、额外字段、空文本、非法时间类型与越界时间点拒绝
- 固定 HTML 模板转义模型／RSS 文本并生成时间链接
"""
import pytest

from delivery.highlights import HighlightsError, load_validated, render_highlights_html, validate_highlights
from pipeline.override import Entry


def _entries():
    return [Entry(1000, 3000, "Hello"), Entry(4000, 6000, "Next")]


def test_valid_highlights_are_normalized():
    result = validate_highlights(
        '{"summary":"  摘要  ","items":[{"text":"  看点  ","timestampMs":1000}]}', _entries()
    )
    assert result == {"summary": "摘要", "items": [{"text": "看点", "timestampMs": 1000}]}


@pytest.mark.parametrize(
    "value",
    [
        "not-json",
        '{"summary":"x","items":[],"extra":true}',
        '{"summary":"","items":[]}',
        '{"summary":"x","items":[{"text":"","timestampMs":1000}]}',
        '{"summary":"x","items":[{"text":"x","timestampMs":true}]}',
        '{"summary":"x","items":[{"text":"x","timestampMs":3500}]}',
    ],
)
def test_invalid_highlights_are_rejected(value):
    with pytest.raises(HighlightsError):
        validate_highlights(value, _entries())


def test_timestamp_in_gap_is_aligned_but_distant_timestamp_is_rejected(tmp_path):
    path = tmp_path / "highlights.json"
    path.write_text('{"summary":"x","items":[{"text":"x","timestampMs":3500}]}', encoding="utf-8")
    assert load_validated(path, _entries())["items"][0]["timestampMs"] == 4000
    path.write_text('{"summary":"x","items":[{"text":"x","timestampMs":20000}]}', encoding="utf-8")
    with pytest.raises(HighlightsError, match="超过"):
        load_validated(path, _entries())


def test_entry_id_resolves_deterministically_and_rejects_out_of_range(tmp_path):
    path = tmp_path / "highlights_entry_id.json"
    path.write_text(
        '{"summary":"摘要","items":[{"text":"第一段","entryId":1},{"text":"第二段","entryId":2}]}',
        encoding="utf-8",
    )
    loaded = load_validated(path, _entries())
    assert loaded == {
        "summary": "摘要",
        "items": [
            {"text": "第一段", "timestampMs": 1000},
            {"text": "第二段", "timestampMs": 4000},
        ],
    }
    for bad in ('{"summary":"x","items":[{"text":"x","entryId":0}]}',
                '{"summary":"x","items":[{"text":"x","entryId":3}]}',
                '{"summary":"x","items":[{"text":"x","entryId":true}]}'):
        path.write_text(bad, encoding="utf-8")
        with pytest.raises(HighlightsError, match="entryId"):
            load_validated(path, _entries())


def test_fixed_template_escapes_content_and_links_time():
    rendered = render_highlights_html(
        {"title": "<script>alert(1)</script>", "feed": "feed&name"},
        {"summary": "<b>摘要</b>", "items": [{"text": "<img src=x>", "timestampMs": 4000}]},
    )
    assert "<script>alert(1)</script>" not in rendered
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
    assert "&lt;b&gt;摘要&lt;/b&gt;" in rendered
    assert "&lt;img src=x&gt;" in rendered
    assert "feed&amp;name" in rendered
    assert 'href="?t=4"' in rendered


def test_fixed_template_formats_rss_feed_url():
    rendered = render_highlights_html(
        {"title": "Match Review", "feed": "https://feeds.captivate.fm/sky-sports-premierleague/"},
        {"summary": "摘要", "items": [{"text": "看点", "timestampMs": 4000}]},
    )
    assert "Sky Sports Premier League" in rendered
    assert "https://feeds.captivate.fm" not in rendered
