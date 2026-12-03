"""发现层·RSS 订阅源管理、Apple Podcasts 搜索、链接探测与发现策略管理。

仅供管理界面与窄 CLI 调用；权限由管理员角色校验把关，所有外部探测做防 SSRF 校验。
"""
from __future__ import annotations

import ipaddress
import socket
import sqlite3
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional
from urllib.parse import urlparse

import feedparser
import httpx

from discover import policy as policy_mod
from state import feed as feed_state

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
MAX_PROBE_STREAM_BYTES = 2 * 1024 * 1024
PROBE_FALLBACK_BYTES = 512 * 1024
PROBE_EARLY_STOP_ITEMS = 5
PROBE_CHUNK_SIZE = 16 * 1024
MAX_REDIRECTS = 5
HTTP_HEADERS = {"User-Agent": "podcast-agent/0.1 (feed-probe)"}
_REJECTED_CONTENT_PREFIXES = ("audio/", "video/", "image/", "application/pdf", "application/zip")
_VALID_FEED_ROOTS = {"rss", "feed", "rdf"}


class DiscoverManageError(RuntimeError):
    """稳定错误码供 CLI / FastAPI / Fastify 映射。"""

    def __init__(self, code: str, message: str, details: Optional[dict] = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


def _require_admin(payload: dict) -> None:
    if payload.get("_user_id") is not None and payload.get("_user_role") not in ("owner", "admin"):
        raise DiscoverManageError("forbidden", "订阅与发现配置仅允许管理员访问")


def _validate_public_url(url: str) -> str:
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
        raise DiscoverManageError("validation_error", "请输入不含凭据的合法 HTTP(S) RSS 链接")
    host = (parsed.hostname or "").strip().lower()
    if not host or host in {"localhost", "localhost.localdomain"} or host.endswith(".local"):
        raise DiscoverManageError("validation_error", "不允许探测本地或内网地址")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise DiscoverManageError("probe_failed", f"域名解析失败: {host}") from exc
    if not infos:
        raise DiscoverManageError("probe_failed", f"无法解析主机地址: {host}")
    for info in infos:
        addr = ipaddress.ip_address(info[4][0])
        if (
            addr.is_private
            or addr.is_loopback
            or addr.is_link_local
            or addr.is_multicast
            or addr.is_reserved
            or addr.is_unspecified
        ):
            raise DiscoverManageError("validation_error", "不允许探测内网或保留 IP 地址")
    return cleaned


def _entry_published(entry) -> Optional[str]:
    value = entry.get("published_parsed") or entry.get("updated_parsed")
    if not value:
        return None
    return datetime(*value[:6], tzinfo=timezone.utc).isoformat(timespec="seconds")


def _has_audio(entry) -> bool:
    for item in entry.get("enclosures") or []:
        href = item.get("href") or item.get("url")
        if href:
            return True
    return False


def list_feeds(conn: sqlite3.Connection) -> dict:
    rows = feed_state.list_feeds(conn, include_disabled=True)
    counts = {
        row["feed_id"]: dict(row)
        for row in conn.execute(
            """
            SELECT
                feed_id,
                COUNT(*) AS candidate_count,
                SUM(CASE WHEN status = 'enqueued' THEN 1 ELSE 0 END) AS enqueued_count
            FROM discovery_candidate
            GROUP BY feed_id
            """
        ).fetchall()
    }
    items = []
    for row in rows:
        item = dict(row)
        item["enabled"] = bool(item["enabled"])
        item["bootstrap_pending"] = bool(item["bootstrap_pending"])
        stat = counts.get(item["id"], {})
        item["candidate_count"] = int(stat.get("candidate_count") or 0)
        item["enqueued_count"] = int(stat.get("enqueued_count") or 0)
        items.append(item)
    return {"items": items, "count": len(items)}


def add_feed(
    conn: sqlite3.Connection,
    *,
    name: str,
    feed_url: str,
    show_name: Optional[str] = None,
    process_existing: bool = False,
    now: Optional[str] = None,
) -> dict:
    try:
        feed_id = feed_state.add(
            conn,
            name=name,
            feed_url=feed_url,
            show_name=show_name.strip() if isinstance(show_name, str) and show_name.strip() else None,
            process_existing=bool(process_existing),
            now=now,
        )
    except ValueError as exc:
        raise DiscoverManageError("validation_error", str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise DiscoverManageError("conflict", "该 RSS 链接已经存在于订阅列表中") from exc
    row = feed_state.get(conn, feed_id)
    item = dict(row)
    item["enabled"] = bool(item["enabled"])
    item["bootstrap_pending"] = bool(item["bootstrap_pending"])
    return {"feed": item}


def update_feed(
    conn: sqlite3.Connection,
    *,
    feed_id: int,
    name: Optional[str] = None,
    show_name: Optional[str] = None,
    enabled: Optional[bool] = None,
    now: Optional[str] = None,
) -> dict:
    clear_show = show_name is not None and not str(show_name).strip()
    try:
        row = feed_state.update(
            conn,
            feed_id,
            name=name,
            show_name=show_name,
            enabled=enabled,
            clear_show_name=clear_show,
            now=now,
        )
    except ValueError as exc:
        code = "not_found" if "不存在" in str(exc) else "validation_error"
        raise DiscoverManageError(code, str(exc)) from exc
    item = dict(row)
    item["enabled"] = bool(item["enabled"])
    item["bootstrap_pending"] = bool(item["bootstrap_pending"])
    return {"feed": item}


def delete_feed(conn: sqlite3.Connection, *, feed_id: int) -> dict:
    try:
        removed = feed_state.delete(conn, feed_id)
    except ValueError as exc:
        raise DiscoverManageError("not_found", str(exc)) from exc
    target = policy_mod.policy_path()
    if target.exists():
        try:
            current = policy_mod.load(target)
            serialized = policy_mod.serialize(current)
            if str(feed_id) in serialized["feeds"]:
                serialized["feeds"].pop(str(feed_id), None)
                policy_mod.save(serialized, target)
        except (policy_mod.PolicyError, OSError):
            pass
    return removed


def search_podcasts(query: str, *, limit: int = 8, client: Optional[httpx.Client] = None) -> dict:
    term = (query or "").strip()
    if not term or len(term) > 120:
        raise DiscoverManageError("validation_error", "搜索关键词长度需在 1 到 120 个字符之间")
    safe_limit = max(1, min(int(limit), 15))
    own_client = client is None
    if client is None:
        client = httpx.Client(timeout=10.0, headers=HTTP_HEADERS)
    try:
        response = client.get(
            ITUNES_SEARCH_URL,
            params={"media": "podcast", "entity": "podcast", "term": term, "limit": safe_limit},
        )
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise DiscoverManageError("probe_failed", f"Apple Podcasts 搜索失败: {exc}") from exc
    finally:
        if own_client:
            client.close()

    items = []
    seen = set()
    for raw in data.get("results") or []:
        feed_url = (raw.get("feedUrl") or "").strip()
        if not feed_url or feed_url in seen:
            continue
        seen.add(feed_url)
        items.append(
            {
                "name": (raw.get("collectionName") or raw.get("trackName") or "未命名播客").strip(),
                "artist": (raw.get("artistName") or "").strip(),
                "feed_url": feed_url,
                "artwork_url": (raw.get("artworkUrl100") or raw.get("artworkUrl60") or "").strip(),
                "genre": (raw.get("primaryGenreName") or "").strip(),
                "track_count": int(raw.get("trackCount") or 0),
            }
        )
    return {"items": items, "count": len(items)}


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


def _parse_date_text(raw: Optional[str]) -> Optional[str]:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        dt = None
    if dt is None:
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _extract_xml_entry(elem: ET.Element) -> dict:
    title = ""
    published_raw = ""
    has_audio = False
    for child in elem:
        tag = _local_tag(child.tag)
        if tag == "title" and not title:
            title = "".join(child.itertext()).strip()
        elif tag in ("pubdate", "published", "updated", "date") and not published_raw:
            published_raw = "".join(child.itertext()).strip()
        elif tag == "enclosure":
            if (child.attrib.get("url") or child.attrib.get("href") or "").strip():
                has_audio = True
        elif tag == "link":
            rel = (child.attrib.get("rel") or "").strip().lower()
            href = (child.attrib.get("href") or "").strip()
            if rel == "enclosure" and href:
                has_audio = True
        elif tag == "content":
            # 兼容 media:content 音频直链
            url = (child.attrib.get("url") or "").strip()
            media_type = (child.attrib.get("type") or "").strip().lower()
            if url and (not media_type or media_type.startswith("audio/")):
                has_audio = True
    return {
        "title": title or "未命名节目",
        "published_at": _parse_date_text(published_raw),
        "has_audio": has_audio,
    }


def _looks_like_non_feed_head(head: bytes) -> bool:
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    if not stripped:
        return False
    if not stripped.startswith(b"<"):
        return True
    lower = stripped[:32].lower()
    return lower.startswith(b"<!doctype html") or lower.startswith(b"<html")


def _build_probe_result_from_feedparser(content: bytes, *, feed_url: str, truncated: bool) -> dict:
    parsed_feed = feedparser.parse(content)
    entries = list(parsed_feed.entries or [])
    if not entries and parsed_feed.bozo:
        raise DiscoverManageError("probe_failed", "链接返回的不是可解析的 RSS / Atom 订阅源")
    title = (parsed_feed.feed.get("title") or "").strip() if parsed_feed.feed else ""
    description = (
        parsed_feed.feed.get("subtitle") or parsed_feed.feed.get("description") or ""
    ).strip() if parsed_feed.feed else ""
    if not entries and not title:
        raise DiscoverManageError("probe_failed", "链接返回的不是可解析的 RSS / Atom 订阅源")
    selected = entries[:PROBE_EARLY_STOP_ITEMS] if truncated else entries
    audio_count = sum(1 for entry in selected if _has_audio(entry))
    samples = [
        {
            "title": (entry.get("title") or "未命名节目").strip(),
            "published_at": _entry_published(entry),
            "has_audio": _has_audio(entry),
        }
        for entry in selected[:3]
    ]
    return {
        "feed_url": feed_url,
        "title": title or "未命名节目源",
        "description": description[:240],
        "entry_count": len(selected),
        "audio_entry_count": audio_count,
        "sample_episodes": samples,
        "truncated": truncated,
    }


def _stream_parse_feed(response: httpx.Response, *, feed_url: str) -> dict:
    content_type = (response.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
    if any(content_type.startswith(prefix) for prefix in _REJECTED_CONTENT_PREFIXES):
        raise DiscoverManageError("probe_failed", f"链接返回的是非订阅源媒体类型（{content_type}）")

    parser = ET.XMLPullParser(events=("start", "end"))
    stack: list[str] = []
    root_tag: Optional[str] = None
    feed_title = ""
    feed_description = ""
    entries: list[dict] = []
    fallback_buffer = bytearray()
    total_read = 0
    saw_root_end = False
    early_stopped = False
    xml_broken = False
    checked_head = False

    for chunk in response.iter_bytes(chunk_size=PROBE_CHUNK_SIZE):
        if not chunk:
            continue
        total_read += len(chunk)
        if len(fallback_buffer) < PROBE_FALLBACK_BYTES:
            remaining = PROBE_FALLBACK_BYTES - len(fallback_buffer)
            fallback_buffer.extend(chunk[:remaining])
        if not checked_head and len(fallback_buffer.lstrip(b"\xef\xbb\xbf \t\r\n")) >= 16:
            checked_head = True
            if _looks_like_non_feed_head(bytes(fallback_buffer)):
                raise DiscoverManageError("probe_failed", "链接返回的不是可解析的 RSS / Atom 订阅源")

        if not xml_broken:
            try:
                parser.feed(chunk)
                for event, elem in parser.read_events():
                    tag = _local_tag(elem.tag)
                    if event == "start":
                        if root_tag is None:
                            root_tag = tag
                            if root_tag not in _VALID_FEED_ROOTS:
                                raise DiscoverManageError("probe_failed", "链接返回的不是可解析的 RSS / Atom 订阅源")
                        stack.append(tag)
                    else:
                        parent = stack[-2] if len(stack) >= 2 else ""
                        in_entry = any(ancestor in ("item", "entry") for ancestor in stack[:-1])
                        if not in_entry and parent in ("channel", "feed"):
                            if tag == "title" and not feed_title:
                                feed_title = "".join(elem.itertext()).strip()
                            elif tag in ("description", "subtitle", "tagline") and not feed_description:
                                feed_description = "".join(elem.itertext()).strip()
                        if tag in ("item", "entry") and len(entries) < PROBE_EARLY_STOP_ITEMS:
                            entries.append(_extract_xml_entry(elem))
                            elem.clear()
                        elif not in_entry and parent in ("channel", "feed") and tag not in ("channel", "feed"):
                            elem.clear()
                        if len(stack) == 1:
                            saw_root_end = True
                        if stack:
                            stack.pop()
            except ET.ParseError:
                xml_broken = True

        if not xml_broken and len(entries) >= PROBE_EARLY_STOP_ITEMS:
            early_stopped = not saw_root_end
            break
        if xml_broken and (
            len(fallback_buffer) >= PROBE_FALLBACK_BYTES
            or fallback_buffer.lower().count(b"</item>") >= PROBE_EARLY_STOP_ITEMS
            or fallback_buffer.lower().count(b"</entry>") >= PROBE_EARLY_STOP_ITEMS
        ):
            early_stopped = True
            break
        if total_read >= MAX_PROBE_STREAM_BYTES:
            early_stopped = True
            break

    if total_read == 0:
        raise DiscoverManageError("probe_failed", "RSS 响应内容为空")
    if _looks_like_non_feed_head(bytes(fallback_buffer)):
        raise DiscoverManageError("probe_failed", "链接返回的不是可解析的 RSS / Atom 订阅源")

    if not xml_broken and not early_stopped:
        try:
            parser.close()
            for event, elem in parser.read_events():
                if event == "end":
                    tag = _local_tag(elem.tag)
                    if tag in ("item", "entry") and len(entries) < PROBE_EARLY_STOP_ITEMS:
                        entries.append(_extract_xml_entry(elem))
        except ET.ParseError:
            xml_broken = True

    if xml_broken:
        return _build_probe_result_from_feedparser(
            bytes(fallback_buffer), feed_url=feed_url, truncated=early_stopped
        )

    if root_tag is None:
        raise DiscoverManageError("probe_failed", "链接返回的不是可解析的 RSS / Atom 订阅源")
    if not entries and early_stopped:
        raise DiscoverManageError("probe_failed", "前 2MB 内容内未解析到 RSS / Atom 节目条目")

    audio_count = sum(1 for entry in entries if entry["has_audio"])
    return {
        "feed_url": feed_url,
        "title": feed_title or "未命名节目源",
        "description": feed_description[:240],
        "entry_count": len(entries),
        "audio_entry_count": audio_count,
        "sample_episodes": entries[:3],
        "truncated": early_stopped,
    }


def probe_feed(feed_url: str, *, client: Optional[httpx.Client] = None) -> dict:
    if client is None:
        url = _validate_public_url(feed_url)
    else:
        parsed = urlparse((feed_url or "").strip())
        if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username:
            raise DiscoverManageError("validation_error", "请输入不含凭据的合法 HTTP(S) RSS 链接")
        url = feed_url.strip()

    own_client = client is None
    if client is None:
        client = httpx.Client(timeout=12.0, headers=HTTP_HEADERS, follow_redirects=False)
    try:
        current_url = url
        for _ in range(MAX_REDIRECTS + 1):
            with client.stream("GET", current_url) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("location")
                    if not location:
                        response.raise_for_status()
                        return _stream_parse_feed(response, feed_url=current_url)
                    next_url = str(response.url.join(location))
                    current_url = _validate_public_url(next_url) if own_client else next_url
                    continue
                response.raise_for_status()
                return _stream_parse_feed(response, feed_url=current_url)
        raise DiscoverManageError("probe_failed", "RSS 链接重定向次数过多")
    except DiscoverManageError:
        raise
    except httpx.HTTPError as exc:
        raise DiscoverManageError("probe_failed", f"RSS 链接请求失败: {exc}") from exc
    finally:
        if own_client:
            client.close()


def _policy_response(current: policy_mod.Policy, *, source: str) -> dict:
    default_objs = tuple(current.topics[k] for k in current.default_topics if k in current.topics)
    prompt_preview = (
        policy_mod.prompt_for(current, default_objs)
        if default_objs
        else "当前默认关注主题为空；未单独配置覆盖的节目源将跳过分类。"
    )
    return {
        "policy": policy_mod.serialize(current),
        "source": source,
        "path": str(policy_mod.policy_path()),
        "prompt_preview": prompt_preview,
        "limits": {
            "max_topics": policy_mod.MAX_TOPICS,
            "max_aliases": policy_mod.MAX_ALIASES,
            "max_keywords": policy_mod.MAX_KEYWORDS,
        },
    }


def get_policy() -> dict:
    target = policy_mod.policy_path()
    source = "file" if target.exists() else "fallback"
    try:
        current = policy_mod.load(target)
    except policy_mod.PolicyError as exc:
        raise DiscoverManageError("validation_error", str(exc)) from exc
    return _policy_response(current, source=source)


def save_policy(data: dict) -> dict:
    try:
        saved = policy_mod.save(data)
    except policy_mod.PolicyError as exc:
        raise DiscoverManageError("validation_error", str(exc)) from exc
    except OSError as exc:
        raise DiscoverManageError("internal_error", f"写入策略文件失败: {exc}") from exc
    return _policy_response(saved, source="file")


def dispatch(conn: sqlite3.Connection, command: str, payload: dict, *, now: str) -> dict:
    _require_admin(payload)
    if command == "feeds-list":
        return list_feeds(conn)
    if command == "feed-add":
        return add_feed(
            conn,
            name=payload["name"],
            feed_url=payload["feed_url"],
            show_name=payload.get("show_name"),
            process_existing=bool(payload.get("process_existing", False)),
            now=now,
        )
    if command == "feed-update":
        return update_feed(
            conn,
            feed_id=int(payload["feed_id"]),
            name=payload.get("name"),
            show_name=payload.get("show_name"),
            enabled=payload.get("enabled"),
            now=now,
        )
    if command == "feed-delete":
        return delete_feed(conn, feed_id=int(payload["feed_id"]))
    if command == "feed-search":
        return search_podcasts(payload["query"], limit=int(payload.get("limit", 8)))
    if command == "feed-probe":
        return probe_feed(payload["feed_url"])
    if command == "policy-get":
        return get_policy()
    if command == "policy-save":
        return save_policy(payload["policy"])
    raise DiscoverManageError("not_found", f"未知 discover 管理命令: {command}")
