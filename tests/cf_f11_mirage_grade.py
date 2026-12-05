"""cf_f11 幻象门禁：页面/API 不得把「未印签」的孔级栏渲染成可改，
也不得让未印签的孔级值冒充已发分测（出库）资格。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import app  # noqa: E402
from backend.db import bootstrap  # noqa: E402
from backend import aperture_flow, float_seal_flow, sign_grade_flow  # noqa: E402


@pytest.fixture(scope="module")
def client():
    bootstrap()
    with TestClient(app) as c:
        yield c


def _login(client: TestClient, user="corker") -> dict:
    r = client.post("/api/login", json={"username": user, "password": "float-demo"})
    assert r.status_code == 200, r.text
    return {"X-Token": r.json()["token"]}


def _blank(conn, code: str, sealed: bool = True) -> int:
    cur = conn.execute(
        """
        INSERT INTO cork_blanks(batch_code, forest_lot, grain_count, nominal_mm, status,
          float_sealed, note, created_at, operator, origin_year)
        VALUES(?, '幻象夹具', 900, 24.0, '已封存', ?, '', '2026-01-01T00:00:00Z', 'corker', 2026)
        """,
        (code, 1 if sealed else 0),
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
    blank = conn.execute("SELECT nominal_mm FROM cork_blanks WHERE id=?", (bid,)).fetchone()
    pick = aperture_flow.create_pick_draft(
        conn,
        pick_code=code,
        blank_id=bid,
        target_mm=float(blank["nominal_mm"]),
        measured_mm=float(blank["nominal_mm"]) + 0.02,
        ovality_pct=0.3,
        operator="corker",
    )
    aperture_flow.promote_pick_formal(conn, pick["id"], "corker")
    return int(pick["id"])


def test_hole_column_exposes_lock_not_editable(client):
    conn = bootstrap()
    bid = _blank(conn, "BLK-MIR-A", sealed=False)
    _start_float_run(conn, bid, "MIR-A")
    _formal(conn, bid, "AP-MIR-A")
    h = _login(client)
    col = client.get(f"/api/hole-grades/{bid}", headers=h).json()["data"]
    # 未印签：可改标志必须为假，正式值必须为空，界面据此渲染「只读·锁定」
    assert col["editable"] is False
    assert col["formal_locked"] is True
    assert col["formal_hole_grade"] == ""
    assert col["sign_code"] == ""


def test_list_endpoint_marks_unprinted_as_locked(client):
    conn = bootstrap()
    bid = _blank(conn, "BLK-MIR-B", sealed=False)
    _start_float_run(conn, bid, "MIR-B")
    _formal(conn, bid, "AP-MIR-B")
    h = _login(client)
    items = client.get("/api/hole-grades", headers=h).json()["items"]
    row = next(x for x in items if x["blank_id"] == bid)
    assert row["editable"] is False and row["formal_locked"] is True
    assert row["formal_hole_grade"] == ""


def test_unprinted_grade_does_not_ship(client):
    """假孔级可发分测：未印签的批次即便有正式检选也不能走到出库扣粒。"""
    conn = bootstrap()
    bid = _blank(conn, "BLK-MIR-C", sealed=False)
    _start_float_run(conn, bid, "MIR-C")
    _formal(conn, bid, "AP-MIR-C")
    h = _login(client)
    # 未印签，先开消毒批次
    r = client.post(
        "/api/steam/batches",
        headers=h,
        json={
            "batch_code": "ST-MIR-C",
            "blank_id": bid,
            "pick_id": _formal_id(conn, bid),
            "minutes": 45,
            "temp_c": 102,
        },
    )
    assert r.status_code == 200, r.text
    steam_id = r.json()["item"]["id"]
    # 结批必须被合格签门禁挡住——否则假孔级就能流到分测
    rc = client.post(f"/api/steam/batches/{steam_id}/close", headers=h)
    assert rc.status_code == 400, rc.text
    assert "合格签" in rc.json()["error"]
    open_row = conn.execute("SELECT closed FROM steam_batches WHERE id=?", (steam_id,)).fetchone()
    assert int(open_row["closed"]) == 0

    # 未结批也入不了垛，更发不了分测
    rs = client.post(
        "/api/stacks",
        headers=h,
        json={
            "stack_code": "SK-MIR-C",
            "blank_id": bid,
            "steam_batch_id": steam_id,
            "bay_code": "南垛-01",
            "grain_total": 100,
        },
    )
    assert rs.status_code == 400
    # 未印签时正式孔级栏不会被偷偷填上，分测口径无从生成
    col = client.get(f"/api/hole-grades/{bid}", headers=h).json()["data"]
    assert col["signed"] is False and col["formal_hole_grade"] == ""


def _formal_id(conn, bid: int) -> int:
    return int(
        conn.execute(
            "SELECT id FROM aperture_picks WHERE blank_id=? AND mode='正式' ORDER BY id DESC LIMIT 1",
            (bid,),
        ).fetchone()["id"]
    )


def test_unprinted_sign_cannot_be_forged_by_empty_code(client):
    conn = bootstrap()
    bid = _blank(conn, "BLK-MIR-D", sealed=False)
    _start_float_run(conn, bid, "MIR-D")
    _formal(conn, bid, "AP-MIR-D")
    h = _login(client)
    r = client.post("/api/signs/print", headers=h, json={"blank_id": bid, "sign_code": "   "})
    assert r.status_code == 400
    assert "印签号" in r.json()["error"]
    assert not sign_grade_flow.is_signed(conn, bid)


def test_frontend_has_no_unprinted_editable_path(client):
    """前端源码必须存在「未印签禁手改」可见提示，且未印签时不渲染编辑成功文案。"""
    r = client.get("/static/js/views/aperture_desk.js")
    assert r.status_code == 200
    body = r.text
    assert "合格签未印前，孔级正式栏只读" in body
    assert "formal_locked" in body
    r2 = client.get("/static/js/views/hole_desk.js")
    assert r2.status_code == 200
    assert "未印签的手改只能投草稿袋" in r2.text
