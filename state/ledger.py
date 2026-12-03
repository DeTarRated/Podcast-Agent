"""账本最小读写封装：intent 先落、outcome 后更新（effect sandwich）。"""
import math
import sqlite3
from decimal import Decimal, InvalidOperation
from typing import Optional

OUTCOME_STATUSES = ("success", "failed", "unknown")


class ReconcileNotFoundError(LookupError):
    """待核销的账本记录不存在。"""


class ReconcileStateError(ValueError):
    """账本当前状态不允许核销。"""


def _encode_basis_token(value: str) -> str:
    cleaned = " ".join(str(value).splitlines()).strip()
    return (
        cleaned.replace("%", "%25")
        .replace(";", "%3B")
        .replace("=", "%3D")
    )


def _basis_last_value(usage_basis: Optional[str], target_key: str) -> Optional[str]:
    if not usage_basis:
        return None
    found = None
    for part in usage_basis.split(";"):
        key, separator, value = part.strip().partition("=")
        if separator and key == target_key:
            found = value
    return found


def _append_basis(existing: Optional[str], extra_parts: list[str]) -> str:
    base = (existing or "").strip().rstrip(";")
    pieces = [p for p in [base, *extra_parts] if p]
    return ";".join(pieces)


def _validated_amount(value):
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("amount_est 必须为有限的非负金额")
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("amount_est 必须为有限的非负金额") from None
    if not amount.is_finite() or amount < 0:
        raise ValueError("amount_est 必须为有限的非负金额")
    try:
        converted = float(amount)
    except (OverflowError, ValueError):
        raise ValueError("amount_est 必须为有限的非负金额，且不超出 SQLite 可表示范围") from None
    if not math.isfinite(converted) or (amount > 0 and converted == 0):
        raise ValueError("amount_est 必须为有限的非负金额，且不超出 SQLite 可表示范围")
    return converted


def record_intent(
    conn: sqlite3.Connection,
    *,
    episode_id: Optional[int],
    purpose: str,
    provider: str,
    model: str,
    usage_basis: str,
    amount_est: Optional[float],
    call_ref: str,
    request_started: bool = False,
    commit: bool = True,
) -> int:
    """付费调用发出前落 intent；request_started 记录是否已一次性claim 外部调用。"""
    if type(request_started) is not bool:
        raise ValueError("request_started 必须为 boolean")
    amount_est = _validated_amount(amount_est)
    cur = conn.execute(
        """
        INSERT INTO ledger (episode_id, purpose, provider, model,
                            usage_basis, amount_est, request_started, call_ref)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (episode_id, purpose, provider, model, usage_basis, amount_est, int(request_started), call_ref),
    )
    if commit:
        conn.commit()
    return int(cur.lastrowid)


def reauthorize_intent(
    conn: sqlite3.Connection, call_ref: str, *, amount_est, usage_basis: str
) -> None:
    """未发出请求的 intent/unknown 可重新定价复用；已 claim 的请求一律拒绝。"""
    amount = _validated_amount(amount_est)
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "UPDATE ledger SET amount_est=?, usage_basis=?, status='intent', request_started=0 "
            "WHERE call_ref=? AND request_started=0 AND status IN ('intent','unknown')",
            (amount, usage_basis, call_ref),
        )
        if cur.rowcount != 1:
            row = get_by_ref(conn, call_ref)
            state = None if row is None else (row["status"], row["request_started"])
            raise ValueError(f"reauthorize 不可用（请求可能已发出）: {state!r}")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def claim_request(conn: sqlite3.Connection, call_ref: str) -> None:
    """仅一次将已预算 intent claim 为即将发出外部请求，恢复时拒绝二次 claim。"""
    conn.execute("BEGIN IMMEDIATE")
    try:
        cur = conn.execute(
            "UPDATE ledger SET request_started=1 "
            "WHERE call_ref=? AND status='intent' AND amount_est IS NOT NULL AND request_started=0",
            (call_ref,),
        )
        if cur.rowcount != 1:
            row = get_by_ref(conn, call_ref)
            state = None if row is None else (row["status"], row["request_started"], row["amount_est"])
            raise ValueError(f"model request claim 不可用: {state!r}")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def record_outcome(
    conn: sqlite3.Connection,
    call_ref: str,
    *,
    status: str,
    amount_est: Optional[float] = None,
    usage_basis: Optional[str] = None,
) -> None:
    """调用结束后把 intent 行推进到终态；只允许从 intent 出发。

    status=unknown 用于「调用已发出但结果未知」的可对账状态，
    此时不得自动重跑付费调用。
    usage_basis 用于在 outcome 阶段回填真实用量（如 token 数）；未提供时保留 intent 原值。
    """
    if status not in OUTCOME_STATUSES:
        raise ValueError(f"invalid outcome status: {status}")
    amount_est = _validated_amount(amount_est)
    sets = ["status = ?"]
    params: list = [status]
    if amount_est is not None:
        sets.append("amount_est = ?")
        params.append(amount_est)
    if usage_basis is not None:
        sets.append("usage_basis = ?")
        params.append(usage_basis)
    params.append(call_ref)
    conn.execute(
        f"UPDATE ledger SET {', '.join(sets)} WHERE call_ref = ? AND status = 'intent'",
        params,
    )
    conn.commit()


def get_by_ref(conn: sqlite3.Connection, call_ref: str) -> Optional[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM ledger WHERE call_ref = ?", (call_ref,)
    ).fetchone()


def reconcile_success(
    conn: sqlite3.Connection,
    call_ref: str,
    *,
    amount_est=None,
    usage_basis: Optional[str] = None,
) -> None:
    """对账核销：仅允许 unknown → success，可回填已确认的用量与金额。"""
    amount_est = _validated_amount(amount_est)
    assignments = ["status = 'success'"]
    params: list = []
    if amount_est is not None:
        assignments.append("amount_est = ?")
        params.append(amount_est)
    if usage_basis is not None:
        assignments.append("usage_basis = ?")
        params.append(usage_basis)
    params.append(call_ref)
    cur = conn.execute(
        f"UPDATE ledger SET {', '.join(assignments)} WHERE call_ref = ? AND status = 'unknown'",
        params,
    )
    if cur.rowcount != 1:
        row = get_by_ref(conn, call_ref)
        current = row["status"] if row is not None else None
        conn.rollback()
        raise ReconcileStateError(f"reconcile_success 要求 unknown 态，当前为 {current!r}")
    conn.commit()


def reconcile_failed(
    conn: sqlite3.Connection,
    call_ref: str,
    *,
    reason: Optional[str] = None,
    usage_basis: Optional[str] = None,
) -> None:
    """对账核销：仅允许 unknown → failed（确认未扣费），释放预留并记录核销原因。"""
    started_tx = False
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
        started_tx = True
    try:
        row = get_by_ref(conn, call_ref)
        if row is None or row["status"] != "unknown":
            current = row["status"] if row is not None else None
            if started_tx:
                conn.rollback()
            raise ReconcileStateError(f"reconcile_failed 要求 unknown 态，当前为 {current!r}")
        if usage_basis is not None:
            next_basis = usage_basis
        else:
            extra = ["reconciled=failed"]
            if reason is not None and reason.strip():
                extra.append(f"reconcile_note={_encode_basis_token(reason)}")
            next_basis = _append_basis(row["usage_basis"], extra)
        cur = conn.execute(
            "UPDATE ledger SET status = 'failed', amount_est = 0.0, usage_basis = ? "
            "WHERE call_ref = ? AND status = 'unknown'",
            (next_basis, call_ref),
        )
        if cur.rowcount != 1:
            if started_tx:
                conn.rollback()
            raise ReconcileStateError("reconcile_failed 并发冲突，请重试")
        conn.commit()
    except Exception:
        if started_tx and conn.in_transaction:
            conn.rollback()
        raise


def _validated_token_count(value, label: str) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} 必须为非负整数")
    return value


def reconcile_manual(
    conn: sqlite3.Connection,
    call_ref: str,
    *,
    status: str,
    request_id: str,
    amount_est=None,
    input_tokens: Optional[int] = None,
    output_tokens: Optional[int] = None,
    note: Optional[str] = None,
    now: Optional[str] = None,
) -> dict:
    """人工核销（网页／CLI 共用）：带幂等键将 unknown 推进到 success 或 failed。"""
    if status not in ("success", "failed"):
        raise ValueError(f"核销目标状态非法: {status!r}")
    if not isinstance(call_ref, str) or not call_ref.strip():
        raise ValueError("call_ref 不能为空")
    if not isinstance(request_id, str) or not request_id.strip() or len(request_id) > 200:
        raise ValueError("request_id 非法")
    if note is not None:
        if not isinstance(note, str) or len(note) > 500:
            raise ValueError("note 长度不能超过 500")
    validated_amount = _validated_amount(amount_est)
    validated_in = _validated_token_count(input_tokens, "input_tokens")
    validated_out = _validated_token_count(output_tokens, "output_tokens")
    if status == "failed" and (validated_amount not in (None, 0.0) or validated_in is not None or validated_out is not None):
        raise ValueError("标为失败时不得填写非零金额或 token 用量")

    encoded_req = _encode_basis_token(request_id)
    started_tx = False
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
        started_tx = True
    try:
        row = get_by_ref(conn, call_ref)
        if row is None:
            if started_tx:
                conn.rollback()
            raise ReconcileNotFoundError(f"账本记录不存在: {call_ref}")
        if row["status"] != "unknown":
            prev_req = _basis_last_value(row["usage_basis"], "reconcile_request_id")
            if prev_req == encoded_req and row["status"] == status:
                if started_tx:
                    conn.commit()
                return {
                    "reconciled": True,
                    "idempotent_replay": True,
                    "item": dict(row),
                }
            if started_tx:
                conn.rollback()
            raise ReconcileStateError(f"仅允许核销 unknown 态记录，当前为 {row['status']!r}")

        extra = [f"reconciled={status}", f"reconcile_request_id={encoded_req}"]
        if now:
            extra.append(f"reconciled_at={_encode_basis_token(now)}")
        if status == "success":
            if validated_in is not None:
                extra.append(f"input_tokens={validated_in}")
            if validated_out is not None:
                extra.append(f"output_tokens={validated_out}")
            if validated_in is not None and validated_out is not None:
                extra.append(f"total_tokens={validated_in + validated_out}")
            if validated_amount is not None:
                extra.append(f"cost_usd={validated_amount}")
                extra.append("cost_source=manual_reconcile")
            next_amount = validated_amount if validated_amount is not None else row["amount_est"]
        else:
            next_amount = 0.0
        if note is not None and note.strip():
            extra.append(f"reconcile_note={_encode_basis_token(note)}")

        next_basis = _append_basis(row["usage_basis"], extra)
        cur = conn.execute(
            "UPDATE ledger SET status = ?, amount_est = ?, usage_basis = ? "
            "WHERE call_ref = ? AND status = 'unknown'",
            (status, next_amount, next_basis, call_ref),
        )
        if cur.rowcount != 1:
            if started_tx:
                conn.rollback()
            raise ReconcileStateError("核销并发冲突，请刷新后重试")
        conn.commit()
        updated = get_by_ref(conn, call_ref)
        return {
            "reconciled": True,
            "idempotent_replay": False,
            "item": dict(updated),
        }
    except Exception:
        if started_tx and conn.in_transaction:
            conn.rollback()
        raise
