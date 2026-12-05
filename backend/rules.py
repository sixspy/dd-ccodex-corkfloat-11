"""软木浮选分选业务异常与分级口径。"""
from __future__ import annotations

from typing import Any


class RuleError(ValueError):
    """业务规则拒绝。"""


APERTURE_GRADE_BANDS = (
    ("特级", 0.02, 0.35),
    ("一级", 0.05, 0.55),
    ("合格", 0.12, 0.85),
    ("待返工", 0.25, 1.20),
)

# 孔级栏正式口径：手改值与印签灌入值都必须落在这些标签内。
FORMAL_HOLE_GRADES = ("特级", "一级", "合格", "待返工", "报废")


def assert_hole_grade_value(value: str) -> None:
    if value not in FORMAL_HOLE_GRADES:
        raise RuleError(f"孔级栏等级非法：{value!r}")


def grade_aperture(delta_mm: float, ovality_pct: float) -> str:
    """孔径偏差与椭圆度综合分级。"""
    for name, max_delta, max_oval in APERTURE_GRADE_BANDS:
        if delta_mm <= max_delta and ovality_pct <= max_oval:
            return name
    return "报废"


def assert_blank_exists(blank: dict[str, Any] | None) -> None:
    if not blank:
        raise RuleError("冲坯批次不存在")
    if blank.get("status") == "作废":
        raise RuleError("冲坯批次已作废")


def assert_float_sealed(blank: dict[str, Any] | None) -> None:
    if not blank:
        raise RuleError("冲坯批次不存在")
    if not int(blank.get("float_sealed") or 0):
        raise RuleError("浮选密度未封存，禁止正式孔径检选升正")


def assert_aperture_promoted(aperture: dict[str, Any] | None) -> None:
    if not aperture:
        raise RuleError("孔径检选记录不存在")
    if aperture.get("mode") != "正式":
        raise RuleError("非正式孔径检选，禁止进入消毒结批")
    if aperture.get("grade") in ("报废", "待返工"):
        raise RuleError("孔径等级不足，禁止消毒结批")


def assert_steam_closed(batch: dict[str, Any] | None) -> None:
    if not batch:
        raise RuleError("蒸煮消毒批次不存在")
    if not int(batch.get("closed") or 0):
        raise RuleError("蒸煮消毒未结批，禁止入垛")
    if batch.get("grade") == "不合格":
        raise RuleError("消毒批次不合格，禁止入垛")


def assert_stack_has_grains(stack: dict[str, Any] | None, need: int) -> None:
    if not stack:
        raise RuleError("成品垛位不存在")
    left = int(stack.get("grain_remain") or 0)
    if left < need:
        raise RuleError("垛位粒数不足，禁止出库扣减")


def density_band_ok(rd_kg_m3: float, target: float, tol: float = 18.0) -> bool:
    return abs(rd_kg_m3 - target) <= tol


def float_window_for_grade(grade: str) -> tuple[float, float]:
    """各密度档浮选窗（kg/m³）。"""
    table = {
        "轻档": (140.0, 210.0),
        "中档": (210.0, 280.0),
        "重档": (280.0, 360.0),
        "特重": (360.0, 440.0),
    }
    return table.get(grade, (200.0, 300.0))


DOMAIN_BLURB = """
软木塞浮选分选台覆盖冲坯登记、密度浮选封存、孔径外观检选、合格签印签、蒸煮消毒结批、成品垛位与出库扣粒。
未封存浮选密度不得升正式孔径检选；合格签未印前孔级正式栏禁手改，手改值只入草稿袋。
无合格正式检选不得印合格签；未印合格签不得消毒结批，亦不得出库扣垛粒数。
外置密度计与孔径光学仪为空桩，须先手动录入封存值与检选结论，不可用桩缓存顶替。
"""


PROCESS_STAGES = [
    {"order": 1, "code": "blank", "name": "冲坯登记", "gate": "登记粒数与来源林地"},
    {"order": 2, "code": "float", "name": "密度浮选", "gate": "封存实测密度后方可检选"},
    {"order": 3, "code": "aperture", "name": "孔径检选", "gate": "升正式前须浮选封存"},
    {"order": 4, "code": "sign", "name": "合格签印签", "gate": "印签前孔级栏禁手改，印签时原子灌入"},
    {"order": 5, "code": "steam", "name": "蒸煮消毒", "gate": "合格正式检选且已印合格签才可结批"},
    {"order": 6, "code": "stack", "name": "成品垛位", "gate": "消毒结批后方可入垛"},
    {"order": 7, "code": "ship", "name": "出库发运", "gate": "结批垛位方可扣粒"},
]