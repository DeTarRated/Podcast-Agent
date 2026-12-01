"""交付层·结构化看点校验与固定 HTML 模板。

模型只提供 summary/items；标题、节目源和时间链接由模板填充。
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Mapping
from urllib.parse import unquote, urlparse

from pipeline.override import Entry


class HighlightsError(ValueError):
    """看点结构或时间点不合法。"""


def validate_highlights(value: str | Mapping, entries: list[Entry]) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise HighlightsError("看点不是有效 JSON") from exc
    if not isinstance(value, Mapping) or set(value) != {"summary", "items"}:
        raise HighlightsError("看点必须且只能包含 summary/items")
    summary = value["summary"]
    items = value["items"]
    if not isinstance(summary, str) or not summary.strip() or len(summary) > 2000:
        raise HighlightsError("summary 必须为非空且不超过 2000 字符的字符串")
    if not isinstance(items, list) or len(items) > 20:
        raise HighlightsError("items 必须为最多 20 项的数组")
    normalized = []
    for item in items:
        if not isinstance(item, Mapping) or set(item) != {"text", "timestampMs"}:
            raise HighlightsError("每个看点必须且只能包含 text/timestampMs")
        text = item["text"]
        timestamp = item["timestampMs"]
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise HighlightsError("看点文本无效")
        if isinstance(timestamp, bool) or not isinstance(timestamp, int) or timestamp < 0:
            raise HighlightsError("看点 timestampMs 必须为非负整数")
        if not any(entry.start <= timestamp <= entry.end for entry in entries):
            raise HighlightsError(f"看点时间点不在已批准字幕内: {timestamp}")
        normalized.append({"text": text.strip(), "timestampMs": timestamp})
    return {"summary": summary.strip(), "items": normalized}


def align_timestamps(value: str | Mapping, entries: list[Entry], *, max_delta_ms: int = 3000) -> dict:
    """优先将 entryId 确定性映射为对应字幕起点；兼容旧版 timestampMs 并在短间隙内吸附。"""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError as exc:
            raise HighlightsError("看点不是有效 JSON") from exc
    if not isinstance(value, Mapping) or not isinstance(value.get("items"), list):
        raise HighlightsError("看点必须包含 items 数组")
    aligned_items = []
    for item in value["items"]:
        if not isinstance(item, Mapping):
            raise HighlightsError("看点条目必须是 object")
        copied = dict(item)
        if "entryId" in copied:
            entry_id = copied.pop("entryId")
            if isinstance(entry_id, bool) or not isinstance(entry_id, int) or entry_id < 1 or entry_id > len(entries):
                raise HighlightsError(f"看点 entryId 超出字幕范围: {entry_id}")
            copied["timestampMs"] = entries[entry_id - 1].start
            aligned_items.append(copied)
            continue
        timestamp = copied.get("timestampMs")
        if isinstance(timestamp, int) and not isinstance(timestamp, bool) and not any(
            entry.start <= timestamp <= entry.end for entry in entries
        ):
            if not entries:
                raise HighlightsError("空字幕无法对齐看点时间")
            nearest = min(entries, key=lambda entry: abs(entry.start - timestamp))
            if abs(nearest.start - timestamp) > max_delta_ms:
                raise HighlightsError(f"看点时间点距最近字幕超过 {max_delta_ms}ms: {timestamp}")
            copied["timestampMs"] = nearest.start
        aligned_items.append(copied)
    return {"summary": value.get("summary"), "items": aligned_items}


def load_validated(path: Path, entries: list[Entry]) -> dict:
    aligned = align_timestamps(path.read_text(encoding="utf-8"), entries)
    return validate_highlights(aligned, entries)


def _time_link(milliseconds: int) -> str:
    seconds = milliseconds // 1000
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


_FEED_WORDS = {
    "premierleague": "Premier League",
    "skysports": "Sky Sports",
    "pl": "PL",
    "efl": "EFL",
    "fc": "FC",
    "bbc": "BBC",
}


def _format_feed_name(raw_feed: object) -> str:
    value = str(raw_feed or "").strip()
    if not value or not re.match(r"^https?://", value, re.IGNORECASE):
        return value
    parsed = urlparse(value)
    segments = [seg for seg in parsed.path.split("/") if seg]
    slug = segments[-1] if segments else parsed.netloc
    slug = re.sub(r"\.(xml|rss|atom|json)$", "", slug, flags=re.IGNORECASE)
    if slug.lower() in {"feed", "rss", "podcast"} and len(segments) > 1:
        slug = segments[-2]
    words = [
        _FEED_WORDS.get(part.lower(), part[:1].upper() + part[1:])
        for part in re.split(r"[-_\s]+", unquote(slug))
        if part
    ]
    return " ".join(words) or parsed.netloc


def render_highlights_html(episode: Mapping, highlights: dict) -> str:
    """固定模板；所有来自模型、RSS 与人工的文本均 HTML 转义。"""
    if not isinstance(episode, Mapping):
        episode = dict(episode)
    title = html.escape(str(episode.get("title") or episode.get("guid") or "播客节目"))
    feed = html.escape(_format_feed_name(episode.get("feed")))
    published_raw = episode.get("published_at")
    published = html.escape(str(published_raw)[:10]) if published_raw else ""
    summary = html.escape(highlights["summary"])
    items = []
    for item in highlights["items"]:
        timestamp = item["timestampMs"]
        seconds = timestamp // 1000
        items.append(
            '<li class="item">'
            f'<a class="time-pill" href="?t={seconds}">{_time_link(timestamp)}</a>'
            f'<p class="item-text">{html.escape(item["text"])}</p>'
            "</li>"
        )
    meta_parts = []
    if feed:
        meta_parts.append(f'<span class="pill feed">{feed}</span>')
    if published:
        meta_parts.append(f'<span class="pill neutral">{published}</span>')
    meta_parts.append(f'<span class="pill gold">{len(items)} 条看点</span>')
    meta_html = "".join(meta_parts)
    list_html = "".join(items) if items else '<li class="empty">本期暂无结构化看点条目。</li>'
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{title} · 本期看点</title>"
        "<style>"
        ":root{color-scheme:light;--bg:#f6f3ec;--surface:#fffdf8;--subtle:#ede8dc;"
        "--border:#e4dccd;--text:#1c2420;--muted:#68726c;--accent:#1a543f;"
        "--accent-soft:#e6f2ec;--gold:#b47d28;--gold-soft:#fbf2e1;--gold-border:#ebd4ab;--gold-text:#7c5312}"
        "@media(prefers-color-scheme:dark){:root{color-scheme:dark;--bg:#111614;--surface:#1a221f;"
        "--subtle:#222c28;--border:#2a3530;--text:#f2eee6;--muted:#97a39c;--accent:#52b788;"
        "--accent-soft:rgba(82,183,136,.15);--gold:#dfa84f;--gold-soft:rgba(223,168,79,.14);"
        "--gold-border:rgba(223,168,79,.32);--gold-text:#ecc37c}}"
        "*{box-sizing:border-box}"
        "body{margin:0;background:radial-gradient(900px 360px at 10% -8%,var(--accent-soft),transparent 60%),"
        "radial-gradient(760px 320px at 90% -10%,var(--gold-soft),transparent 60%),var(--bg);"
        'color:var(--text);font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif;line-height:1.7}'
        ".wrap{max-width:820px;margin:40px auto 72px;padding:0 20px}"
        ".card{background:var(--surface);border:1px solid var(--border);border-radius:20px;padding:30px 32px;"
        "box-shadow:0 10px 28px rgba(18,28,22,.06)}"
        ".kicker{font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:var(--gold-text)}"
        "h1{margin:10px 0 14px;font-family:\"Songti SC\",\"Noto Serif SC\",Georgia,serif;font-size:clamp(24px,3.6vw,34px);line-height:1.28}"
        ".meta{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:22px}"
        ".pill{display:inline-flex;align-items:center;padding:3px 11px;border-radius:999px;font-size:12.5px;font-weight:600}"
        ".pill.feed{background:var(--accent-soft);color:var(--accent)}"
        ".pill.neutral{background:var(--subtle);color:var(--muted)}"
        ".pill.gold{background:var(--gold-soft);color:var(--gold-text);border:1px solid var(--gold-border)}"
        "h2{margin:26px 0 12px;font-family:\"Songti SC\",\"Noto Serif SC\",Georgia,serif;font-size:19px}"
        ".summary{margin:0;padding:16px 18px;border-left:3px solid var(--gold);border-radius:0 10px 10px 0;"
        "background:var(--gold-soft);font-size:15.5px;line-height:1.78}"
        ".timeline{list-style:none;margin:16px 0 0;padding:0;position:relative}"
        ".timeline::before{content:\"\";position:absolute;left:11px;top:14px;bottom:14px;width:2px;background:var(--border)}"
        ".item{position:relative;padding:12px 16px 12px 34px;margin-bottom:10px;border-radius:12px;"
        "background:var(--bg);border:1px solid var(--border)}"
        ".item::before{content:\"\";position:absolute;left:6px;top:19px;width:12px;height:12px;border-radius:50%;"
        "background:var(--surface);border:2px solid var(--gold)}"
        ".time-pill{display:inline-block;padding:2px 10px;border-radius:999px;background:var(--accent-soft);"
        "color:var(--accent);text-decoration:none;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;"
        "font-size:12.5px;font-weight:700;font-variant-numeric:tabular-nums}"
        ".time-pill:hover{background:var(--accent);color:#fff}"
        ".item-text{margin:8px 0 0;font-size:15px;line-height:1.68}"
        ".empty{color:var(--muted);padding:12px 0}"
        ".foot{margin-top:22px;text-align:center;font-size:12px;color:var(--muted)}"
        "@media(max-width:600px){.wrap{margin:20px auto 48px;padding:0 14px}.card{padding:22px 18px}}"
        "</style></head><body><main class=\"wrap\"><article class=\"card\">"
        '<div class="kicker">播客看点志 · Episode Highlights</div>'
        f"<h1>{title}</h1><div class=\"meta\">{meta_html}</div>"
        f'<h2>本期摘要</h2><blockquote class="summary">{summary}</blockquote>'
        f'<h2>看点时间轴</h2><ul class="timeline">{list_html}</ul>'
        '</article><p class="foot">私人播客库 · 静态看点归档页</p></main></body></html>'
    )
