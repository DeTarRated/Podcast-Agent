"""跨层数据契约·账本只读汇总与筛选。

不修改 ledger；金额区分供应商计费、目录实算、人工核销、账本估算、预算上界、失败未计费与无金额。
顶栏拆分已确认费用（success）与在途／待对账预留（intent + unknown），failed 不计入费用总额。
"""
from __future__ import annotations

import math
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Optional

from state.compat import id_in

BUDGET_TARGET_USD = 0.50
BUDGET_CEILING_USD = 0.55


def _parse_basis(usage_basis: Optional[str]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    if not usage_basis:
        return parsed
    for part in usage_basis.split(";"):
        key, separator, value = part.strip().partition("=")
        if separator and key:
            parsed[key] = value
    return parsed


def _usage_cost(usage_basis: Optional[str]) -> Optional[float]:
    if not usage_basis:
        return None
    raw_value: Optional[str] = None
    for part in usage_basis.split(";"):
        key, separator, value = part.strip().partition("=")
        if separator and key == "cost_usd":
            raw_value = value
    if raw_value is None:
        return None
    try:
        amount = float(raw_value)
    except ValueError:
        return None
    return amount if math.isfinite(amount) and amount >= 0 else None


def _parse_utc(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    normalized = text.replace("Z", "+00:00")
    if " " in normalized and "T" not in normalized:
        normalized = normalized.replace(" ", "T", 1)
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _cost_fields(row: sqlite3.Row) -> tuple[Optional[float], Optional[float], Optional[float], str]:
    status = row["status"]
    ledger_amount = row["amount_est"]
    model_cost = _usage_cost(row["usage_basis"])
    basis = _parse_basis(row["usage_basis"])
    if status == "failed":
        return ledger_amount, model_cost, 0.0, "failed_unbilled"
    basis_source = basis.get("cost_source")
    if ledger_amount is not None:
        amount = float(ledger_amount)
        if basis.get("reconciled") == "success" or basis_source == "manual_reconcile":
            return ledger_amount, model_cost, amount, "manual_reconcile"
        if status in ("intent", "unknown") or basis.get("usage_missing") == "true":
            return ledger_amount, model_cost, amount, "budget_bound"
        if basis_source == "provider":
            return ledger_amount, model_cost, amount, "provider_usage"
        if basis_source == "catalog":
            return ledger_amount, model_cost, amount, "catalog_actual"
        if (
            basis.get("estimate") in ("request_bound", "versioned_max_tokens")
            and model_cost is None
            and "prompt_tokens" not in basis
            and "total_tokens" not in basis
        ):
            return ledger_amount, model_cost, amount, "budget_bound"
        return ledger_amount, model_cost, amount, "ledger_estimate"
    if model_cost is not None:
        if basis_source == "provider":
            return None, model_cost, model_cost, "provider_usage"
        if basis_source == "catalog":
            return None, model_cost, model_cost, "catalog_actual"
        if basis_source == "manual_reconcile":
            return None, model_cost, model_cost, "manual_reconcile"
        return None, model_cost, model_cost, "model_usage"
    return None, None, None, "unpriced"


def _budget_status(episode_id: Optional[int], confirmed_amount: float) -> str:
    if episode_id is None:
        return "none"
    if confirmed_amount > BUDGET_CEILING_USD:
        return "over"
    if confirmed_amount >= BUDGET_TARGET_USD:
        return "warn"
    return "ok"


def usage_report(
    conn: sqlite3.Connection,
    *,
    episode_id: Optional[int] = None,
    purpose: Optional[str] = None,
    status: Optional[str] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
    days: Optional[int] = None,
    limit: int = 500,
    offset: int = 0,
    episode_ids: Optional[list[int]] = None,
    now: Optional[str] = None,
) -> dict:
    """返回筛选后的全部汇总、按环节与按节目聚合及分页明细，汇总不受分页截断。"""
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500:
        raise ValueError("limit 必须在 1..500")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset 必须为非负整数")
    if days is not None and (isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 3650):
        raise ValueError("days 必须在 1..3650")

    conditions = []
    params: list = []
    if episode_id is not None:
        conditions.append("l.episode_id = ?")
        params.append(episode_id)
    if purpose:
        conditions.append("l.purpose = ?")
        params.append(purpose)
    if status:
        conditions.append("l.status = ?")
        params.append(status)
    if provider:
        conditions.append("l.provider = ?")
        params.append(provider)
    if model:
        conditions.append("l.model = ?")
        params.append(model)
    if episode_ids is not None:
        if not episode_ids:
            conditions.append("1 = 0")
        else:
            condition, condition_params = id_in(conn, "l.episode_id", episode_ids)
            conditions.append(condition)
            params.extend(condition_params)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    raw_rows = conn.execute(
        f"""
        SELECT l.*, e.guid, e.title, e.feed
        FROM ledger l
        LEFT JOIN episode e ON e.id = l.episode_id
        {where}
        ORDER BY l.triggered_at DESC, l.id DESC
        """,
        params,
    ).fetchall()

    if days is not None:
        ref_now = _parse_utc(now) if now else datetime.now(timezone.utc)
        if ref_now is None:
            raise ValueError(f"非法 now 时间戳: {now!r}")
        cutoff = ref_now - timedelta(days=days)
        rows = [
            row
            for row in raw_rows
            if (ts := _parse_utc(row["triggered_at"])) is not None and ts >= cutoff
        ]
    else:
        rows = raw_rows

    items = []
    purpose_totals: dict[str, dict] = {}
    episode_buckets: dict[Optional[int], dict] = {}
    confirmed_total = 0.0
    reserved_total = 0.0
    unpriced = 0
    success_count = 0
    unknown_count = 0
    intent_count = 0
    failed_count = 0

    for row in rows:
        row_status = row["status"]
        ledger_amount, model_cost, cost, source = _cost_fields(row)
        if row_status == "success":
            success_count += 1
            if cost is None:
                unpriced += 1
            else:
                confirmed_total += cost
        elif row_status in ("intent", "unknown"):
            if row_status == "unknown":
                unknown_count += 1
            else:
                intent_count += 1
            if cost is None:
                unpriced += 1
            else:
                reserved_total += cost
        elif row_status == "failed":
            failed_count += 1

        item = {
            "id": row["id"],
            "episode_id": row["episode_id"],
            "guid": row["guid"],
            "title": row["title"],
            "feed": row["feed"],
            "purpose": row["purpose"],
            "provider": row["provider"],
            "model": row["model"],
            "triggered_at": row["triggered_at"],
            "usage_basis": row["usage_basis"],
            "amount_est": ledger_amount,
            "model_cost": model_cost,
            "cost_amount": cost,
            "cost_source": source,
            "status": row_status,
            "call_ref": row["call_ref"],
        }
        items.append(item)

        p_bucket = purpose_totals.setdefault(
            row["purpose"],
            {
                "count": 0,
                "amount": 0.0,
                "reserved_amount": 0.0,
                "unpriced": 0,
                "success_count": 0,
                "unknown_count": 0,
                "intent_count": 0,
                "failed_count": 0,
            },
        )
        p_bucket["count"] += 1
        if row_status == "success":
            p_bucket["success_count"] += 1
            if cost is None:
                p_bucket["unpriced"] += 1
            else:
                p_bucket["amount"] = round(p_bucket["amount"] + cost, 6)
        elif row_status in ("intent", "unknown"):
            p_bucket[f"{row_status}_count"] += 1
            if cost is None:
                p_bucket["unpriced"] += 1
            else:
                p_bucket["reserved_amount"] = round(p_bucket["reserved_amount"] + cost, 6)
        elif row_status == "failed":
            p_bucket["failed_count"] += 1

        ep_key = row["episode_id"]
        ep_bucket = episode_buckets.get(ep_key)
        if ep_bucket is None:
            ep_bucket = {
                "episode_id": ep_key,
                "guid": row["guid"],
                "title": row["title"],
                "feed": row["feed"],
                "call_count": 0,
                "success_count": 0,
                "unknown_count": 0,
                "intent_count": 0,
                "failed_count": 0,
                "unpriced_count": 0,
                "confirmed_amount": 0.0,
                "reserved_amount": 0.0,
                "last_triggered_at": row["triggered_at"],
                "by_purpose": {},
            }
            episode_buckets[ep_key] = ep_bucket
        ep_bucket["call_count"] += 1
        ep_purpose = ep_bucket["by_purpose"].setdefault(
            row["purpose"], {"count": 0, "amount": 0.0, "reserved_amount": 0.0}
        )
        ep_purpose["count"] += 1
        if row_status == "success":
            ep_bucket["success_count"] += 1
            if cost is None:
                ep_bucket["unpriced_count"] += 1
            else:
                ep_bucket["confirmed_amount"] = round(ep_bucket["confirmed_amount"] + cost, 6)
                ep_purpose["amount"] = round(ep_purpose["amount"] + cost, 6)
        elif row_status in ("intent", "unknown"):
            ep_bucket[f"{row_status}_count"] += 1
            if cost is None:
                ep_bucket["unpriced_count"] += 1
            else:
                ep_bucket["reserved_amount"] = round(ep_bucket["reserved_amount"] + cost, 6)
                ep_purpose["reserved_amount"] = round(ep_purpose["reserved_amount"] + cost, 6)
        elif row_status == "failed":
            ep_bucket["failed_count"] += 1

    by_episode = []
    over_budget_episodes = 0
    for ep_bucket in episode_buckets.values():
        b_status = _budget_status(ep_bucket["episode_id"], ep_bucket["confirmed_amount"])
        ep_bucket["budget_status"] = b_status
        if b_status in ("warn", "over"):
            over_budget_episodes += 1
        by_episode.append(ep_bucket)

    if episode_ids is not None:
        condition, episode_params = id_in(conn, "e.id", episode_ids)
        episode_filter = f"WHERE {condition}"
    else:
        episode_filter, episode_params = "", ()
    episodes = conn.execute(
        f"""
        SELECT DISTINCT e.id, e.title, e.guid
        FROM ledger l JOIN episode e ON e.id = l.episode_id
        {episode_filter}
        ORDER BY e.title, e.id
        """,
        episode_params,
    ).fetchall()
    purposes = [row[0] for row in conn.execute("SELECT DISTINCT purpose FROM ledger ORDER BY purpose")]
    providers = [row[0] for row in conn.execute("SELECT DISTINCT provider FROM ledger WHERE provider IS NOT NULL ORDER BY provider")]
    models = [row[0] for row in conn.execute("SELECT DISTINCT model FROM ledger WHERE model IS NOT NULL ORDER BY model")]
    statuses = [row[0] for row in conn.execute("SELECT DISTINCT status FROM ledger ORDER BY status")]

    page_items = items[offset : offset + limit]
    has_more = offset + limit < len(items)
    confirmed_rounded = round(confirmed_total, 6)
    reserved_rounded = round(reserved_total, 6)
    return {
        "summary": {
            "call_count": len(rows),
            "episode_count": len({row["episode_id"] for row in rows if row["episode_id"] is not None}),
            "total_amount": confirmed_rounded,
            "confirmed_amount": confirmed_rounded,
            "reserved_amount": reserved_rounded,
            "unpriced_count": unpriced,
            "success_count": success_count,
            "unknown_count": unknown_count,
            "intent_count": intent_count,
            "failed_count": failed_count,
            "over_budget_episode_count": over_budget_episodes,
            "budget_target_usd": BUDGET_TARGET_USD,
            "budget_ceiling_usd": BUDGET_CEILING_USD,
            "currency": "USD-estimated",
        },
        "by_purpose": purpose_totals,
        "by_episode": by_episode,
        "filters": {
            "episodes": [dict(row) for row in episodes],
            "purposes": purposes,
            "providers": providers,
            "models": models,
            "statuses": statuses,
        },
        "items": page_items,
        "offset": offset,
        "limit": limit,
        "total_count": len(items),
        "has_more": has_more,
        "truncated": has_more,
        "r2_note": "R2 存储与 A/B 类操作费用未纳入项目账本，请在 Cloudflare 控制台核对。",
    }
