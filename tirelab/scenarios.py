"""练习场景目录：图形入口与断言套件共用的场景定义。

每个场景是一份（或一组）参考输入文档，界面选择后由 session.Runner 驱动；
断言套件直接调用同一批构建函数核验任务中的每项规定动作。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import params as P
from .track import (build_main_lap, cold_double_hairpin_segments,
                    continuous_corner_segments, heat_then_stop_segments,
                    cool_history_preamble_segments,
                    pit_two_lap_segments, long_hot_history_segments, seg)

# 两圈间停站场景：出站初弯“实测滑移”基准（由双节点真值模型标定冻结）。
# 断言会比较双节点预测与单表面预测对该遥测的解释力。
PIT_OUT_CORNER_ID = "OUT_H"
PIT_OUT_SLIP_OBSERVED = 0.178
PIT_OUT_SLIP_SOURCE = "双节点热模型生成的初弯滑移遥测基准（见 checks C10）"


@dataclass
class Scenario:
    id: str
    title: str
    tagline: str
    doc: dict
    mode: str = "single"          # single | compare
    runs: list[dict] = field(default_factory=list)  # compare 模式的多套胎组
    features: list[str] = field(default_factory=list)
    mission: bool = False


def _doc(title: str, segments: list[dict], initial: dict | None = None,
         measured: list[str] | None = None, **extra) -> dict:
    doc = {
        "title": title,
        "input_version": "scenario-v1",
        "ambient_c": P.AMBIENT_TEMP_C,
        "initial": initial or {"t_t": 28.0, "t_c": 28.0},
        "integrator_default": "fine",
        "fine_dt_s": P.FINE_DT_S,
        "measured_entries": measured or [],
        "controls_default": {"pace": 1.0, "cooling_extra_s": 0.0, "pit_action": "stay"},
        "cold_sets_available": P.COLD_SETS_AVAILABLE,
        "segments": segments,
    }
    doc.update(extra)
    return doc


def build_main_scenario() -> Scenario:
    doc = build_main_lap()
    return Scenario(
        id="main_lap",
        title="冷热交替测试圈（主入口）",
        tagline="打开即开始：冷胎双发夹 → 冷却区 → 同一连续弯 → 两圈间停站 → 出站初弯",
        doc=doc,
        mission=True,
        features=["局内目标计分", "四轮入弯温度同步显示", "唯一冷胎进站决策",
                  "冷却区操作", "断言与实际输出"],
    )


def build_cold_hairpins_scenario() -> Scenario:
    doc = _doc(
        "冷胎连续两个发夹弯",
        cold_double_hairpin_segments(),
        initial={"t_t": 28.0, "t_c": 28.0},
        measured=["H1", "H2"],
        check_focus="温度曲线与热源积分一致；连续两弯胎芯热量滞后",
    )
    return Scenario(
        id="cold_hairpins",
        title="冷胎 · 连续两个发夹弯",
        tagline="核实温度曲线与热源积分一致，并观察胎芯滞后",
        doc=doc,
        features=["热源积分能量守恒", "胎芯滞后", "细分热步/合并段交叉验证"],
    )


def build_core_compare_scenario() -> Scenario:
    segments = continuous_corner_segments(repeat=1)
    shared_doc = _doc(
        "同一连续弯 · 两套同表面温度/不同胎芯储热轮胎",
        segments,
        initial={"t_t": 82.0, "t_c": 82.0},
        measured=["CC_A", "CC_B"],
        check_focus="同表面 82°C；A 胎芯 55°C（低储热），B 胎芯 108°C（高储热）",
    )
    runs = [
        {
            "pack_id": "core_low",
            "pack_title": "A 组 · 胎芯低储热（Tc=55°C）",
            "initial": {"t_t": 82.0, "t_c": 55.0},
            "note": "相同胎面温度 82°C；胎芯储热 Uc=Cc(Tc-Tamb)≈78 kJ，充作热汇",
        },
        {
            "pack_id": "core_high",
            "pack_title": "B 组 · 胎芯高储热（Tc=108°C）",
            "initial": {"t_t": 82.0, "t_c": 108.0},
            "note": "相同胎面温度 82°C；胎芯储热≈216 kJ，持续向胎面反灌热量",
        },
    ]
    return Scenario(
        id="core_compare",
        title="同表面温度 · 异胎芯储热 · 同一连续弯",
        tagline="比较抓地衰减，决定要不要推迟换胎；给出排序与入弯温窗上界",
        doc=shared_doc,
        mode="compare",
        runs=runs,
        features=["双胎芯对照", "抓地衰减比较", "进站建议翻转", "能量上界与排序稳定性"],
    )


def build_heat_stop_scenario() -> Scenario:
    doc = _doc(
        "先加热胎面再停车 · 表面/胎芯冷却轨迹",
        heat_then_stop_segments(),
        initial={"t_t": P.AMBIENT_TEMP_C, "t_c": P.AMBIENT_TEMP_C},
        measured=[],
        check_focus="表面与胎芯冷却轨迹不会同步归零",
    )
    return Scenario(
        id="heat_stop",
        title="加热后停车 · 双节点冷却轨迹",
        tagline="胎面先热、停车后分别记录表面与胎芯冷却，确认不同步归零",
        doc=doc,
        features=["600 s 冷却轨迹", "胎面快冷/胎芯慢冷", "不同步归零断言"],
    )


def build_pit_laps_scenario() -> Scenario:
    segments = pit_two_lap_segments()
    doc = _doc(
        "两圈间停站 · 出站初弯滑移判模",
        segments,
        initial={"t_t": 30.0, "t_c": 30.0},
        measured=[PIT_OUT_CORNER_ID],
        pit_segment_id="PIT",
        default_pit_action="stay",
        out_corner_telemetry={
            "corner": PIT_OUT_CORNER_ID,
            "slip_observed": PIT_OUT_SLIP_OBSERVED,
            "source": PIT_OUT_SLIP_SOURCE,
        },
        check_focus="停站热重分布后，双节点滑移预测命中遥测，表面单值模型被证伪",
    )
    return Scenario(
        id="pit_laps",
        title="两圈间停站 · 初弯滑移判模",
        tagline="完整热圈后短暂停站，用出站初弯滑移核验热模型，胎芯滞后无法被表面温度替代",
        doc=doc,
        features=["停站热重分布", "滑移 vs 表面单值", "唯一冷胎可选"],
    )


def build_history_advisor_docs() -> dict:
    """供断言/试车台使用的两种真实历史前导。"""
    return {
        "cool_history": _doc(
            "冷芯历史前导（长冷却）",
            cool_history_preamble_segments(),
            initial={"t_t": 28.0, "t_c": 28.0},
            measured=[],
        ),
        "hot_history": _doc(
            "热芯历史前导（双循环双发夹+同一连续弯）",
            long_hot_history_segments(cycles=2),
            initial={"t_t": 30.0, "t_c": 30.0},
            measured=["H1", "H2"],
        ),
        "upcoming_continuous": continuous_corner_segments(repeat=1),
    }


SCENARIO_BUILDERS = {
    "main_lap": build_main_scenario,
    "cold_hairpins": build_cold_hairpins_scenario,
    "core_compare": build_core_compare_scenario,
    "heat_stop": build_heat_stop_scenario,
    "pit_laps": build_pit_laps_scenario,
}


def get_scenario(scenario_id: str) -> Scenario:
    if scenario_id not in SCENARIO_BUILDERS:
        raise KeyError(f"未知场景: {scenario_id}；可选 {list(SCENARIO_BUILDERS)}")
    return SCENARIO_BUILDERS[scenario_id]()


def list_scenarios() -> list[dict]:
    out = []
    for sid, builder in SCENARIO_BUILDERS.items():
        s = builder()
        out.append({
            "id": s.id, "title": s.title, "tagline": s.tagline,
            "mode": s.mode, "mission": s.mission, "features": s.features,
            "segment_count": len(s.doc["segments"]),
            "duration_s": sum(float(x["duration_s"]) for x in s.doc["segments"]),
        })
    return out
