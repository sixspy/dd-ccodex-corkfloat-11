"""race_cf_f11_sign · 印签孔级锁争用复演。

用法：
    python scripts/race_cf_f11_sign.py [--db PATH] [--rounds N]

每轮在两条独立 SQLite 连接上同时起跑，校验「单成」：
1. 双印合格签 → 只有一张签落地，正式孔级栏只灌一次；
2. 双改正式孔级（同版本）→ 只落一版；
3. 印签与草稿投袋 → 草稿不会被灌两次。

退码 0 表示全部单成；非 0 打印失败轮次与证据。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend import aperture_flow, float_seal_flow, sign_grade_flow  # noqa: E402
from backend.db import bootstrap, connect  # noqa: E402


def _conn(path: Path) -> sqlite3.Connection:
    c = connect(path)
    c.execute("PRAGMA busy_timeout=10000")
    return c


def _blank(conn: sqlite3.Connection, code: str) -> int:
    cur = conn.execute(
        """
        INSERT INTO cork_blanks(batch_code, forest_lot, grain_count, nominal_mm, status,
          float_sealed, note, created_at, operator, origin_year)
        VALUES(?, '争用脚本', 1000, 23.0, '待浮选', 0, '', '2026-01-01T00:00:00Z', 'corker', 2026)
        """,
        (code,),
    )
    conn.commit()
    return int(cur.lastrowid)


def _seal_and_formal(conn: sqlite3.Connection, bid: int, code: str) -> None:
    tank_id = int(
        conn.execute("SELECT id FROM float_tanks WHERE status='待机' ORDER BY id LIMIT 1").fetchone()[
            "id"
        ]
    )
    run = float_seal_flow.open_float_run(
        conn, run_code=f"FR-{code}", blank_id=bid, tank_id=tank_id, operator="corker"
    )
    seal = float_seal_flow.record_seal_draft(
        conn,
        seal_code=f"FS-{code}",
        run_id=int(run["id"]),
        measured_rd=220.0,
        density_grade="中档",
        operator="corker",
    )
    float_seal_flow.finalize_seal(conn, int(seal["id"]), "corker")
    pick = aperture_flow.create_pick_draft(
        conn,
        pick_code=f"AP-{code}",
        blank_id=bid,
        target_mm=23.0,
        measured_mm=23.02,
        ovality_pct=0.3,
        operator="corker",
    )
    aperture_flow.promote_pick_formal(conn, pick["id"], "corker")


def _race(fn_a, fn_b) -> list[tuple[str, object]]:
    out: list[list[tuple[str, object]]] = [[], []]
    barrier = threading.Barrier(2)

    def wrap(idx: int, fn) -> None:
        barrier.wait()
        c = _conn(PATH)
        try:
            out[idx].append(("ok", fn(c)))
        except Exception as exc:  # noqa: BLE001 - 记录拒绝与竞争结果
            out[idx].append(("err", f"{type(exc).__name__}: {exc}"))
        finally:
            c.close()

    ta = threading.Thread(target=wrap, args=(0, fn_a))
    tb = threading.Thread(target=wrap, args=(1, fn_b))
    ta.start()
    tb.start()
    ta.join()
    tb.join()
    return out[0] + out[1]


PATH: Path


def _ok(results: list[tuple[str, object]]) -> list[tuple[str, object]]:
    return [r for r in results if r[0] == "ok"]


def round_print(path: Path, tag: str) -> list[str]:
    c = _conn(path)
    bid = _blank(c, f"BLK-RS-{tag}")
    _seal_and_formal(c, bid, f"RS-{tag}")
    c.close()

    def one(code: str):
        return lambda conn: sign_grade_flow.print_sign(
            conn, blank_id=bid, sign_code=code, operator="corker"
        )

    results = _race(one(f"SG-RS-{tag}-1"), one(f"SG-RS-{tag}-2"))
    problems: list[str] = []
    if len(_ok(results)) != 1:
        problems.append(f"双印签应单成，实得 {results}")
    c = _conn(path)
    n_signs = c.execute(
        "SELECT COUNT(*) AS c FROM sign_marks WHERE blank_id=? AND state IN ('已印','历史补录')",
        (bid,),
    ).fetchone()["c"]
    ver = c.execute("SELECT hole_grade_version FROM cork_blanks WHERE id=?", (bid,)).fetchone()[
        "hole_grade_version"
    ]
    if n_signs != 1:
        problems.append(f"印签落地数={n_signs}，应为 1")
    if int(ver or 0) != 1:
        problems.append(f"孔级栏版本={ver}，应只灌一次（1）")
    c.close()
    return problems


def round_edit(path: Path, tag: str) -> list[str]:
    c = _conn(path)
    bid = _blank(c, f"BLK-RE-{tag}")
    _seal_and_formal(c, bid, f"RE-{tag}")
    sign_grade_flow.print_sign(c, blank_id=bid, sign_code=f"SG-RE-{tag}", operator="corker")
    ver = int(
        c.execute("SELECT hole_grade_version FROM cork_blanks WHERE id=?", (bid,)).fetchone()[
            "hole_grade_version"
        ]
    )
    c.close()

    def one(grade: str):
        return lambda conn: sign_grade_flow.edit_formal_hole_grade(
            conn, blank_id=bid, grade=grade, expected_version=ver, operator="corker"
        )

    results = _race(one("特级"), one("一级"))
    problems: list[str] = []
    if len(_ok(results)) != 1:
        problems.append(f"双改正式栏应单成，实得 {results}")
    c = _conn(path)
    fin = int(
        c.execute("SELECT hole_grade_version FROM cork_blanks WHERE id=?", (bid,)).fetchone()[
            "hole_grade_version"
        ]
    )
    if fin != ver + 1:
        problems.append(f"终版={fin}，应为 {ver + 1}")
    c.close()
    return problems


def round_draft_print(path: Path, tag: str) -> list[str]:
    c = _conn(path)
    bid = _blank(c, f"BLK-RD-{tag}")
    _seal_and_formal(c, bid, f"RD-{tag}")
    c.close()

    def draft(conn):
        return sign_grade_flow.add_hole_draft(
            conn, blank_id=bid, grade="一级", operator="corker"
        )

    def sign(conn):
        return sign_grade_flow.print_sign(
            conn, blank_id=bid, sign_code=f"SG-RD-{tag}", operator="corker"
        )

    results = _race(draft, sign)
    problems: list[str] = []
    c = _conn(path)
    n_signs = c.execute(
        "SELECT COUNT(*) AS c FROM sign_marks WHERE blank_id=? AND state IN ('已印','历史补录')",
        (bid,),
    ).fetchone()["c"]
    poured = c.execute(
        "SELECT COUNT(*) AS c FROM hole_grade_drafts WHERE blank_id=? AND state='已灌'", (bid,)
    ).fetchone()["c"]
    pending = c.execute(
        "SELECT COUNT(*) AS c FROM hole_grade_drafts WHERE blank_id=? AND state='草稿'", (bid,)
    ).fetchone()["c"]
    # 争用允许两种单成：印签赢（草稿留在袋里或随后被拒）/ 草稿赢（印签被锁拒，可重试）。
    # 禁止的是：签落地两次、草稿被灌两次、或草稿已灌而正式栏未随之推进。
    if n_signs > 1:
        problems.append(f"草稿×印签下签数={n_signs}，应 ≤1；{results}")
    if poured > 1:
        problems.append(f"草稿袋被灌 {poured} 次，应 ≤1")
    if poured == 1 and n_signs == 1:
        ver = int(
            c.execute("SELECT hole_grade_version FROM cork_blanks WHERE id=?", (bid,)).fetchone()[
                "hole_grade_version"
            ]
        )
        if ver != 1:
            problems.append(f"草稿已灌但正式栏版本={ver}，应为 1")
    if n_signs == 1 and pending != 0:
        problems.append(f"印签已落地却仍有 {pending} 份草稿未灌，原子性受损")
    c.close()
    return problems


def main() -> int:
    ap = argparse.ArgumentParser(description="cf_f11 印签孔级锁争用复演")
    ap.add_argument("--db", default="")
    ap.add_argument("--rounds", type=int, default=3)
    args = ap.parse_args()

    global PATH
    if args.db:
        PATH = Path(args.db)
    else:
        tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tmp.close()
        PATH = Path(tmp.name)
    os.environ["CORKFLOAT_DB"] = str(PATH)
    bootstrap(PATH)

    failures: list[str] = []
    for i in range(args.rounds):
        failures += [f"[print r{i}] {p}" for p in round_print(PATH, f"P{i}")]
        failures += [f"[edit r{i}] {p}" for p in round_edit(PATH, f"E{i}")]
        failures += [f"[draft×print r{i}] {p}" for p in round_draft_print(PATH, f"D{i}")]

    if failures:
        print("FAIL_RACE_CF_F11_SIGN")
        for f in failures:
            print(" -", f)
        return 1
    print(f"PASS_RACE_CF_F11_SIGN rounds={args.rounds} db={PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
