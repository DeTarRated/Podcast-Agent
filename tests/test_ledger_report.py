"""账本汇总报表与人工核销测试。

模拟场景：
- 混合账本估算、模型 usage 成本、预算上界、人工核销、失败未计费与无金额记录的汇总与口径拆分
- 顶栏拆分已确认费用（success）与在途／待对账预留（intent + unknown），failed 不计入费用与预算准入
- 按用途（含 agent）、状态、供应商、模型、时间范围（days）、Episode 筛选与分页（offset/limit）
- 按节目汇总（by_episode）及 $0.50 目标 / $0.55 上限预警状态
- review.cli usage-reconcile 管理员核销、幂等重放与 viewer 角色拒绝
"""
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from state import db, episode, ledger, ledger_report
from state.postgres.budget import (
    BudgetDataError, _estimated, _scope_spend, open_authoritative_ledger,
)


@pytest.fixture()
def conn(tmp_path):
    connection = db.connect(tmp_path / "usage.db")
    db.init_schema(connection)
    episode_id = episode.create(connection, guid="g1", feed="feed", title="Episode")
    for purpose, status, amount, usage in [
        ("transcribe", "success", 0.13744, "audio_duration_secs=2249"),
        ("translate", "unknown", None, "phase=intent"),
        ("highlights", "success", None, "input_tokens=100;output_tokens=20;cost_usd=0.03773748"),
    ]:
        call_ref = f"call:{purpose}"
        ledger.record_intent(
            connection,
            episode_id=episode_id,
            purpose=purpose,
            provider="elevenlabs" if purpose == "transcribe" else "deepseek",
            model="mock",
            usage_basis="phase=intent",
            amount_est=amount,
            call_ref=call_ref,
        )
        ledger.record_outcome(connection, call_ref, status=status, usage_basis=usage)
    yield connection
    connection.close()


@pytest.mark.parametrize("value", [-1, float("nan"), float("inf"), "NaN", "Infinity", Decimal("1e-10000")])
def test_budget_estimate_rejects_invalid_amount(value):
    with pytest.raises(BudgetDataError, match="有限的非负金额|可表示范围"):
        _estimated({"payload": {"estimated_cost": value}})


def test_authoritative_ledger_is_read_only_and_counts_priced_rows(tmp_path):
    path = tmp_path / "authoritative.db"
    writer = db.connect(path)
    db.init_schema(writer)
    writer.execute(
        "INSERT INTO ledger (purpose,amount_est,call_ref,status,triggered_at) VALUES (?,?,?,?,?)",
        ("transcribe", 0.25, "priced", "success", "2026-11-15T10:00:00+00:00"),
    )
    writer.commit(); writer.close()
    source = open_authoritative_ledger(path)
    try:
        total = _scope_spend(
            source, scope="global", period="day", user_id=None, episode_id=None,
            now=datetime(2026, 11, 15, 12, tzinfo=timezone.utc),
        )
        assert total == 0.25
        with pytest.raises(sqlite3.OperationalError):
            source.execute("INSERT INTO ledger (purpose,call_ref) VALUES ('x','write')")
    finally:
        source.close()


def test_authoritative_unpriced_unknown_fails_closed(tmp_path):
    path = tmp_path / "authoritative.db"
    source = db.connect(path); db.init_schema(source)
    source.execute(
        "INSERT INTO ledger (purpose,call_ref,status,triggered_at) VALUES (?,?,?,?)",
        ("translate", "unknown", "unknown", "2026-11-15T10:00:00+00:00"),
    )
    source.commit(); source.close()
    reader = open_authoritative_ledger(path)
    try:
        with pytest.raises(BudgetDataError, match="未定价"):
            _scope_spend(
                reader, scope="global", period="day", user_id=None, episode_id=None,
                now=datetime(2026, 11, 15, 12, tzinfo=timezone.utc),
            )
    finally:
        reader.close()


def test_summary_distinguishes_cost_sources_and_unpriced(conn):
    report = ledger_report.usage_report(conn)
    assert report["summary"]["call_count"] == 3
    assert report["summary"]["episode_count"] == 1
    assert report["summary"]["total_amount"] == 0.175177
    assert report["summary"]["unknown_count"] == 1
    assert report["summary"]["unpriced_count"] == 1
    costs = {item["purpose"]: item for item in report["items"]}
    assert costs["transcribe"]["cost_source"] == "ledger_estimate"
    assert costs["highlights"]["cost_source"] == "model_usage"
    assert costs["translate"]["cost_amount"] is None


@pytest.mark.parametrize("value", ["cost_usd=NaN", "cost_usd=Infinity", "cost_usd=-0.1", "cost_usd=not-a-number"])
def test_invalid_model_cost_is_unpriced_not_zero_or_negative(value):
    assert ledger_report._usage_cost(value) is None


def test_filters_and_limit_do_not_change_summary(conn):
    filtered = ledger_report.usage_report(conn, purpose="highlights", status="success", provider="deepseek")
    assert filtered["summary"]["call_count"] == 1
    assert filtered["summary"]["total_amount"] == 0.037737
    assert filtered["items"][0]["purpose"] == "highlights"
    unknown = ledger_report.usage_report(conn, status="unknown")
    assert unknown["summary"]["call_count"] == 1
    assert unknown["summary"]["total_amount"] == 0
    limited = ledger_report.usage_report(conn, limit=1)
    assert len(limited["items"]) == 1
    assert limited["truncated"] is True
    assert limited["summary"]["call_count"] == 3
    with pytest.raises(ValueError):
        ledger_report.usage_report(conn, limit=0)


def test_cost_split_failed_exclusion_and_cost_source_refinement(tmp_path):
    """拆分已确认费用与预留，排除 failed；细分 provider/catalog/budget_bound/manual_reconcile。"""
    path = tmp_path / "split.db"
    c = db.connect(path)
    db.init_schema(c)
    ep_ok = episode.create(c, guid="ep-ok", feed="feed-a", title="Normal Episode")
    ep_over = episode.create(c, guid="ep-over", feed="feed-a", title="Expensive Episode")

    rows = [
        (ep_ok, "agent", "deepseek", "deepseek-chat", 0.012, "success",
         "estimate=request_bound;bound_input_tokens=5000;bound_output_tokens=1000;input_tokens=120;output_tokens=80;total_tokens=200;cost_usd=0.012;cost_source=catalog",
         "2026-12-02T10:00:00+00:00", "c:agent-ok"),
        (ep_ok, "translate", "deepseek", "deepseek-chat", 0.08, "unknown",
         "estimate=request_bound;bound_input_tokens=40000;bound_output_tokens=8192",
         "2026-12-02T11:00:00+00:00", "c:unk-bound"),
        (ep_ok, "classify", "deepseek", "deepseek-flash", 0.05, "failed",
         "estimate=versioned_max_tokens;max_input_tokens=20000",
         "2026-12-02T12:00:00+00:00", "c:failed-bound"),
        (ep_ok, "review", "deepseek", "deepseek-reasoner", 0.02, "success",
         "estimate=request_bound;cost_usd=0.02;cost_source=provider",
         "2026-12-02T13:00:00+00:00", "c:provider-ok"),
        (ep_over, "transcribe", "elevenlabs", "scribe_v2", 0.25, "success",
         "audio_duration_secs=3600",
         "2026-12-01T08:00:00+00:00", "c:ep2-transcribe"),
        (ep_over, "review", "deepseek", "deepseek-reasoner", 0.35, "success",
         "estimate=request_bound;usage_missing=true",
         "2026-11-01T08:00:00+00:00", "c:ep2-old-review"),
    ]
    for ep_id, purpose, prov, mod, amt, st, basis, ts, ref in rows:
        c.execute(
            "INSERT INTO ledger (episode_id,purpose,provider,model,amount_est,status,usage_basis,triggered_at,call_ref) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (ep_id, purpose, prov, mod, amt, st, basis, ts, ref),
        )
    c.commit()

    report = ledger_report.usage_report(c, now="2026-12-03T12:00:00+00:00")
    # 已确认费用仅含 4 条 success：0.012 + 0.02 + 0.25 + 0.35 = 0.632
    assert report["summary"]["confirmed_amount"] == pytest.approx(0.632)
    assert report["summary"]["total_amount"] == pytest.approx(0.632)
    # 预留仅含 unknown（0.08），failed（0.05）不计入
    assert report["summary"]["reserved_amount"] == pytest.approx(0.08)
    assert report["summary"]["failed_count"] == 1
    assert report["summary"]["unpriced_count"] == 0
    assert report["summary"]["over_budget_episode_count"] == 1
    assert "agent" in report["filters"]["purposes"]
    assert "deepseek-reasoner" in report["filters"]["models"]

    by_ref = {item["call_ref"]: item for item in report["items"]}
    assert by_ref["c:agent-ok"]["cost_source"] == "catalog_actual"
    assert by_ref["c:provider-ok"]["cost_source"] == "provider_usage"
    assert by_ref["c:unk-bound"]["cost_source"] == "budget_bound"
    assert by_ref["c:ep2-old-review"]["cost_source"] == "budget_bound"
    assert by_ref["c:failed-bound"]["cost_source"] == "failed_unbilled"

    by_ep = {ep["episode_id"]: ep for ep in report["by_episode"]}
    assert by_ep[ep_ok]["budget_status"] == "ok"
    assert by_ep[ep_ok]["confirmed_amount"] == pytest.approx(0.032)
    assert by_ep[ep_ok]["reserved_amount"] == pytest.approx(0.08)
    assert by_ep[ep_over]["budget_status"] == "over"
    assert by_ep[ep_over]["confirmed_amount"] == pytest.approx(0.60)

    # 时间范围 days=7 应排除 2026-11-01 的记录
    recent = ledger_report.usage_report(c, days=7, now="2026-12-03T12:00:00+00:00")
    assert recent["summary"]["call_count"] == 5
    assert recent["summary"]["confirmed_amount"] == pytest.approx(0.282)

    # 按 model 筛选与 offset/limit 分页
    model_filtered = ledger_report.usage_report(c, model="deepseek-reasoner", limit=1, offset=1)
    assert model_filtered["total_count"] == 2
    assert len(model_filtered["items"]) == 1
    assert model_filtered["has_more"] is False

    # 预算准入 _scope_spend 跳过 failed 行（即使 failed 行仍带着 amount_est 或为 NULL）
    spend = _scope_spend(
        c, scope="global", period="task", user_id=None, episode_id=None,
        now=datetime(2026, 12, 3, 12, tzinfo=timezone.utc),
    )
    assert spend == Decimal("0.712")
    c.close()


def test_review_cli_usage_reconcile_admin_and_viewer_guard(tmp_path):
    from review import cli as review_cli, service as review_service

    c = db.connect(tmp_path / "cli-reconcile.db")
    db.init_schema(c)
    ledger.record_intent(
        c, episode_id=None, purpose="agent", provider="deepseek", model="deepseek-chat",
        usage_basis="estimate=request_bound", amount_est=0.06, call_ref="agent:1:abc",
    )
    ledger.record_outcome(c, "agent:1:abc", status="unknown")

    # 普通 viewer 被拒
    with pytest.raises(review_service.ReviewError) as exc_info:
        review_cli.dispatch(
            c,
            "usage-reconcile",
            {"call_ref": "agent:1:abc", "status": "failed", "request_id": "k1", "_user_id": 2, "_user_role": "viewer"},
            "2026-12-03T12:00:00+00:00",
        )
    assert exc_info.value.code == "forbidden"

    # 管理员核销成功并支持幂等重放
    res = review_cli.dispatch(
        c,
        "usage-reconcile",
        {
            "call_ref": "agent:1:abc", "status": "success", "amount_est": 0.005,
            "input_tokens": 500, "output_tokens": 120, "note": "已核对账单",
            "request_id": "k-admin-1", "_user_id": 1, "_user_role": "admin",
        },
        "2026-12-03T12:00:00+00:00",
    )
    assert res["reconciled"] is True
    assert res["item"]["status"] == "success"
    assert res["item"]["amount_est"] == pytest.approx(0.005)

    # 报表中识别为 manual_reconcile
    report = ledger_report.usage_report(c, purpose="agent")
    assert report["items"][0]["cost_source"] == "manual_reconcile"
    assert report["summary"]["confirmed_amount"] == pytest.approx(0.005)
    c.close()
