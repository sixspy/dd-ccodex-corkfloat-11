"""批次写锁：冲坯 / 浮选槽 / 垛位争用。"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone

from backend.rules import RuleError

LEASE_SECONDS = 30


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _expired(since: str, lease_seconds: int) -> bool:
    try:
        stamp = datetime.strptime(since, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return True
    return _now_dt() - stamp > timedelta(seconds=lease_seconds)


def acquire(
    conn: sqlite3.Connection,
    lock_key: str,
    holder: str,
    note: str = "",
    *,
    lease_seconds: int = LEASE_SECONDS,
) -> dict:
    """原子占锁。

    单条 UPSERT 完成「占 / 刷 / 接管过期租约」，SQLite 写锁保证跨连接不双占：
    持有人不是自己、且租约未过期时 WHERE 令更新跳过，随后读回旧持有人即拒绝。
    过期租约允许接管——业务写路径都在 BEGIN IMMEDIATE 内复核版本/印签，接管安全。
    """
    stale_before = (_now_dt() - timedelta(seconds=lease_seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn.execute(
        """
        INSERT INTO flow_locks(lock_key, holder, note, since)
        VALUES(?,?,?,?)
        ON CONFLICT(lock_key) DO UPDATE SET
          holder=excluded.holder, note=excluded.note, since=excluded.since
        WHERE flow_locks.holder = excluded.holder OR flow_locks.since <= ?
        """,
        (lock_key, holder, note, _now(), stale_before),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM flow_locks WHERE lock_key=?", (lock_key,)).fetchone()
    if row is None or row["holder"] != holder:
        raise RuleError(f"锁已被 {row['holder'] if row else '他人'} 占用")
    return dict(row)


def release(conn: sqlite3.Connection, lock_key: str, holder: str) -> None:
    row = conn.execute("SELECT * FROM flow_locks WHERE lock_key=?", (lock_key,)).fetchone()
    if not row:
        return
    if row["holder"] != holder:
        raise RuleError("无权释放他人持有的锁")
    conn.execute("DELETE FROM flow_locks WHERE lock_key=?", (lock_key,))
    conn.commit()


def list_locks(conn: sqlite3.Connection) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM flow_locks ORDER BY lock_key")]


def touch(conn: sqlite3.Connection, lock_key: str, holder: str) -> None:
    """续租：仅持有人可刷新时间戳。"""
    row = conn.execute("SELECT * FROM flow_locks WHERE lock_key=?", (lock_key,)).fetchone()
    if not row:
        raise RuleError("锁不存在")
    if row["holder"] != holder:
        raise RuleError("非持有人无法续租")
    conn.execute("UPDATE flow_locks SET since=? WHERE lock_key=?", (_now(), lock_key))
    conn.commit()