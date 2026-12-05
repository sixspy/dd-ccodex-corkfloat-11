"""合格签印签与孔级正式栏（乙案：草稿袋 → 印签原子灌入）。

主链路不变量：
    合格签未印前，孔级正式栏禁手改。

- 手改值只能进 `hole_grade_drafts` 草稿袋（state=草稿）；
- 正式栏 `cork_blanks.hole_grade` 在印签前只读；
- 印签动作在同一事务内：写 `sign_marks`（已印）并把草稿袋最新值灌入正式栏；
- 印签后正式栏才允许带版本号手改。

并发以「印签孔级锁」（`sign-grade:<blank_id>`）串行化；持锁人带一次性
nonce，同一账号的两个请求也不能双占、双成。所有写路径都校验
`expected_version`，陈旧提交直接拒绝。
"""
from __future__ import annotations

import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Any

from backend import mutex
from backend.policy import audit, latest_aperture_formal
from backend.rules import RuleError, assert_blank_exists, assert_hole_grade_value

SIGN_PRINTED_STATES = ("已印", "历史补录")
LOCK_PREFIX = "sign-grade"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def lock_key(blank_id: int) -> str:
    return f"{LOCK_PREFIX}:{int(blank_id)}"


def _blank(conn: sqlite3.Connection, blank_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM cork_blanks WHERE id=?", (blank_id,)).fetchone()
    assert_blank_exists(dict(row) if row else None)
    return row


def latest_sign(conn: sqlite3.Connection, blank_id: int) -> dict[str, Any] | None:
    """最近一条真正印出的合格签；草稿/作废签不算已印。"""
    row = conn.execute(
        f"""
        SELECT * FROM sign_marks
        WHERE blank_id=? AND state IN ({",".join("?" for _ in SIGN_PRINTED_STATES)})
        ORDER BY id DESC LIMIT 1
        """,
        (int(blank_id), *SIGN_PRINTED_STATES),
    ).fetchone()
    return dict(row) if row else None


def is_signed(conn: sqlite3.Connection, blank_id: int) -> bool:
    return latest_sign(conn, blank_id) is not None


def _drafts(conn: sqlite3.Connection, blank_id: int, state: str = "草稿") -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM hole_grade_drafts WHERE blank_id=? AND state=? ORDER BY id",
        (int(blank_id), state),
    ).fetchall()
    return [dict(r) for r in rows]


def recent_drafts(conn: sqlite3.Connection, blank_id: int, limit: int = 20) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM hole_grade_drafts WHERE blank_id=? ORDER BY id DESC LIMIT ?",
        (int(blank_id), limit),
    ).fetchall()
    return [dict(r) for r in rows]


def hole_column(conn: sqlite3.Connection, blank_id: int) -> dict[str, Any]:
    """孔级栏展示口径：未印签时正式栏锁定，草稿袋单列且不算正式值。"""
    blank = _blank(conn, blank_id)
    sign = latest_sign(conn, blank_id)
    pending = _drafts(conn, blank_id)
    return {
        "blank_id": int(blank_id),
        "batch_code": blank["batch_code"],
        "signed": sign is not None,
        "sign_code": sign["sign_code"] if sign else "",
        "printed_at": sign["printed_at"] if sign else "",
        "editable": sign is not None,
        "formal_locked": sign is None,
        "formal_hole_grade": (blank["hole_grade"] or "") if sign else "",
        "hole_grade_version": int(blank["hole_grade_version"] or 0),
        "drafts": recent_drafts(conn, blank_id),
        "pending_drafts": len(pending),
        "note": "合格签未印，孔级栏只读；手改值仅进草稿袋。",
    }


def add_hole_draft(
    conn: sqlite3.Connection,
    *,
    blank_id: int,
    grade: str,
    operator: str,
    note: str = "",
) -> dict[str, Any]:
    """未印签时的手改入口：只写草稿袋，绝不触碰正式栏。"""
    assert_hole_grade_value(grade)
    _blank(conn, blank_id)
    key, holder = _claim(conn, blank_id, operator, "孔级草稿")
    try:
        if is_signed(conn, blank_id):
            raise RuleError("合格签已印，孔级栏直改，勿再投草稿袋")
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                """
                INSERT INTO hole_grade_drafts(blank_id, grade, note, state, operator, created_at)
                VALUES(?,?,?, '草稿', ?, ?)
                """,
                (int(blank_id), grade, note, operator, _now()),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    finally:
        _release(conn, key, holder)
    audit(conn, operator, "hole_grade_draft", f"blank:{blank_id}", grade)
    drafts = _drafts(conn, blank_id)
    return drafts[-1]


def print_sign(
    conn: sqlite3.Connection,
    *,
    blank_id: int,
    sign_code: str,
    operator: str,
    note: str = "",
) -> dict[str, Any]:
    """印合格签：校验合格正式检选，同一事务落签并把草稿袋灌入正式栏。"""
    if not (sign_code or "").strip():
        raise RuleError("印签号不能为空")
    blank = _blank(conn, blank_id)
    if blank["status"] == "作废":
        raise RuleError("冲坯已作废，禁止印签")
    key, holder = _claim(conn, blank_id, operator, "印签")
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if is_signed(conn, blank_id):
                raise RuleError("该冲坯已印合格签")
            dup = conn.execute("SELECT id FROM sign_marks WHERE sign_code=?", (sign_code,)).fetchone()
            if dup:
                raise RuleError("印签号重复")
            pick = latest_aperture_formal(conn, blank_id)
            if not pick:
                raise RuleError("无合格正式检选，禁止印合格签")
            pending = _drafts(conn, blank_id)
            pour_grade = pending[-1]["grade"] if pending else pick["grade"]
            assert_hole_grade_value(pour_grade)
            cur = conn.execute(
                """
                INSERT INTO sign_marks(sign_code, blank_id, pick_id, state, printed_at, operator, note)
                VALUES(?,?,?, '已印', ?, ?, ?)
                """,
                (sign_code, int(blank_id), int(pick["id"]), _now(), operator, note),
            )
            sign_id = int(cur.lastrowid)
            conn.execute(
                """
                UPDATE cork_blanks
                SET hole_grade=?, hole_grade_version=COALESCE(hole_grade_version,0)+1
                WHERE id=?
                """,
                (pour_grade, int(blank_id)),
            )
            if pending:
                conn.execute(
                    """
                    UPDATE hole_grade_drafts SET state='已灌', sign_id=?, poured_at=?
                    WHERE blank_id=? AND state='草稿'
                    """,
                    (sign_id, _now(), int(blank_id)),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    finally:
        _release(conn, key, holder)
    audit(conn, operator, "sign_print", sign_code, f"blank:{blank_id}→{pour_grade}")
    return dict(conn.execute("SELECT * FROM sign_marks WHERE id=?", (sign_id,)).fetchone())


def edit_formal_hole_grade(
    conn: sqlite3.Connection,
    *,
    blank_id: int,
    grade: str,
    expected_version: int,
    operator: str,
    note: str = "",
) -> dict[str, Any]:
    """印签后手改正式孔级栏；未印签直接拒绝。版本陈旧亦拒绝。"""
    assert_hole_grade_value(grade)
    _blank(conn, blank_id)
    key, holder = _claim(conn, blank_id, operator, "孔级手改")
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            if not is_signed(conn, blank_id):
                raise RuleError("合格签未印，孔级栏禁手改")
            row = conn.execute(
                "SELECT hole_grade_version FROM cork_blanks WHERE id=?", (int(blank_id),)
            ).fetchone()
            current = int(row["hole_grade_version"] or 0)
            if expected_version != current:
                raise RuleError(f"孔级栏版本已变（当前 {current}），请刷新后重试")
            conn.execute(
                """
                UPDATE cork_blanks
                SET hole_grade=?, hole_grade_version=hole_grade_version+1
                WHERE id=?
                """,
                (grade, int(blank_id)),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
    finally:
        _release(conn, key, holder)
    audit(conn, operator, "hole_grade_edit", f"blank:{blank_id}", grade)
    return hole_column(conn, blank_id)


def _claim(conn: sqlite3.Connection, blank_id: int, operator: str, scope: str) -> tuple[str, str]:
    key = lock_key(blank_id)
    holder = f"{operator}#{secrets.token_hex(6)}"
    mutex.acquire(conn, key, holder, f"{scope} · {operator}")
    return key, holder


def _release(conn: sqlite3.Connection, key: str, holder: str) -> None:
    try:
        mutex.release(conn, key, holder)
    except RuleError:
        # 锁已被他人接管时不再二次释放，避免误删。
        pass


def list_signs(conn: sqlite3.Connection, blank_id: int | None = None) -> list[dict[str, Any]]:
    if blank_id:
        rows = conn.execute(
            "SELECT * FROM sign_marks WHERE blank_id=? ORDER BY id DESC", (int(blank_id),)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM sign_marks ORDER BY id DESC LIMIT 80").fetchall()
    return [dict(r) for r in rows]


def list_hole_drafts(conn: sqlite3.Connection, blank_id: int | None = None) -> list[dict[str, Any]]:
    if blank_id:
        rows = conn.execute(
            "SELECT * FROM hole_grade_drafts WHERE blank_id=? ORDER BY id DESC", (int(blank_id),)
        ).fetchall()
    else:
        rows = conn.execute("SELECT * FROM hole_grade_drafts ORDER BY id DESC LIMIT 80").fetchall()
    return [dict(r) for r in rows]
