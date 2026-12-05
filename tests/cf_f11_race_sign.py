"""cf_f11 争用：印签孔级锁（sign-grade:<blank_id>）必须令双写单成。

覆盖：
- 双印签 → 只有一张合格签落地，另一次被拒；
- 双改正式孔级（同版本）→ 只有一版落地；
- 印签与孔级草稿争用 → 正式栏只由印签事务灌入一次。
"""
from __future__ import annotations

import sqlite3
import tempfile
import threading
from pathlib import Path

import pytest

from backend import aperture_flow, float_seal_flow, sign_grade_flow
from backend.db import bootstrap, connect


@pytest.fixture(scope="module")
def db_file() -> Path:
    tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
    tmp.close()
    path = Path(tmp.name)
    bootstrap(path)
    yield path


def _conn(path: Path) -> sqlite3.Connection:
    c = connect(path)
    c.execute("PRAGMA busy_timeout=10000")
    return c


def _blank(conn, code: str) -> int:
    cur = conn.execute(
        """
        INSERT INTO cork_blanks(batch_code, forest_lot, grain_count, nominal_mm, status,
          float_sealed, note, created_at, operator, origin_year)
        VALUES(?, '争用夹具', 1000, 23.0, '已封存', 1, '', '2026-01-01T00:00:00Z', 'corker', 2026)
        """,
        (code,),
    )
    conn.commit()
    return int(cur.lastrowid)


def _start_float_run(conn, blank_id: int, code: str) -> int:
    tank_id = int(
        conn.execute("SELECT id FROM float_tanks WHERE status='待机' ORDER BY id LIMIT 1").fetchone()["id"]
    )
    run = float_seal_flow.open_float_run(
        conn, run_code=f"FR-{code}", blank_id=blank_id, tank_id=tank_id, operator="corker"
    )
    seal = float_seal_flow.record_seal_draft(
        conn, seal_code=f"FS-{code}", run_id=int(run["id"]), measured_rd=220.0,
        density_grade="中档", operator="corker",
    )
    float_seal_flow.finalize_seal(conn, int(seal["id"]), "corker")
    return int(seal["id"])


def _formal(conn, bid: int, code: str) -> int:
    pick = aperture_flow.create_pick_draft(
        conn,
        pick_code=code,
        blank_id=bid,
        target_mm=23.0,
        measured_mm=23.02,
        ovality_pct=0.3,
        operator="corker",
    )
    aperture_flow.promote_pick_formal(conn, pick["id"], "corker")
    return int(pick["id"])


def _run_pair(fn_a, fn_b) -> tuple[list, list]:
    results: list[list] = [[], []]
    barrier = threading.Barrier(2)

    def wrap(idx, fn):
        barrier.wait()
        try:
            results[idx].append(("ok", fn()))
        except Exception as exc:  # noqa: BLE001 - 记录拒绝原因
            results[idx].append(("err", str(exc)))

    ta = threading.Thread(target=wrap, args=(0, fn_a))
    tb = threading.Thread(target=wrap, args=(1, fn_b))
    ta.start()
    tb.start()
    ta.join()
    tb.join()
    return results[0], results[1]


def test_concurrent_print_sign_single_winner(db_file):
    c0 = _conn(db_file)
    bid = _blank(c0, "BLK-RACE-A")
    _start_float_run(c0, bid, "RACE-A")
    _formal(c0, bid, "AP-RACE-A")

    def print_one(code: str):
        def _fn():
            c = _conn(db_file)
            try:
                return sign_grade_flow.print_sign(
                    c, blank_id=bid, sign_code=code, operator="corker"
                )
            finally:
                c.close()
        return _fn

    a, b = _run_pair(print_one("SG-RACE-A1"), print_one("SG-RACE-A2"))
    oks = [x for r in (a, b) for x in r if x[0] == "ok"]
    errs = [x for r in (a, b) for x in r if x[0] == "err"]
    assert len(oks) == 1, (a, b)
    assert len(errs) == 1, (a, b)
    check = _conn(db_file)
    signs = check.execute(
        "SELECT * FROM sign_marks WHERE blank_id=? AND state IN ('已印','历史补录')", (bid,)
    ).fetchall()
    assert len(signs) == 1
    assert check.execute(
        "SELECT hole_grade_version FROM cork_blanks WHERE id=?", (bid,)
    ).fetchone()["hole_grade_version"] == 1
    assert (check.execute(
        "SELECT hole_grade FROM cork_blanks WHERE id=?", (bid,)
    ).fetchone()["hole_grade"] or "") == "特级"
    check.close()


def test_concurrent_formal_edit_single_winner(db_file):
    c0 = _conn(db_file)
    bid = _blank(c0, "BLK-RACE-B")
    _start_float_run(c0, bid, "RACE-B")
    _formal(c0, bid, "AP-RACE-B")
    sign_grade_flow.print_sign(_conn(db_file), blank_id=bid, sign_code="SG-RACE-B", operator="corker")
    ver = int(
        c0.execute("SELECT hole_grade_version FROM cork_blanks WHERE id=?", (bid,)).fetchone()[
            "hole_grade_version"
        ]
    )

    def edit(grade: str):
        def _fn():
            c = _conn(db_file)
            try:
                return sign_grade_flow.edit_formal_hole_grade(
                    c, blank_id=bid, grade=grade, expected_version=ver, operator="corker"
                )
            finally:
                c.close()
        return _fn

    a, b = _run_pair(edit("特级"), edit("合格"))
    oks = [x for r in (a, b) for x in r if x[0] == "ok"]
    assert len(oks) == 1, (a, b)
    check = _conn(db_file)
    assert int(
        check.execute("SELECT hole_grade_version FROM cork_blanks WHERE id=?", (bid,)).fetchone()[
            "hole_grade_version"
        ]
    ) == ver + 1
    check.close()


def test_concurrent_draft_and_print_pour_once(db_file):
    c0 = _conn(db_file)
    bid = _blank(c0, "BLK-RACE-C")
    _start_float_run(c0, bid, "RACE-C")
    _formal(c0, bid, "AP-RACE-C")

    def draft():
        c = _conn(db_file)
        try:
            return sign_grade_flow.add_hole_draft(c, blank_id=bid, grade="一级", operator="corker")
        finally:
            c.close()

    def sign():
        c = _conn(db_file)
        try:
            return sign_grade_flow.print_sign(
                c, blank_id=bid, sign_code="SG-RACE-C", operator="corker"
            )
        finally:
            c.close()

    # 草稿与印签同时起跑。单成允许两种终局：
    #   a) 草稿先入袋 → 印签赢锁 → 灌入一次；
    #   b) 印签先赢锁 → 草稿因「已印签勿再投袋」被拒（或草稿赢锁、印签被锁拒）。
    # 禁止的是：双签落地、灌两次、正式栏推进与灌入不一致。
    a, b = _run_pair(draft, sign)
    check = _conn(db_file)
    sign_row = check.execute(
        "SELECT * FROM sign_marks WHERE blank_id=? AND state IN ('已印','历史补录')", (bid,)
    ).fetchall()
    assert len(sign_row) <= 1, (a, b)
    poured = check.execute(
        "SELECT COUNT(*) AS c FROM hole_grade_drafts WHERE blank_id=? AND state='已灌'", (bid,)
    ).fetchone()["c"]
    pending = check.execute(
        "SELECT COUNT(*) AS c FROM hole_grade_drafts WHERE blank_id=? AND state='草稿'", (bid,)
    ).fetchone()["c"]
    assert poured <= 1, (a, b)
    ver = int(
        check.execute("SELECT hole_grade_version FROM cork_blanks WHERE id=?", (bid,)).fetchone()[
            "hole_grade_version"
        ]
    )
    if sign_row and poured:
        assert ver == 1, (a, b, ver)
        assert pending == 0, ("印签已落却仍有未灌草稿", a, b)
    check.close()
