"""发现层管理服务测试；网络请求均使用 httpx.MockTransport，零真实外网调用。

模拟场景：
- RSS 源新增、编辑名称、停用与重新启用，重复 feed_url 报 conflict
- Apple Podcasts 搜索结果解析与 feedUrl 去重
- RSS 链接探测流式早停解析：小源全量统计、超大源（>5MB / 上千期）读完前几条立即停流不 OOM、Atom 与略畸形 XML 容错回退、HTML/音频/SSRF 拒绝
- 发现策略 fallback 读取、合法策略原子落盘与提示词预览、非法策略校验拒绝
- 非管理员角色经 dispatch 调用被 forbidden 拦截
"""
from __future__ import annotations

import json

import httpx
import pytest

from discover import manage, policy
from state import db

SAMPLE_RSS = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel>
  <title>Sky Sports Premier League</title>
  <description>Premier League analysis</description>
  <item>
    <title>Chelsea Midfield Breakdown</title>
    <guid>ep-1</guid>
    <pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate>
    <enclosure url="https://cdn.example/ep1.mp3" type="audio/mpeg" length="1024"/>
  </item>
  <item>
    <title>Text Only Announcement</title>
    <guid>ep-2</guid>
  </item>
</channel></rss>
"""


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "discover_manage.db")
    db.init_schema(connection)
    yield connection
    connection.close()


def test_feed_crud_and_duplicate_conflict(conn):
    created = manage.add_feed(
        conn,
        name="Sky Sports PL",
        feed_url="https://feeds.captivate.fm/sky-sports-premierleague/",
        show_name="Sky Sports",
        now="2026-12-01T00:00:00+00:00",
    )["feed"]
    assert created["enabled"] is True
    assert created["bootstrap_pending"] is True

    with pytest.raises(manage.DiscoverManageError) as dup:
        manage.add_feed(conn, name="Dup", feed_url="https://feeds.captivate.fm/sky-sports-premierleague/")
    assert dup.value.code == "conflict"

    updated = manage.update_feed(
        conn, feed_id=created["id"], name="Sky Sports Premier League", enabled=False, now="2026-12-01T01:00:00+00:00"
    )["feed"]
    assert updated["name"] == "Sky Sports Premier League"
    assert updated["enabled"] is False

    reenabled = manage.update_feed(conn, feed_id=created["id"], enabled=True)["feed"]
    assert reenabled["enabled"] is True

    listed = manage.list_feeds(conn)
    assert listed["count"] == 1
    assert listed["items"][0]["candidate_count"] == 0


def test_delete_feed_cleans_candidates_and_policy_but_preserves_episodes(conn, tmp_path, monkeypatch):
    target = tmp_path / "interest-policy.json"
    monkeypatch.setenv(policy.POLICY_ENV, str(target))
    created = manage.add_feed(
        conn, name="Temp Feed", feed_url="https://feeds.example.com/temp.xml", now="2026-12-01T00:00:00+00:00"
    )["feed"]
    fid = created["id"]
    with conn:
        ep_id = conn.execute(
            "INSERT INTO episode (guid, feed, title, status) VALUES ('g-1', ?, 'Saved Ep', 'delivered')",
            (created["feed_url"],),
        ).lastrowid
        conn.execute(
            "INSERT INTO discovery_candidate (feed_id, guid, title, status, episode_id) VALUES (?, 'g-1', 'Saved Ep', 'enqueued', ?)",
            (fid, ep_id),
        )
    manage.save_policy(
        {
            "version": 1,
            "scope": "男子一线队",
            "unknown_is_relevant": True,
            "topics": {"chelsea": {"label": "Chelsea", "aliases": ["切尔西"]}},
            "default_topics": ["chelsea"],
            "feeds": {str(fid): ["chelsea"]},
            "prefilter": {"exclude_keywords": []},
        }
    )

    removed = manage.delete_feed(conn, feed_id=fid)
    assert removed["feed_id"] == fid
    assert removed["deleted_candidates"] == 1
    assert manage.list_feeds(conn)["count"] == 0
    # 已存在的 Episode 完整保留
    assert conn.execute("SELECT COUNT(*) FROM episode WHERE id = ?", (ep_id,)).fetchone()[0] == 1
    # 策略中已同步清理失效 feed_id 覆盖
    assert str(fid) not in json.loads(target.read_text(encoding="utf-8"))["feeds"]

    with pytest.raises(manage.DiscoverManageError) as missing:
        manage.delete_feed(conn, feed_id=fid)
    assert missing.value.code == "not_found"


def test_search_podcasts_parses_and_dedupes():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["term"] == "Sky Sports"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "collectionName": "Sky Sports Premier League",
                        "artistName": "Sky Sports",
                        "feedUrl": "https://feeds.captivate.fm/sky-sports-premierleague/",
                        "artworkUrl100": "https://img.example/1.jpg",
                        "primaryGenreName": "Football",
                        "trackCount": 420,
                    },
                    {
                        "collectionName": "Duplicate Feed",
                        "feedUrl": "https://feeds.captivate.fm/sky-sports-premierleague/",
                    },
                    {"collectionName": "No Feed URL"},
                ]
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    res = manage.search_podcasts("Sky Sports", client=client)
    assert res["count"] == 1
    assert res["items"][0]["name"] == "Sky Sports Premier League"
    assert res["items"][0]["track_count"] == 420


def test_probe_feed_parses_rss_and_blocks_ssrf():
    client = httpx.Client(transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=SAMPLE_RSS)))
    probed = manage.probe_feed("https://feeds.example.com/pl.xml", client=client)
    assert probed["title"] == "Sky Sports Premier League"
    assert probed["entry_count"] == 2
    assert probed["audio_entry_count"] == 1
    assert probed["truncated"] is False
    assert probed["sample_episodes"][0]["has_audio"] is True
    assert probed["sample_episodes"][1]["has_audio"] is False

    for bad_url in ("http://localhost:8787/rss", "http://127.0.0.1/feed.xml", "http://169.254.169.254/latest"):
        with pytest.raises(manage.DiscoverManageError) as exc:
            manage.probe_feed(bad_url)
        assert exc.value.code == "validation_error"


def test_probe_feed_streams_and_stops_early_on_huge_rss():
    """超大 RSS（模拟 >6MB、上千期）在读完前几条后立刻停流，不消费全部响应体。"""
    chunks_sent = 0
    padding = "A" * 4000

    class HugeRssStream(httpx.SyncByteStream):
        def __iter__(self):
            nonlocal chunks_sent
            header = (
                b'<?xml version="1.0" encoding="UTF-8"?>'
                b'<rss version="2.0"><channel>'
                b'<title>NFL: Good Morning Football</title>'
                b'<description>Daily football show</description>'
            )
            chunks_sent += 1
            yield header
            for idx in range(2000):
                item = (
                    f"<item><title>Episode {idx + 1}</title>"
                    f"<pubDate>Thu, 03 Dec 2026 10:00:00 GMT</pubDate>"
                    f"<description>{padding}</description>"
                    f'<enclosure url="https://cdn.example/ep{idx + 1}.mp3" type="audio/mpeg"/></item>'
                ).encode("utf-8")
                chunks_sent += 1
                yield item
            yield b"</channel></rss>"

    client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, headers={"content-type": "application/xml"}, stream=HugeRssStream())
        )
    )
    probed = manage.probe_feed("https://www.omnycontent.com/d/playlist/example/podcast.rss", client=client)
    assert probed["title"] == "NFL: Good Morning Football"
    assert probed["truncated"] is True
    assert probed["entry_count"] == manage.PROBE_EARLY_STOP_ITEMS
    assert probed["audio_entry_count"] == manage.PROBE_EARLY_STOP_ITEMS
    assert len(probed["sample_episodes"]) == 3
    assert probed["sample_episodes"][0]["title"] == "Episode 1"
    # 远早于 2000 期就已停止读取流
    assert chunks_sent < 30


def test_probe_feed_handles_atom_malformed_xml_and_rejects_html_or_audio():
    atom_xml = b"""<?xml version="1.0" encoding="utf-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Atom Show</title>
      <subtitle>Atom subtitle</subtitle>
      <entry>
        <title>Atom Ep 1</title>
        <updated>2026-12-01T12:00:00Z</updated>
        <link rel="enclosure" type="audio/mpeg" href="https://cdn.example/a1.mp3"/>
      </entry>
    </feed>
    """
    atom_client = httpx.Client(transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=atom_xml)))
    atom_res = manage.probe_feed("https://feeds.example.com/atom.xml", client=atom_client)
    assert atom_res["title"] == "Atom Show"
    assert atom_res["entry_count"] == 1
    assert atom_res["audio_entry_count"] == 1
    assert atom_res["truncated"] is False

    # 含未转义 & 的畸形 RSS 走 feedparser 容错回退
    sloppy_rss = (
        b'<?xml version="1.0"?><rss version="2.0"><channel>'
        b"<title>Chelsea & Arsenal Show</title>"
        b"<item><title>Match Review & Preview</title>"
        b'<enclosure url="https://cdn.example/m1.mp3" type="audio/mpeg"/></item>'
        b"</channel></rss>"
    )
    sloppy_client = httpx.Client(transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=sloppy_rss)))
    sloppy_res = manage.probe_feed("https://feeds.example.com/sloppy.xml", client=sloppy_client)
    assert sloppy_res["entry_count"] == 1
    assert sloppy_res["audio_entry_count"] == 1

    # HTML 页面与音频流立刻被拒
    html_client = httpx.Client(
        transport=httpx.MockTransport(lambda _req: httpx.Response(200, content=b"<!DOCTYPE html><html><body>Hi</body></html>"))
    )
    with pytest.raises(manage.DiscoverManageError) as html_exc:
        manage.probe_feed("https://example.com/not-a-feed", client=html_client)
    assert html_exc.value.code == "probe_failed"

    audio_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, headers={"content-type": "audio/mpeg"}, content=b"\xff\xfb" * 100)
        )
    )
    with pytest.raises(manage.DiscoverManageError) as audio_exc:
        manage.probe_feed("https://cdn.example.com/episode.mp3", client=audio_client)
    assert audio_exc.value.code == "probe_failed"


def test_policy_get_save_and_validation(tmp_path, monkeypatch):
    target = tmp_path / "interest-policy.json"
    monkeypatch.setenv(policy.POLICY_ENV, str(target))
    monkeypatch.delenv(policy.DEFAULT_TOPICS_ENV, raising=False)

    initial = manage.get_policy()
    assert initial["source"] == "fallback"
    assert "Chelsea" in initial["prompt_preview"]

    payload = {
        "version": 1,
        "scope": "男子一线队",
        "unknown_is_relevant": True,
        "topics": {
            "chelsea": {"label": "Chelsea 男子足球队", "aliases": ["切尔西", "Blues"]},
            "man-utd": {"label": "Manchester United 男子足球队", "aliases": ["曼联"]},
        },
        "default_topics": ["chelsea", "man-utd"],
        "feeds": {"1": ["chelsea"], "2": []},
        "prefilter": {"exclude_keywords": ["rugby", "Formula 1"]},
    }
    saved = manage.save_policy(payload)
    assert saved["source"] == "file"
    assert target.exists()
    assert "切尔西" in saved["prompt_preview"]
    assert "曼联" in saved["prompt_preview"]
    assert json.loads(target.read_text(encoding="utf-8"))["feeds"] == {"1": ["chelsea"], "2": []}

    with pytest.raises(manage.DiscoverManageError) as bad:
        manage.save_policy({"version": 1, "topics": {}})
    assert bad.value.code == "validation_error"


def test_dispatch_forbids_non_admin_user(conn):
    with pytest.raises(manage.DiscoverManageError) as exc:
        manage.dispatch(conn, "feeds-list", {"_user_id": 7, "_user_role": "viewer"}, now="2026-12-01T00:00:00+00:00")
    assert exc.value.code == "forbidden"
