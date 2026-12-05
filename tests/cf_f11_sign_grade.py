"""cf_f11 印签门禁：合格签未印，孔级正式栏禁手改（乙案）。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import app  # noqa: E402
from backend.db import bootstrap  # noqa: E402
from backend import aperture_flow, float_seal_flow, sign_grade_flow  # noqa: E402
from backend.rules import RuleError  # noqa: E402


@pytest.fixture(scope="module")
def client():
    bootstrap()
    with TestClient(app) as c:
        yield c


def _login(client: TestClient, user="corker", password="float-demo") -> dict:
    r = client.post("/api/login", json={"username": user, "password": password})
    assert r.status_code == 200, r.text
    return {"X-Token": r.json()["token"]}


def _formal_pick(conn, blank_id: int, code: str) -> int:
    existing = conn.execute(
        "SELECT id FROM aperture_picks WHERE pick_code=?", (code,)
    ).fetchone()
    if existing:
        return int(existing["id"])
    blank = conn.execute("SELECT * FROM cork_blanks WHERE id=?", (blank_id,)).fetchone()
    pick = aperture_flow.create_pick_draft(
        conn,
        pick_code=code,
        blank_id=blank_id,
        target_mm=float(blank["nominal_mm"]),
        measured_mm=float(blank["nominal_mm"]) + 0.02,
        ovality_pct=0.3,
        operator="corker",
    )
    aperture_flow.promote_pick_formal(conn, pick["id"], "corker")
    return int(pick["id"])


def _fresh_blank(conn, code: str, sealed: bool = True, tank_id: int = 1) -> int:
    """造一台全新冲坯，避免用种子批次造成用例互相踩状态。"""
    cur = conn.execute(
        """
        INSERT INTO cork_blanks(batch_code, forest_lot, grain_count, nominal_mm, status,
          float_sealed, note, created_at, operator, origin_year)
        VALUES(?, '夹具林班', 800, 22.0, '已封存', ?, '', '2026-01-01T00:00:00Z', 'corker', 2026)
        """,
        (code, 1 if sealed else 0),
    )
    conn.commit()
    return int(cur.lastrowid)


def _start_float_run(conn, blank_id: int, code: str) -> int:
    """为夹具冲坯开一条浮选运行并落真封存，正式检选才可升正。"""
    tank_id = int(
        conn.execute("SELECT id FROM float_tanks WHERE status='待机' ORDER BY id LIMIT 1").fetchone()[
            "id"
        ]
    )
    run = float_seal_flow.open_float_run(
        conn, run_code=f"FR-{code}", blank_id=blank_id, tank_id=tank_id, operator="corker"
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
    return int(seal["id"])


def test_unprinted_formal_edit_rejected(client):
    conn = bootstrap()
    bid = _fresh_blank(conn, "BLK-F11-A", sealed=False)
    _start_float_run(conn, bid, "F11-A")
    _formal_pick(conn, bid, "AP-F11-A")
    h = _login(client)
    col = client.get(f"/api/hole-grades/{bid}", headers=h).json()["data"]
    assert col["signed"] is False
    assert col["formal_locked"] is True
    assert col["formal_hole_grade"] == ""
    r = client.post(
        "/api/hole-grades/edit",
        headers=h,
        json={"blank_id": bid, "grade": "特级", "expected_version": col["hole_grade_version"]},
    )
    assert r.status_code == 400
    assert "未印" in r.json()["error"] and "禁手改" in r.json()["error"]
    row = conn.execute("SELECT hole_grade FROM cork_blanks WHERE id=?", (bid,)).fetchone()
    assert (row["hole_grade"] or "") == ""


def test_draft_bag_then_atomic_pour_on_print(client):
    conn = bootstrap()
    bid = _fresh_blank(conn, "BLK-F11-B", sealed=False)
    _start_float_run(conn, bid, "F11-B")
    _formal_pick(conn, bid, "AP-F11-B")
    h = _login(client)
    r = client.post(
        "/api/hole-grades/drafts",
        headers=h,
        json={"blank_id": bid, "grade": "一级", "note": "手工复检"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["item"]["state"] == "草稿"
    col = client.get(f"/api/hole-grades/{bid}", headers=h).json()["data"]
    assert col["pending_drafts"] == 1
    assert col["formal_hole_grade"] == ""  # 草稿袋不进正式栏

    r = client.post(
        "/api/signs/print",
        headers=h,
        json={"blank_id": bid, "sign_code": "SG-F11-B", "note": "合格签"},
    )
    assert r.status_code == 200, r.text
    col = client.get(f"/api/hole-grades/{bid}", headers=h).json()["data"]
    assert col["signed"] is True
    assert col["formal_hole_grade"] == "一级"
    assert col["formal_locked"] is False
    assert col["hole_grade_version"] == 1
    assert col["pending_drafts"] == 0
    poured = [d for d in col["drafts"] if d["state"] == "已灌"]
    assert poured and poured[0]["sign_id"] == r.json()["item"]["id"]


def test_print_requires_qualified_formal_pick(client):
    conn = bootstrap()
    bid = _fresh_blank(conn, "BLK-F11-C")
    h = _login(client)
    r = client.post(
        "/api/signs/print",
        headers=h,
        json={"blank_id": bid, "sign_code": "SG-F11-NOPICK"},
    )
    assert r.status_code == 400
    assert "合格正式检选" in r.json()["error"]
    assert sign_grade_flow.latest_sign(conn, bid) is None


def test_duplicate_sign_refused(client):
    conn = bootstrap()
    bid = _fresh_blank(conn, "BLK-F11-D", sealed=False)
    _start_float_run(conn, bid, "F11-D")
    _formal_pick(conn, bid, "AP-F11-D")
    h = _login(client)
    r1 = client.post(
        "/api/signs/print", headers=h, json={"blank_id": bid, "sign_code": "SG-F11-D"}
    )
    assert r1.status_code == 200, r1.text
    r2 = client.post(
        "/api/signs/print", headers=h, json={"blank_id": bid, "sign_code": "SG-F11-D2"}
    )
    assert r2.status_code == 400
    assert "已印" in r2.json()["error"]


def test_post_sign_edit_requires_matching_version(client):
    conn = bootstrap()
    bid = _fresh_blank(conn, "BLK-F11-E", sealed=False)
    _start_float_run(conn, bid, "F11-E")
    _formal_pick(conn, bid, "AP-F11-E")
    h = _login(client)
    r = client.post(
        "/api/signs/print", headers=h, json={"blank_id": bid, "sign_code": "SG-F11-E"}
    )
    assert r.status_code == 200, r.text
    col = client.get(f"/api/hole-grades/{bid}", headers=h).json()["data"]
    ver = col["hole_grade_version"]
    ok = client.post(
        "/api/hole-grades/edit",
        headers=h,
        json={"blank_id": bid, "grade": "特级", "expected_version": ver},
    )
    assert ok.status_code == 200, ok.text
    col2 = client.get(f"/api/hole-grades/{bid}", headers=h).json()["data"]
    assert col2["formal_hole_grade"] == "特级"
    stale = client.post(
        "/api/hole-grades/edit",
        headers=h,
        json={"blank_id": bid, "grade": "合格", "expected_version": ver},
    )
    assert stale.status_code == 400
    assert "版本" in stale.json()["error"]


def test_viewer_cannot_draft_or_edit(client):
    h = _login(client, user="viewer")
    r = client.post(
        "/api/hole-grades/drafts",
        headers=h,
        json={"blank_id": 3, "grade": "一级"},
    )
    assert r.status_code == 401
    r = client.post(
        "/api/hole-grades/edit",
        headers=h,
        json={"blank_id": 3, "grade": "一级", "expected_version": 2},
    )
    assert r.status_code == 401


def test_hole_grade_value_whitelist():
    conn = bootstrap()
    bid = _fresh_blank(conn, "BLK-F11-W")
    with pytest.raises(RuleError):
        sign_grade_flow.add_hole_draft(conn, blank_id=bid, grade="随便", operator="corker")
