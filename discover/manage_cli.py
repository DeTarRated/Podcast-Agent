"""发现层·Web / Node 窄 JSON CLI 入口；仅用于订阅源与发现策略管理。"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from datetime import datetime, timezone
from typing import Optional

from discover import manage
from pipeline.scribe import _load_dotenv
from state import db


def _payload() -> dict:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    value = json.loads(raw)
    if not isinstance(value, dict):
        raise ValueError("CLI 输入必须是 JSON object")
    return value


def _open(path: Optional[str]) -> sqlite3.Connection:
    if path:
        conn = db.connect(path)
        db.init_schema(conn)
        return conn
    return db.open_default()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="发现层管理 JSON CLI")
    parser.add_argument("command")
    parser.add_argument("--db")
    parser.add_argument("--now")
    args = parser.parse_args(argv)
    _load_dotenv()
    try:
        payload = _payload()
        now = args.now or datetime.now(timezone.utc).isoformat(timespec="seconds")
        conn = _open(args.db)
        try:
            data = manage.dispatch(conn, args.command, payload, now=now)
        finally:
            conn.close()
        print(json.dumps({"status": "success", "data": data}, ensure_ascii=False))
        return 0
    except manage.DiscoverManageError as exc:
        result = {
            "status": "failed",
            "error": {"code": exc.code, "message": exc.message, "details": exc.details},
        }
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        result = {
            "status": "failed",
            "error": {"code": "validation_error", "message": f"输入校验失败: {exc}", "details": {}},
        }
    except (sqlite3.Error, OSError):
        result = {
            "status": "failed",
            "error": {"code": "internal_error", "message": "发现层配置操作失败", "details": {}},
        }
    print(json.dumps(result, ensure_ascii=False))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
