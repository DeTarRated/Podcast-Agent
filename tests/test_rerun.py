"""局部驳回重跑编排测试；翻译／复核均为 faux 产物与模拟账本，零真实付费调用。

模拟场景：
- prepare 按时间范围生成局部源稿与 call_ref，空范围不派发
- apply-translate 对缺失／intent／failed／unknown 账本拒绝，成功后只合并范围内模型产物并派发结构化补丁复核
- finalize（补丁协议）：校验复核账本、合法补丁与合法空补丁、越界/重复 ID、错版本、空译文、时间轴字段与截断输出，override 跨重跑保留并重新送审
- finalize（旧版 SRT 兼容）：对齐旧版局部 SRT 兼容通过；越界、少条、区间内改时间点、重排均拒绝并保留原产物
- split 变体执行 resplit 与 provenance，completed 请求幂等返回
"""
import json
from pathlib import Path

import pytest

from pipeline import rerun
from pipeline.download import sha256_file
from review import service
from state import db, episode, ledger, manifest, review_state

START = "2026-11-01T12:00:00+00:00"
LATER = "2026-11-01T13:00:00+00:00"
SOURCE = """1
00:00:01,000 --> 00:00:03,000
Hello world

2
00:00:04,000 --> 00:00:06,000
Next sentence
"""
REVIEW = """1
00:00:01,000 --> 00:00:03,000
旧译文

2
00:00:04,000 --> 00:00:06,000
下一句
"""
SPLIT = """1
00:00:01,000 --> 00:00:01,500
旧

2
00:00:01,500 --> 00:00:03,000
译文

3
00:00:04,000 --> 00:00:06,000
下一句
"""


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "rerun.db")
    db.init_schema(connection)
    yield connection
    connection.close()


def _artifact(conn, episode_id, step, path):
    artifact_id = manifest.add(
        conn, episode_id=episode_id, step=step, kind="srt", path=str(path), sha256=sha256_file(path)
    )
    manifest.finish(conn, artifact_id, sha256=sha256_file(path))
    return artifact_id


def _seed(conn, tmp_path, *, variant="review"):
    workspace = tmp_path / "ws"
    workspace.mkdir()
    source = workspace / "en_fix.srt"
    original = workspace / "en.srt"
    review = workspace / "en_zh_fix.srt"
    split = workspace / "en_zh_split.srt"
    source.write_text(SOURCE, encoding="utf-8")
    original.write_text(SOURCE, encoding="utf-8")
    review.write_text(REVIEW, encoding="utf-8")
    split.write_text(SPLIT, encoding="utf-8")
    episode_id = episode.create(conn, guid="guid", feed="feed")
    source_id = _artifact(conn, episode_id, "transcript_fix", source)
    review_id = _artifact(conn, episode_id, "review", review)
    split_id = _artifact(conn, episode_id, "split", split)
    current = service.create_review_revision(
        conn, episode_id=episode_id, base_artifact_id=review_id, variant="review", now=START
    )
    saved = service.save_override(
        conn,
        episode_id=episode_id,
        base_revision_id=current["revision_id"],
        base_entry_number=2,
        source_artifact_id=source_id,
        start_ms=4000,
        end_ms=6000,
        source_text="Next sentence",
        after_text="人工下一句",
        request_id="outside-override",
        now=LATER,
    )
    if variant == "split":
        saved = service.select_variant(
            conn,
            episode_id=episode_id,
            base_revision_id=saved["revision_id"],
            variant="split",
            now=LATER,
        )
    rejected = service.reject(
        conn,
        episode_id=episode_id,
        base_revision_id=saved["revision_id"],
        reason="首句重跑",
        ranges=[[1000, 3000]],
        request_id="reject-rerun",
        now=LATER,
    )
    return {
        "episode_id": episode_id,
        "workspace": workspace,
        "source_id": source_id,
        "review_id": review_id,
        "split_id": split_id,
        "request_id": rejected["rerun_request_id"],
    }


def _seed_outcome(conn, seeded, call_ref, purpose, status="success"):
    ledger.record_intent(
        conn,
        episode_id=seeded["episode_id"],
        purpose=purpose,
        provider="deepseek",
        model="mock",
        usage_basis="phase=intent",
        amount_est=None,
        call_ref=call_ref,
    )
    if status != "intent":
        ledger.record_outcome(conn, call_ref, status=status)


def _prepare(conn, seeded):
    result = rerun.cmd_prepare(conn, seeded["request_id"], now=LATER)
    directory = seeded["workspace"] / "reruns" / str(seeded["request_id"])
    return result, directory


def _apply(conn, seeded, prepared=None):
    prepared = prepared or rerun.cmd_prepare(conn, seeded["request_id"], now=LATER)
    dispatch = prepared["dispatch"]
    Path(dispatch["outputPath"]).write_text("1\t新模型译文\n", encoding="utf-8")
    _seed_outcome(conn, seeded, dispatch["callRef"], "translate", "success")
    return rerun.cmd_apply_translate(conn, seeded["request_id"], now=LATER)


def test_prepare_builds_scoped_input_and_stable_call_ref(conn, tmp_path):
    seeded = _seed(conn, tmp_path)
    prepared, directory = _prepare(conn, seeded)
    dispatch = prepared["dispatch"]
    assert dispatch["role"] == "translate"
    assert "旧" not in Path(dispatch["inputPath"]).read_text(encoding="utf-8")
    assert "Hello world" in Path(dispatch["inputPath"]).read_text(encoding="utf-8")
    assert "Next sentence" not in Path(dispatch["inputPath"]).read_text(encoding="utf-8")
    assert dispatch["callRef"].startswith(f"rerun-translate:{seeded['request_id']}:")
    assert conn.execute("SELECT status FROM rerun_request WHERE id=?", (seeded["request_id"],)).fetchone()[0] == "running"
    repeated = rerun.cmd_prepare(conn, seeded["request_id"], now=LATER)
    assert repeated["dispatch"]["callRef"] == dispatch["callRef"]


def test_prepare_empty_scope_fails_before_dispatch(conn, tmp_path):
    seeded = _seed(conn, tmp_path)
    conn.execute("UPDATE rerun_request SET ranges_json='[]' WHERE id=?", (seeded["request_id"],))
    conn.commit()
    with pytest.raises(rerun.RerunError, match="没有可重跑源条目"):
        rerun.cmd_prepare(conn, seeded["request_id"], now=LATER)


@pytest.mark.parametrize("status", ["missing", "intent", "failed", "unknown"])
def test_apply_translate_requires_current_success(conn, tmp_path, status):
    seeded = _seed(conn, tmp_path)
    prepared, _ = _prepare(conn, seeded)
    if status != "missing":
        _seed_outcome(conn, seeded, prepared["dispatch"]["callRef"], "translate", status)
    with pytest.raises(rerun.RerunError, match="账本"):
        rerun.cmd_apply_translate(conn, seeded["request_id"], now=LATER)


def _write_rerun_patch(dispatch, edits, *, base_sha=None, entry_count=None):
    input_path = Path(dispatch["inputPath"])
    blocks = [b for b in input_path.read_text(encoding="utf-8").strip().split("\n\n") if b.strip()]
    payload = {
        "format": "subtitle_review_patch",
        "version": 1,
        "base_sha256": base_sha if base_sha is not None else sha256_file(input_path),
        "entry_count": entry_count if entry_count is not None else len(blocks),
        "edits": edits,
    }
    Path(dispatch["outputPath"]).write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def test_full_rerun_preserves_outside_override_and_completes_once(conn, tmp_path):
    seeded = _seed(conn, tmp_path)
    prepared, directory = _prepare(conn, seeded)
    review_dispatch = _apply(conn, seeded, prepared)
    assert review_dispatch["dispatch"]["role"] == "review"
    assert review_dispatch["dispatch"]["outputPath"].endswith("review_patch.json")
    assert review_dispatch["dispatch"]["referenceFiles"] == [str(directory / "source.srt")]
    merged = (directory / "merged_translate.srt").read_text(encoding="utf-8")
    assert "新模型译文" in merged
    assert "人工下一句" not in merged, "override 应在 finalize 统一重放，而非翻译阶段混入"
    assert "下一句" in merged

    _write_rerun_patch(review_dispatch["dispatch"], [{"id": 1, "text": "复核新译文"}])
    _seed_outcome(conn, seeded, review_dispatch["dispatch"]["callRef"], "review", "success")
    finalized = rerun.cmd_finalize(conn, seeded["request_id"], now="2026-11-01T15:00:00+00:00")
    assert finalized["has_conflicts"] is False
    assert finalized["revision_id"] is not None
    revision = review_state.get_revision(conn, finalized["revision_id"])
    assert revision["status"] == "reviewing"
    assert revision["variant"] == "review"
    detail = service.detail(conn, episode_id=seeded["episode_id"])
    assert [cue["text"] for cue in detail["cues"]] == ["复核新译文", "人工下一句"]
    request = conn.execute("SELECT * FROM rerun_request WHERE id=?", (seeded["request_id"],)).fetchone()
    assert request["status"] == "completed"
    assert request["result_revision_id"] == finalized["revision_id"]
    repeated = rerun.cmd_finalize(conn, seeded["request_id"], now=LATER)
    assert repeated["revision_id"] == finalized["revision_id"]


def test_rerun_accepts_legal_empty_patch_and_preserves_override(conn, tmp_path):
    seeded = _seed(conn, tmp_path)
    prepared, _ = _prepare(conn, seeded)
    review_dispatch = _apply(conn, seeded, prepared)
    _write_rerun_patch(review_dispatch["dispatch"], [])
    _seed_outcome(conn, seeded, review_dispatch["dispatch"]["callRef"], "review", "success")
    finalized = rerun.cmd_finalize(conn, seeded["request_id"], now="2026-11-01T15:00:00+00:00")
    assert finalized["has_conflicts"] is False
    detail = service.detail(conn, episode_id=seeded["episode_id"])
    assert [cue["text"] for cue in detail["cues"]] == ["新模型译文", "人工下一句"]


def test_review_output_cannot_escape_rejected_scope(conn, tmp_path):
    seeded = _seed(conn, tmp_path)
    prepared, directory = _prepare(conn, seeded)
    review_dispatch = _apply(conn, seeded, prepared)
    _seed_outcome(conn, seeded, review_dispatch["dispatch"]["callRef"], "review", "success")
    patch_path = Path(review_dispatch["dispatch"]["outputPath"])
    base_sha = sha256_file(Path(review_dispatch["dispatch"]["inputPath"]))

    bad_patches = [
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": base_sha, "entry_count": 1, "edits": [{"id": 2, "text": "越界修改"}]}),
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": "0" * 64, "entry_count": 1, "edits": []}),
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": base_sha, "entry_count": 1, "edits": [{"id": 1, "text": "甲"}, {"id": 1, "text": "乙"}]}),
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": base_sha, "entry_count": 1, "edits": [{"id": 1, "text": "。"}]}),
        json.dumps({"format": "subtitle_review_patch", "version": 1, "base_sha256": base_sha, "entry_count": 1, "edits": [{"id": 1, "text": "改时间", "start": 1000, "end": 2500}]}),
        '{"format":"subtitle_review_patch","version":1',
    ]
    for payload in bad_patches:
        patch_path.write_text(payload, encoding="utf-8")
        with pytest.raises(rerun.RerunError, match="超出驳回范围"):
            rerun.cmd_finalize(conn, seeded["request_id"], now=LATER)
        assert patch_path.read_text(encoding="utf-8") == payload
        assert not (directory / "candidate.srt").exists()


def test_rerun_legacy_srt_compat_and_strict_timeline_rejection(conn, tmp_path):
    """兼容旧版局部 SRT；越界、少条或区间内改写时间边界均拒绝并保留原产物。"""
    seeded = _seed(conn, tmp_path)
    prepared, directory = _prepare(conn, seeded)
    review_dispatch = _apply(conn, seeded, prepared)
    _seed_outcome(conn, seeded, review_dispatch["dispatch"]["callRef"], "review", "success")

    # 模拟旧协议 state.json：review_output 指向 reviewed.srt，无 review_protocol
    state_path = directory / "state.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state.pop("review_protocol", None)
    legacy_srt = directory / "reviewed.srt"
    state["review_output"] = str(legacy_srt)
    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    for bad in (
        "1\n00:00:01,000 --> 00:00:03,000\n范围内\n\n2\n00:00:04,000 --> 00:00:06,000\n越界修改\n",
        "1\n00:00:01,200 --> 00:00:02,800\n区间内改写边界\n",
        "not valid srt",
    ):
        legacy_srt.write_text(bad, encoding="utf-8")
        with pytest.raises(rerun.RerunError, match="超出驳回范围"):
            rerun.cmd_finalize(conn, seeded["request_id"], now=LATER)
        assert legacy_srt.read_text(encoding="utf-8") == bad
        assert not (directory / "candidate.srt").exists()

    legacy_srt.write_text("1\n00:00:01,000 --> 00:00:03,000\n旧版对齐复核\n", encoding="utf-8")
    finalized = rerun.cmd_finalize(conn, seeded["request_id"], now="2026-11-01T15:00:00+00:00")
    assert finalized["has_conflicts"] is False
    detail = service.detail(conn, episode_id=seeded["episode_id"])
    assert [cue["text"] for cue in detail["cues"]] == ["旧版对齐复核", "人工下一句"]


def test_finalize_requires_review_success(conn, tmp_path):
    seeded = _seed(conn, tmp_path)
    prepared, _ = _prepare(conn, seeded)
    review_dispatch = _apply(conn, seeded, prepared)
    _write_rerun_patch(review_dispatch["dispatch"], [{"id": 1, "text": "范围内"}])
    with pytest.raises(rerun.RerunError, match="账本"):
        rerun.cmd_finalize(conn, seeded["request_id"], now=LATER)


def test_split_variant_reruns_resplit_and_provenance(conn, tmp_path):
    seeded = _seed(conn, tmp_path, variant="split")
    prepared, _ = _prepare(conn, seeded)
    review_dispatch = _apply(conn, seeded, prepared)
    _write_rerun_patch(review_dispatch["dispatch"], [{"id": 1, "text": "复核新译文"}])
    _seed_outcome(conn, seeded, review_dispatch["dispatch"]["callRef"], "review", "success")
    finalized = rerun.cmd_finalize(conn, seeded["request_id"], now=LATER)
    assert finalized["has_conflicts"] is False
    revision = review_state.get_revision(conn, finalized["revision_id"])
    assert revision["variant"] == "split"
    directory = seeded["workspace"] / "reruns" / str(seeded["request_id"])
    assert (directory / "candidate_split.srt").exists()
    assert (directory / "provenance.candidate_split.log").exists()
