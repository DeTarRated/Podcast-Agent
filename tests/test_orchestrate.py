"""orchestrate 编排器测试；零真实付费调用、零真实知识库读取。

模拟场景：
- prepare：工作区骨架 + stats 体检 + 知识库命中 + 术语表骨架；幂等重跑不覆盖主代理上下文
- fix：说话人映射 + 别名替换 → 人工修正点保护（phase=transcript_manual_review 重跑只返回待办、不动 en_fix）
- fix --manual-done：split/normalize + remap-log，输出翻译 dispatch 参数
- apply：账本 success 闸门（缺失/intent/failed/unknown 拒绝），译文贴回时间轴，推进 translated 并派发补丁复核
- apply 定点补译：定位重号、漏行、空译文，仅替换坏条目，保留原稿并可幂等恢复
- finalize（补丁协议）：校验账本/哈希/条目数/合法空补丁/同时间区间按 ID 命中，拒绝重复或越界 ID、空译文、时间轴或删除字段、截断输出及篡改基稿；长字幕规模端到端重切分与 provenance；落盘后幂等恢复
- finalize（旧版 SRT 兼容）：已结算旧版对齐 SRT 兼容通过且 apply 保留旧路径；少条、合并、重排、移动时间点或损坏 SRT 拒绝并保留原产物
- 端到端：prepare → 主代理上下文 → fix → 人工修正 → fix --manual-done → seed 翻译账本 → apply → seed 复核账本 → finalize → reviewing
"""
import json
import sqlite3
from pathlib import Path

import pytest

from state import db, episode, ledger, manifest, review_state
from pipeline import orchestrate
from pipeline.download import sha256_file

# 最小合法英文 SRT（两句，含说话人前缀）
SAMPLE_SRT = """1
00:00:01,000 --> 00:00:03,000
[S01] Hello, this is Carragher at Chelsea.

2
00:00:03,500 --> 00:00:05,500
[S02] Yes, Alonso here. Good to see you.
"""


@pytest.fixture()
def conn(tmp_path):
    c = db.connect(tmp_path / "test.db")
    db.init_schema(c)
    yield c
    c.close()


@pytest.fixture()
def ws(tmp_path):
    w = tmp_path / "ws"
    w.mkdir()
    (w / "en.srt").write_text(SAMPLE_SRT, encoding="utf-8")
    return w


def make_episode(conn, ws, *, status="transcribed"):
    ep_id = episode.create(conn, guid="g1", feed="f1", published_at="2026-10-26T15:00:00+00:00")
    episode.set_audio(conn, ep_id, sha256=sha256_file(ws / "en.srt"), duration_secs=10.0)
    episode.update_status(conn, ep_id, status)
    return ep_id


def seed_ledger_success(conn, ep_id, role, purpose):
    ref = f"{role}:{ep_id}:v1"
    ledger.record_intent(conn, episode_id=ep_id, purpose=purpose, provider="deepseek",
                         model="deepseek-flash", usage_basis="phase=intent",
                         amount_est=None, call_ref=ref)
    ledger.record_outcome(conn, ref, status="success",
                          usage_basis="prompt_tokens=100;completion_tokens=50")
    return ref


# ---- prepare ----


def test_prepare_builds_workspace_and_glossary(conn, ws, monkeypatch):
    ep_id = make_episode(conn, ws)
    # 隔离知识库到临时目录并 init 最小库
    kb_home = ws / "kb"
    monkeypatch.setenv("TRANSLATE_SRT_HOME", str(kb_home))
    import subprocess, sys
    subprocess.run([sys.executable, str(orchestrate.KB_TOOLS), "init"],
                   capture_output=True, cwd=str(orchestrate.REPO_ROOT))

    result = orchestrate.cmd_prepare(conn, ep_id, ws, video_date="2026-10-26", domains=[])
    assert result["status"] == "success"
    assert result["phase"] == "initialized"
    assert (ws / "_context" / "hits.json").exists()
    assert (ws / "_context" / "glossary.md").exists()
    assert (ws / "_context" / "logs" / "stats.initial.txt").exists()
    state = orchestrate._load_state(ws)
    assert state["video_date"] == "2026-10-26"
    # 幂等重跑：不改状态
    again = orchestrate.cmd_prepare(conn, ep_id, ws, video_date="2026-10-26", domains=[])
    assert again["phase"] == "initialized"


def test_prepare_requires_transcribed(conn, ws):
    ep_id = make_episode(conn, ws, status="downloaded")
    with pytest.raises(orchestrate.OrchestrateError, match="要求 transcribed"):
        orchestrate.cmd_prepare(conn, ep_id, ws, video_date="2026-10-26", domains=[])


def test_prepare_requires_en_srt(conn, tmp_path):
    empty_ws = tmp_path / "empty"
    empty_ws.mkdir()
    ep_id = episode.create(conn, guid="g2", feed="f1")
    episode.update_status(conn, ep_id, "transcribed")
    with pytest.raises(orchestrate.OrchestrateError, match="英文 SRT"):
        orchestrate.cmd_prepare(conn, ep_id, empty_ws, video_date="2026-10-26", domains=[])


# ---- fix ----


def _prepared(conn, ws, monkeypatch):
    ep_id = make_episode(conn, ws)
    kb_home = ws / "kb"
    monkeypatch.setenv("TRANSLATE_SRT_HOME", str(kb_home))
    import subprocess, sys
    subprocess.run([sys.executable, str(orchestrate.KB_TOOLS), "init"],
                   capture_output=True, cwd=str(orchestrate.REPO_ROOT))
    orchestrate.cmd_prepare(conn, ep_id, ws, video_date="2026-10-26", domains=[])
    # 主代理补上下文
    (ws / "_context" / "brief.md").write_text("访谈节目。风格：口语。", encoding="utf-8")
    (ws / "_context" / "glossary.md").write_text("Chelsea=切尔西", encoding="utf-8")
    return ep_id


def test_fix_reaches_manual_review_and_protects_edits(conn, ws, monkeypatch):
    ep_id = _prepared(conn, ws, monkeypatch)
    result = orchestrate.cmd_fix(conn, ep_id, ws, manual_done=False,
                                 maps=["S01=Carragher", "S02=Alonso"], drop=False,
                                 allow_unmatched=False)
    assert result["phase"] == "transcript_manual_review"
    en_fix = ws / "en_fix.srt"
    assert "Carragher" in en_fix.read_text(encoding="utf-8")

    # 主代理手动修改
    en_fix.write_text(en_fix.read_text(encoding="utf-8") + "\n# manual edit marker\n", encoding="utf-8")
    before = en_fix.read_text(encoding="utf-8")

    # 普通 fix 重跑：只返回待办，不覆盖人工修改
    again = orchestrate.cmd_fix(conn, ep_id, ws, manual_done=False, maps=[], drop=False,
                                allow_unmatched=False)
    assert again["phase"] == "transcript_manual_review"
    assert again["next_action"] == "main_transcript_fix"
    assert en_fix.read_text(encoding="utf-8") == before, "人工修改不得被覆盖"


def test_fix_requires_filled_context(conn, ws, monkeypatch):
    ep_id = make_episode(conn, ws)
    kb_home = ws / "kb"
    monkeypatch.setenv("TRANSLATE_SRT_HOME", str(kb_home))
    import subprocess, sys
    subprocess.run([sys.executable, str(orchestrate.KB_TOOLS), "init"],
                   capture_output=True, cwd=str(orchestrate.REPO_ROOT))
    orchestrate.cmd_prepare(conn, ep_id, ws, video_date="2026-10-26", domains=[])
    # 不填 brief/glossary，直接 fix 应失败
    with pytest.raises(orchestrate.OrchestrateError, match="brief.md 未填实"):
        orchestrate.cmd_fix(conn, ep_id, ws, manual_done=False, maps=["S01=Carragher"],
                            drop=False, allow_unmatched=False)


def test_fix_manual_done_emits_translate_dispatch(conn, ws, monkeypatch):
    ep_id = _prepared(conn, ws, monkeypatch)
    orchestrate.cmd_fix(conn, ep_id, ws, manual_done=False,
                        maps=["S01=Carragher", "S02=Alonso"], drop=False, allow_unmatched=False)
    result = orchestrate.cmd_fix(conn, ep_id, ws, manual_done=True, maps=[], drop=False,
                                 allow_unmatched=True)
    assert result["phase"] == "ready_for_translate"
    assert result["dispatch"]["role"] == "translate"
    assert result["dispatch"]["callRef"] == f"translate:{ep_id}:v1"
    assert result["dispatch"]["inputPath"].endswith("en_fix.srt")
    assert result["dispatch"]["outputPath"].endswith("en_zh.txt")


# ---- apply ----


def _ready_for_translate(conn, ws, monkeypatch):
    ep_id = _prepared(conn, ws, monkeypatch)
    orchestrate.cmd_fix(conn, ep_id, ws, manual_done=False,
                        maps=["S01=Carragher", "S02=Alonso"], drop=False, allow_unmatched=False)
    orchestrate.cmd_fix(conn, ep_id, ws, manual_done=True, maps=[], drop=False, allow_unmatched=True)
    return ep_id


def test_apply_rejects_without_ledger(conn, ws, monkeypatch):
    ep_id = _ready_for_translate(conn, ws, monkeypatch)
    (ws / "en_zh.txt").write_text("1\t你好\n2\t是的\n", encoding="utf-8")
    with pytest.raises(orchestrate.OrchestrateError, match="账本不存在"):
        orchestrate.cmd_apply(conn, ep_id, ws)


def test_apply_rejects_non_success_ledger(conn, ws, monkeypatch):
    ep_id = _ready_for_translate(conn, ws, monkeypatch)
    (ws / "en_zh.txt").write_text("1\t你好\n2\t是的\n", encoding="utf-8")
    ref = f"translate:{ep_id}:v1"
    ledger.record_intent(conn, episode_id=ep_id, purpose="translate", provider="deepseek",
                         model="deepseek-flash", usage_basis="x", amount_est=None, call_ref=ref)
    with pytest.raises(orchestrate.OrchestrateError, match="要求 success"):
        orchestrate.cmd_apply(conn, ep_id, ws)


def test_apply_success_advances_to_translated(conn, ws, monkeypatch):
    ep_id = _ready_for_translate(conn, ws, monkeypatch)
    (ws / "en_zh.txt").write_text("1\t[卡拉格] 你好，这里是切尔西。\n2\t[阿隆索] 是的，很高兴见到你。\n",
                                  encoding="utf-8")
    seed_ledger_success(conn, ep_id, "translate", "translate")
    result = orchestrate.cmd_apply(conn, ep_id, ws)
    assert result["status"] == "success"
    assert result["phase"] == "translated"
    assert episode.get(conn, ep_id)["status"] == "translated"
    assert (ws / "en_zh.srt").exists()
    assert result["dispatch"]["role"] == "review"
    assert result["dispatch"]["outputPath"].endswith("en_zh_review.patch.json")


def test_apply_repairs_only_invalid_translation_entries(conn, ws, monkeypatch):
    ep_id = _ready_for_translate(conn, ws, monkeypatch)
    en_fix = ws / "en_fix.srt"
    en_fix.write_text(SAMPLE_SRT + "\n3\n00:00:06,000 --> 00:00:08,000\nTake care.\n"
                      "\n4\n00:00:09,000 --> 00:00:10,000\nSee you soon.\n", encoding="utf-8")
    raw = "1\t重号的译文\n1\t另一条重号译文\n3\t保留这条\n4\t\n"
    (ws / "en_zh.txt").write_text(raw, encoding="utf-8")
    seed_ledger_success(conn, ep_id, "translate", "translate")

    with pytest.raises(orchestrate.OrchestrateError, match=r"_context/logs/apply.txt.*repairEntries") as error:
        orchestrate.cmd_apply(conn, ep_id, ws)
    details = json.loads(str(error.value).split("：", 1)[1])
    assert [row["index"] for row in details["repairEntries"]] == [1, 2, 4]
    assert details["repairEntries"][-1]["source"] == "See you soon."
    assert episode.get(conn, ep_id)["status"] == "transcribed"
    assert not (ws / "en_zh.srt").exists()

    repair = [{"index": 1, "text": "你好"}, {"index": 2, "text": "很高兴见到你"},
              {"index": 4, "text": "回头见"}]
    for invalid in (repair[:-1], [*repair, {"index": 3, "text": "不能改这一条"}],
                    [*repair[:-1], {"index": 4, "text": "。"}]):
        with pytest.raises(orchestrate.OrchestrateError, match="补译必须"):
            orchestrate.cmd_apply(conn, ep_id, ws, repairs=invalid)
        assert not (ws / "en_zh.srt").exists()
        assert episode.get(conn, ep_id)["status"] == "transcribed"

    result = orchestrate.cmd_apply(conn, ep_id, ws, repairs=repair)
    assert result["dispatch"]["role"] == "review"
    assert episode.get(conn, ep_id)["status"] == "translated"
    patched = (ws / "en_zh.srt").read_text(encoding="utf-8")
    assert "00:00:06,000 --> 00:00:08,000\n保留这条" in patched
    assert "00:00:09,000 --> 00:00:10,000\n回头见" in patched
    assert (ws / "en_zh.txt").read_text(encoding="utf-8") == raw
    assert orchestrate.cmd_apply(conn, ep_id, ws)["dispatch"] == result["dispatch"]
    assert (ws / "en_zh.srt").read_text(encoding="utf-8") == patched
    assert conn.execute("SELECT COUNT(*) FROM ledger WHERE episode_id=?", (ep_id,)).fetchone()[0] == 1


# ---- finalize ----


def _translated(conn, ws, monkeypatch):
    ep_id = _ready_for_translate(conn, ws, monkeypatch)
    (ws / "en_zh.txt").write_text("1\t[卡拉格] 你好。\n2\t[阿隆索] 是的。\n", encoding="utf-8")
    seed_ledger_success(conn, ep_id, "translate", "translate")
    orchestrate.cmd_apply(conn, ep_id, ws)
    return ep_id


def _write_review_patch(ws, edits, *, base_sha=None, entry_count=None, extra=None):
    en_zh = ws / "en_zh.srt"
    blocks = [b for b in en_zh.read_text(encoding="utf-8").strip().split("\n\n") if b.strip()]
    payload = {
        "format": "subtitle_review_patch",
        "version": 1,
        "base_sha256": base_sha if base_sha is not None else sha256_file(en_zh),
        "entry_count": entry_count if entry_count is not None else len(blocks),
        "edits": edits,
    }
    if extra:
        payload.update(extra)
    patch_path = ws / "en_zh_review.patch.json"
    patch_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return patch_path


def test_finalize_requires_review_ledger(conn, ws, monkeypatch):
    ep_id = _translated(conn, ws, monkeypatch)
    _write_review_patch(ws, [])
    (ws / "_context" / "review_notes.md").write_text("| 条目 | 类型 | 说明 |\n", encoding="utf-8")
    with pytest.raises(orchestrate.OrchestrateError, match="账本不存在"):
        orchestrate.cmd_finalize(conn, ep_id, ws)


def test_finalize_success_advances_to_reviewing(conn, ws, monkeypatch):
    ep_id = _translated(conn, ws, monkeypatch)
    _write_review_patch(ws, [{"id": 1, "text": "卡拉格: 你好啊。"}])
    (ws / "_context" / "review_notes.md").write_text("| 条目 | 类型 | 说明 |\n", encoding="utf-8")
    seed_ledger_success(conn, ep_id, "review", "review")
    result = orchestrate.cmd_finalize(conn, ep_id, ws)
    assert result["status"] == "success"
    assert result["phase"] == "reviewing"
    assert episode.get(conn, ep_id)["status"] == "reviewing"
    current = review_state.current_for(conn, ep_id)
    assert current["status"] == "reviewing"
    assert current["variant"] == "split"
    assert current["auto_approve_paused"] == 0
    assert current["auto_approve_at"] is not None
    fixed = (ws / "en_zh_fix.srt").read_text(encoding="utf-8")
    assert "00:00:01,000 --> 00:00:03,000\n卡拉格: 你好啊" in fixed
    assert "00:00:03,500 --> 00:00:05,500\n(阿隆索) 是的" in fixed
    assert (ws / "en_zh_split.srt").exists()
    assert (ws / "_context" / "logs" / "provenance.fix.txt").exists()


def test_finalize_requires_review_notes(conn, ws, monkeypatch):
    ep_id = _translated(conn, ws, monkeypatch)
    _write_review_patch(ws, [])
    seed_ledger_success(conn, ep_id, "review", "review")
    with pytest.raises(orchestrate.OrchestrateError, match="review_notes"):
        orchestrate.cmd_finalize(conn, ep_id, ws)


def test_finalize_patch_hits_distinct_ids_with_identical_timestamps(conn, ws, monkeypatch):
    """相同时间区间的不同条目通过 ID 分别命中，保留原起止时间、顺序与其余译文。"""
    same_span_en = (
        "1\n00:00:01,000 --> 00:00:03,000\n[S01] Opening line.\n\n"
        "2\n00:00:03,500 --> 00:00:05,500\n[S01] First speaker at same span.\n\n"
        "3\n00:00:03,500 --> 00:00:05,500\n[S02] Second speaker at same span.\n"
    )
    (ws / "en.srt").write_text(same_span_en, encoding="utf-8")
    ep_id = _ready_for_translate(conn, ws, monkeypatch)
    (ws / "en_zh.txt").write_text(
        "1\t卡拉格: 开场白\n2\t卡拉格: 同区间甲\n3\t阿隆索: 同区间乙\n",
        encoding="utf-8",
    )
    seed_ledger_success(conn, ep_id, "translate", "translate")
    orchestrate.cmd_apply(conn, ep_id, ws)
    _write_review_patch(ws, [{"id": 3, "text": "阿隆索: 同区间乙修正"}])
    (ws / "_context" / "review_notes.md").write_text("修正条目 3\n", encoding="utf-8")
    seed_ledger_success(conn, ep_id, "review", "review")

    result = orchestrate.cmd_finalize(conn, ep_id, ws)
    assert result["phase"] == "reviewing"
    fixed = (ws / "en_zh_fix.srt").read_text(encoding="utf-8")
    assert (
        "1\n00:00:01,000 --> 00:00:03,000\n卡拉格: 开场白\n\n"
        "2\n00:00:03,500 --> 00:00:05,500\n卡拉格: 同区间甲\n\n"
        "3\n00:00:03,500 --> 00:00:05,500\n阿隆索: 同区间乙修正\n"
    ) == fixed


def test_finalize_accepts_empty_patch_and_is_idempotent_on_retry(conn, ws, monkeypatch):
    """合法空补丁通过；落盘后重复 finalize 幂等且不新增账本调用。"""
    ep_id = _translated(conn, ws, monkeypatch)
    _write_review_patch(ws, [])
    (ws / "_context" / "review_notes.md").write_text("无须修改\n", encoding="utf-8")
    seed_ledger_success(conn, ep_id, "review", "review")

    first = orchestrate.cmd_finalize(conn, ep_id, ws)
    first_fix = (ws / "en_zh_fix.srt").read_text(encoding="utf-8")
    first_split = (ws / "en_zh_split.srt").read_text(encoding="utf-8")
    assert first["phase"] == "reviewing"
    assert first_fix == (ws / "en_zh.srt").read_text(encoding="utf-8")

    # 模拟崩溃或重复调用 finalize：直接复用落盘补丁，不新增付费账本
    second = orchestrate.cmd_finalize(conn, ep_id, ws)
    assert second["phase"] == "reviewing"
    assert (ws / "en_zh_fix.srt").read_text(encoding="utf-8") == first_fix
    assert (ws / "en_zh_split.srt").read_text(encoding="utf-8") == first_split
    assert conn.execute("SELECT COUNT(*) FROM ledger WHERE episode_id=?", (ep_id,)).fetchone()[0] == 2


def test_finalize_rejects_invalid_corrupted_and_wrong_version_patches(conn, ws, monkeypatch):
    """非法、截断、错版本、重 ID、越界 ID、空译文及尝试改时间轴/删条的补丁均拒绝且不推进 reviewing。"""
    ep_id = _translated(conn, ws, monkeypatch)
    (ws / "_context" / "review_notes.md").write_text("说明\n", encoding="utf-8")
    seed_ledger_success(conn, ep_id, "review", "review")
    en_zh_sha = sha256_file(ws / "en_zh.srt")
    patch_path = ws / "en_zh_review.patch.json"

    bad_cases = [
        "",  # 空文件
        '{"format":"subtitle_review_patch","version":1,"base_sha256":"' + en_zh_sha + '"',  # 截断
        '```json\n{"format":"subtitle_review_patch","version":1,"base_sha256":"' + en_zh_sha + '","entry_count":2,"edits":[]}',  # 未闭合
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": "0" * 64, "entry_count": 2, "edits": []}),  # 错版本哈希
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": en_zh_sha, "entry_count": 1, "edits": []}),  # 错条目数
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": en_zh_sha, "entry_count": 2, "edits": [{"id": 1, "text": "甲"}, {"id": 1, "text": "乙"}]}),  # 重复 ID
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": en_zh_sha, "entry_count": 2, "edits": [{"id": 3, "text": "越界"}]}),  # 未知 ID
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": en_zh_sha, "entry_count": 2, "edits": [{"id": 1, "text": "卡拉格: 。"}]}),  # 空译文（仅说话人前缀+标点）
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": en_zh_sha, "entry_count": 2, "edits": [{"id": 1, "text": "。"}]}),  # 空译文（纯标点）
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": en_zh_sha, "entry_count": 2, "edits": [{"id": 1, "text": "改时间", "start": 0, "end": 5000}]}),  # 改时间轴
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": en_zh_sha, "entry_count": 2, "edits": [{"id": 1, "text": "删条", "delete": True}]}),  # 删条
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": en_zh_sha, "entry_count": 2, "edits": [{"id": 1, "text": "行一\n00:00:01,000 --> 00:00:02,000\n行二"}]}),  # 换行/时间轴注入
    ]
    for payload in bad_cases:
        patch_path.write_text(payload, encoding="utf-8")
        with pytest.raises(orchestrate.OrchestrateError, match="复核补丁校验失败"):
            orchestrate.cmd_finalize(conn, ep_id, ws)
        assert patch_path.read_text(encoding="utf-8") == payload
        assert not (ws / "en_zh_fix.srt").exists()
        assert episode.get(conn, ep_id)["status"] == "translated"


def test_finalize_rejects_tampered_base_draft(conn, ws, monkeypatch):
    """派发复核后若 en_zh.srt 被改写，finalize 应因版本不匹配拒绝。"""
    ep_id = _translated(conn, ws, monkeypatch)
    _write_review_patch(ws, [])
    (ws / "_context" / "review_notes.md").write_text("说明\n", encoding="utf-8")
    seed_ledger_success(conn, ep_id, "review", "review")
    (ws / "en_zh.srt").write_text(
        (ws / "en_zh.srt").read_text(encoding="utf-8").replace("你好", "被改写"),
        encoding="utf-8",
    )
    with pytest.raises(orchestrate.OrchestrateError, match="版本不一致"):
        orchestrate.cmd_finalize(conn, ep_id, ws)
    assert episode.get(conn, ep_id)["status"] == "translated"


def test_finalize_long_subtitle_scale_end_to_end(conn, ws, monkeypatch):
    """长字幕规模（1424 条）走正常 apply → 补丁 → finalize → resplit → provenance。"""
    total = 1424
    en_blocks = []
    zh_lines = []
    for i in range(1, total + 1):
        start_s = (i - 1) * 3
        end_s = start_s + 2
        sh, rem = divmod(start_s, 3600)
        sm, ss = divmod(rem, 60)
        eh, rem = divmod(end_s, 3600)
        em, es = divmod(rem, 60)
        en_blocks.append(f"{i}\n{sh:02d}:{sm:02d}:{ss:02d},000 --> {eh:02d}:{em:02d}:{es:02d},500\nSentence number {i}.")
        zh_lines.append(f"{i}\t这是第 {i} 条需要重切分的长字幕译文内容用于验证长节目复核流程的稳定性")
    (ws / "en.srt").write_text("\n\n".join(en_blocks) + "\n", encoding="utf-8")
    ep_id = _prepared(conn, ws, monkeypatch)
    orchestrate.cmd_fix(conn, ep_id, ws, manual_done=False, maps=[], drop=False, allow_unmatched=False)
    orchestrate.cmd_fix(conn, ep_id, ws, manual_done=True, maps=[], drop=False, allow_unmatched=True)
    (ws / "en_zh.txt").write_text("\n".join(zh_lines) + "\n", encoding="utf-8")
    seed_ledger_success(conn, ep_id, "translate", "translate")
    applied = orchestrate.cmd_apply(conn, ep_id, ws)
    assert applied["dispatch"]["outputPath"].endswith("en_zh_review.patch.json")

    edits = [{"id": idx, "text": f"这是第 {idx} 条复核修正后的长字幕译文内容确保时间轴完全来自基稿"} for idx in (1, 500, 1275, 1424)]
    _write_review_patch(ws, edits)
    (ws / "_context" / "review_notes.md").write_text("抽查修正 4 条\n", encoding="utf-8")
    seed_ledger_success(conn, ep_id, "review", "review")

    result = orchestrate.cmd_finalize(conn, ep_id, ws)
    assert result["phase"] == "reviewing"
    assert episode.get(conn, ep_id)["status"] == "reviewing"
    fixed_blocks = [b for b in (ws / "en_zh_fix.srt").read_text(encoding="utf-8").strip().split("\n\n") if b.strip()]
    split_blocks = [b for b in (ws / "en_zh_split.srt").read_text(encoding="utf-8").strip().split("\n\n") if b.strip()]
    assert len(fixed_blocks) == total
    assert len(split_blocks) > total
    assert "第 1275 条复核修正后" in fixed_blocks[1274]
    assert "第 1274 条需要重切分" in fixed_blocks[1273]
    assert "00:00:00,000 --> 00:00:02,500" in fixed_blocks[0]


def test_finalize_legacy_srt_compat_and_rejects_timeline_tampering(conn, ws, monkeypatch):
    """兼容已结算旧版对齐 SRT；对旧版少条、合并、重排、移动时间点均拒绝并保留原产物。"""
    ep_id = _translated(conn, ws, monkeypatch)
    # 模拟旧协议工作区：无 review_protocol 字段，只有 en_zh_fix.srt 且账本已 success
    state = orchestrate._load_state(ws)
    state.pop("review_protocol", None)
    orchestrate._save_state(ws, state)
    seed_ledger_success(conn, ep_id, "review", "review")
    (ws / "_context" / "review_notes.md").write_text("旧版复核说明\n", encoding="utf-8")

    en_zh_text = (ws / "en_zh.srt").read_text(encoding="utf-8")
    legacy_srt = ws / "en_zh_fix.srt"

    # 复现模型少条、合并、重排、移动时间点 → 全部拒绝且保留原文件不推进 reviewing
    tampered_samples = [
        "1\n00:00:01,000 --> 00:00:03,000\n[卡拉格] 少了一条\n",  # 少条
        "1\n00:00:01,000 --> 00:00:05,500\n[卡拉格] 合并两条\n",  # 合并
        "1\n00:00:03,500 --> 00:00:05,500\n[阿隆索] 重排到第一条\n\n2\n00:00:01,000 --> 00:00:03,000\n[卡拉格] 重排到第二条\n",  # 重排
        "1\n00:00:01,000 --> 00:00:03,200\n[卡拉格] 移动结束时间\n\n2\n00:00:03,500 --> 00:00:05,500\n[阿隆索] 是的\n",  # 移动时间点
    ]
    for bad in tampered_samples:
        legacy_srt.write_text(bad, encoding="utf-8")
        with pytest.raises(orchestrate.OrchestrateError, match="旧版复核稿校验失败"):
            orchestrate.cmd_finalize(conn, ep_id, ws)
        assert legacy_srt.read_text(encoding="utf-8") == bad, "损坏或非法旧版产物应原样保留"
        assert episode.get(conn, ep_id)["status"] == "translated"

    # 对齐的旧版 SRT：apply 续跑保持旧路径，finalize 兼容通过
    legacy_srt.write_text(en_zh_text.replace("你好", "你好（旧版对齐复核）"), encoding="utf-8")
    reapplied = orchestrate.cmd_apply(conn, ep_id, ws)
    assert reapplied["dispatch"]["outputPath"].endswith("en_zh_fix.srt")
    assert orchestrate._load_state(ws)["review_protocol"] == "legacy_srt"
    finalized = orchestrate.cmd_finalize(conn, ep_id, ws)
    assert finalized["phase"] == "reviewing"
    assert episode.get(conn, ep_id)["status"] == "reviewing"
    assert "你好(旧版对齐复核)" in legacy_srt.read_text(encoding="utf-8") or "你好（旧版对齐复核）" in legacy_srt.read_text(encoding="utf-8")


def test_review_call_ref_versions_only_with_explicit_retry(conn, monkeypatch):
    """复核 callRef：缺失即 v1；成功固定复用；未成功时仅显式授权才换代。"""
    from pipeline import orchestrate

    episode_id = episode.create(conn, guid="review-version", feed="f")
    v1 = f"review:{episode_id}:v1"
    assert orchestrate._review_call_ref(conn, episode_id) == v1

    # v1 已成功 → 固定复用 v1（去重，不重复付费）
    ledger.record_intent(
        conn, episode_id=episode_id, purpose="review", provider="p", model="m",
        usage_basis="b", amount_est=0.1, call_ref=v1, request_started=True,
    )
    ledger.record_outcome(conn, v1, status="success", amount_est=0.1)
    monkeypatch.setenv("PODCAST_REVIEW_RETRY_AFTER_UNKNOWN", "1")
    assert orchestrate._review_call_ref(conn, episode_id) == v1

    # 另一期：v1 未知 → 未授权时仍 v1（失败关闭）；授权后换代 v2
    other = episode.create(conn, guid="review-version-2", feed="f")
    ov1 = f"review:{other}:v1"
    ledger.record_intent(
        conn, episode_id=other, purpose="review", provider="p", model="m",
        usage_basis="b", amount_est=0.2, call_ref=ov1, request_started=True,
    )
    ledger.record_outcome(conn, ov1, status="unknown")
    monkeypatch.delenv("PODCAST_REVIEW_RETRY_AFTER_UNKNOWN", raising=False)
    assert orchestrate._review_call_ref(conn, other) == ov1
    monkeypatch.setenv("PODCAST_REVIEW_RETRY_AFTER_UNKNOWN", "1")
    assert orchestrate._review_call_ref(conn, other) == f"review:{other}:v2"
