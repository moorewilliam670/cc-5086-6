"""赛道赛段脚本与“冷热交替测试圈”参考输入。

参考输入是纯数据（dict → reference/reference_input.json），
仿真引擎只解释这些数值，不内置任何场景特判。
"""

from __future__ import annotations

from . import params as P

REFERENCE_INPUT_VERSION = "ref-hot-cold-lap-v1"


def seg(sid: str, name: str, kind: str, duration_s: float, speed: float,
        slip: float = 0.0, lat_g: float = 0.0, direction: int = 0,
        accel_g: float = 0.0, note: str = "", corner_key: str = "") -> dict:
    return {
        "id": sid,
        "name": name,
        "kind": kind,
        "duration_s": float(duration_s),
        "speed": float(speed),
        "slip": float(slip),
        "lat_g": float(lat_g),
        "dir": int(direction),
        "accel_g": float(accel_g),
        "note": note,
        "corner_key": corner_key,
    }


def build_main_lap() -> dict:
    """冷热交替测试圈：冷胎双发夹 → 冷却区 → 同一连续弯冷热复核 → 停站 → 出站初弯。"""
    segments = [
        seg("S01_OUT", "出场直道（冷胎滚动升温）", "straight", 12, 18,
            slip=0.02, note="冷胎起步，胎面/胎芯同为 30°C"),
        seg("H1", "发夹弯 H1 · 冷胎第一弯", "hairpin", 6, 9,
            slip=0.20, lat_g=1.6, direction=1,
            note="高滑移，打滑热集中进入胎面"),
        seg("L12", "H1–H2 短连接", "link", 4, 12,
            slip=0.06, lat_g=0.5, direction=1,
            note="胎芯热量开始滞后积聚"),
        seg("H2", "发夹弯 H2 · 连续第二弯", "hairpin", 7, 8.5,
            slip=0.24, lat_g=1.8, direction=1,
            note="连续两弯，胎芯滞后使总储热上一个台阶"),
        seg("E2", "发夹后出弯加速", "straight", 10, 22,
            slip=0.03, accel_g=0.6),
        seg("COOL", "冷却区 · 高速通风直道", "cooling", 18, 34,
            slip=0.01, note="高车速对流为主，胎面快速回落，胎芯滞后"),
        seg("C1", "同一连续弯 C · 冷却后入弯", "continuous", 14, 26,
            slip=0.05, lat_g=1.25, direction=-1, corner_key="C",
            note="与胎芯对比场景使用同一连续弯参数（corner_key=C）"),
        seg("CL", "连续弯 C 弯中", "continuous", 8, 24,
            slip=0.055, lat_g=1.30, direction=-1, corner_key="C"),
        seg("HOT_S", "热态直道", "straight", 8, 30, slip=0.02, accel_g=0.4),
        seg("C2", "同一连续弯 C · 第二遍复核", "continuous", 14, 26,
            slip=0.05, lat_g=1.25, direction=-1, corner_key="C",
            note="真实历史不同（更热），用于抓地衰减对比"),
        seg("PIT_IN", "进站通道", "pit_lane", 10, 16, slip=0.02),
        seg("PIT", "两圈间短暂停站", "pit", 12, 0.0,
            note="静止 12 s；默认在停站结束时换上唯一一套冷胎"),
        seg("OUT_S", "出站直道", "straight", 10, 16, slip=0.02, accel_g=0.5),
        seg("OUT_H", "出站初弯 · 滑移判模", "hairpin", 6, 10,
            slip=0.18, lat_g=1.5, direction=1,
            note="用初弯滑移（而非表面温度单值）核验热模型"),
        seg("FIN", "收尾冷却直道", "cooling", 12, 28, slip=0.02),
    ]
    return {
        "input_version": REFERENCE_INPUT_VERSION,
        "title": "冷热交替测试圈（参考输入）",
        "description": (
            "冷胎起步连续两个发夹弯，随后进入高速冷却区，再以同一连续弯做冷热复核；"
            "两圈之间短暂停站并使用车队唯一一套冷胎，出站后以初弯滑移核验双节点热模型。"
        ),
        "model_version": P.MODEL_VERSION,
        "ambient_c": P.AMBIENT_TEMP_C,
        "initial": {"t_t": 30.0, "t_c": 30.0},
        "integrator_default": "fine",
        "fine_dt_s": P.FINE_DT_S,
        "measured_entries": ["H1", "H2", "C1", "C2", "OUT_H"],
        "pit_segment_id": "PIT",
        "default_pit_action": "swap_cold",
        "cold_sets_available": P.COLD_SETS_AVAILABLE,
        "controls_default": {"pace": 1.0, "cooling_extra_s": 0.0, "pit_action": "swap_cold"},
        "mission": {
            "id": "hot_cold_window_challenge",
            "title": "局内目标 · 冷热交替温窗收官",
            "target_window_c": [P.TREAD_WINDOW_LO, P.TREAD_WINDOW_HI],
            "rule": "完成测试圈，并让 5 个 Measured 入弯点的四轮胎面温度尽量落在 80–110°C 温窗内。",
        },
        "segments": segments,
    }


# 练习场景复用的标准赛段
def cold_double_hairpin_segments() -> list[dict]:
    return [
        seg("H1", "冷胎发夹 H1", "hairpin", 6, 9, slip=0.20, lat_g=1.6, direction=1),
        seg("L12", "两发夹短连接", "link", 4, 12, slip=0.06, lat_g=0.5, direction=1),
        seg("H2", "冷胎发夹 H2", "hairpin", 7, 8.5, slip=0.24, lat_g=1.8, direction=1),
        seg("POST", "弯后通风段（观察胎芯滞后）", "straight", 18, 24, slip=0.02),
    ]


def continuous_corner_segments(repeat: int = 2) -> list[dict]:
    """“同一连续弯 C”的固定脚本：长连续弯 + 弯中 + 短连接，可重复以比较衰减。"""
    base = [
        seg("CC_A", "同一连续弯 C · 入弯", "continuous", 14, 26,
            slip=0.05, lat_g=1.25, direction=-1, corner_key="C"),
        seg("CC_B", "同一连续弯 C · 弯中", "continuous", 8, 24,
            slip=0.055, lat_g=1.30, direction=-1, corner_key="C"),
        seg("CC_L", "弯间短连接", "link", 6, 22, slip=0.03, lat_g=0.4),
    ]
    if repeat <= 1:
        return base[:2]
    out = list(base)
    out.append(seg("CC_A2", "同一连续弯 C · 第二次进入", "continuous", 14, 26,
                    slip=0.05, lat_g=1.25, direction=-1, corner_key="C"))
    out.append(seg("CC_B2", "同一连续弯 C · 第二次弯中", "continuous", 8, 24,
                   slip=0.055, lat_g=1.30, direction=-1, corner_key="C"))
    return out


def heat_then_stop_segments(heat_duration_s: float = 20.0,
                            heat_speed: float = 10.0,
                            heat_slip: float = 0.22) -> list[dict]:
    """先以高滑移把胎面加热，再停车（速度/滑移归零）记录冷却轨迹。"""
    return [
        seg("HEAT", "胎面加热段（高滑移）", "hairpin", heat_duration_s, heat_speed,
            slip=heat_slip, lat_g=1.4, direction=1,
            note="热源主要进入胎面节点"),
        seg("STOP", "停车冷却段", "pit", P.COOL_CHECK_DURATION_S, 0.0,
            slip=0.0, note="整车静止，仅保留自然对流与节点间导热"),
    ]


def hot_lap_preamble_segments() -> list[dict]:
    """热历史前导：一整圈高强度交替弯（双发夹 + 两段同一连续弯），把胎芯养热。"""
    return [
        seg("OUT", "出场加速", "straight", 10, 18, slip=0.02, accel_g=0.5),
        seg("H1", "发夹 H1", "hairpin", 6, 9, slip=0.20, lat_g=1.6, direction=1),
        seg("L12", "两发夹短连接", "link", 4, 12, slip=0.06, lat_g=0.5, direction=1),
        seg("H2", "发夹 H2（连续）", "hairpin", 7, 8.5, slip=0.24, lat_g=1.8, direction=1),
        seg("E2", "发夹后加速", "straight", 8, 22, slip=0.03, accel_g=0.6),
        seg("C1A", "同一连续弯 C · 入弯", "continuous", 16, 26,
            slip=0.09, lat_g=1.25, direction=-1),
        seg("C1B", "同一连续弯 C · 弯中", "continuous", 8, 24,
            slip=0.10, lat_g=1.35, direction=-1),
        seg("HOT_S", "热态直道", "straight", 8, 30, slip=0.02, accel_g=0.4),
        seg("C2A", "同一连续弯 C · 第二次入弯", "continuous", 16, 26,
            slip=0.09, lat_g=1.25, direction=-1),
        seg("C2B", "同一连续弯 C · 第二次弯中", "continuous", 8, 24,
            slip=0.10, lat_g=1.35, direction=-1),
        seg("PIT_APPROACH", "接近 pit 通道", "straight", 10, 20, slip=0.02),
    ]


def cool_history_preamble_segments() -> list[dict]:
    """冷历史前导：低速出场 + 充分冷却直道，胎芯保持低温。"""
    return [
        seg("OUT_SLOW", "低速出场", "straight", 14, 14, slip=0.01),
        seg("COOL_LONG", "长冷却直道", "cooling", 30, 32, slip=0.0),
        seg("EASY", "平缓滚动", "straight", 10, 20, slip=0.01),
    ]


def pit_hot_history_segments() -> list[dict]:
    """停站场景的热圈历史：双发夹 + 一个连续弯，随后冷却回场，使表面回落而胎芯储热保留。"""
    return [
        seg("OUT", "出场加速", "straight", 10, 18, slip=0.02, accel_g=0.5),
        seg("H1", "发夹 H1", "hairpin", 6, 9, slip=0.20, lat_g=1.6, direction=1),
        seg("L12", "两发夹短连接", "link", 4, 12, slip=0.06, lat_g=0.5, direction=1),
        seg("H2", "发夹 H2（连续）", "hairpin", 7, 8.5, slip=0.24, lat_g=1.8, direction=1),
        seg("COOL_SHORT", "弯间短通风", "cooling", 8, 28, slip=0.01),
        seg("C1A", "同一连续弯 C · 第 1 轮入弯", "continuous", 14, 26,
            slip=0.05, lat_g=1.25, direction=-1, corner_key="C"),
        seg("C1B", "同一连续弯 C · 第 1 轮弯中", "continuous", 8, 24,
            slip=0.055, lat_g=1.30, direction=-1, corner_key="C"),
        seg("C2A", "同一连续弯 C · 第 2 轮入弯", "continuous", 14, 26,
            slip=0.05, lat_g=1.25, direction=-1, corner_key="C"),
        seg("C2B", "同一连续弯 C · 第 2 轮弯中", "continuous", 8, 24,
            slip=0.055, lat_g=1.30, direction=-1, corner_key="C"),
        seg("C3A", "同一连续弯 C · 第 3 轮入弯", "continuous", 14, 26,
            slip=0.05, lat_g=1.25, direction=-1, corner_key="C"),
        seg("C3B", "同一连续弯 C · 第 3 轮弯中", "continuous", 8, 24,
            slip=0.055, lat_g=1.30, direction=-1, corner_key="C"),
    ]


def long_hot_history_segments(cycles: int = 2) -> list[dict]:
    """车队建议回查用的“真实热历史”：每个循环=冷胎双发夹 + 同一连续弯。"""
    out: list[dict] = []
    for k in range(cycles):
        out.extend(cold_double_hairpin_segments())
        out.append(seg(f"HC{k}A", f"热历史连续弯 C#{k} 入弯", "continuous", 14, 26,
                       slip=0.05, lat_g=1.25, direction=-1, corner_key="C"))
        out.append(seg(f"HC{k}B", f"热历史连续弯 C#{k} 弯中", "continuous", 8, 24,
                       slip=0.055, lat_g=1.30, direction=-1, corner_key="C"))
    out.append(seg("HOT_FIN_COOL", "热历史收尾短通风", "cooling", 8, 28, slip=0.01))
    return out


def pit_two_lap_segments() -> list[dict]:
    """两圈间停站场景脚本：热圈历史 → 进站通道 → 短暂停站 → 出站初弯。"""
    return pit_hot_history_segments() + [
        seg("PIT_IN", "驶入停站通道", "pit_lane", 8, 16, slip=0.02),
        seg("PIT", "两圈间短暂停站（12 s）", "pit", 12, 0.0,
            note="静止；表面继续回落，胎芯储热滞后保留"),
        seg("OUT_S", "出站直道", "straight", 8, 16, slip=0.02, accel_g=0.5),
        seg("OUT_H", "出站初弯 · 滑移判模", "hairpin", 6, 10,
            slip=0.18, lat_g=1.5, direction=1,
            note="用初弯滑移判断热模型，而不是表面温度单值"),
        seg("FIN", "收尾冷却直道", "cooling", 10, 26, slip=0.02),
    ]


# --------------------------------------------- 后台车队分档热模型专用赛段
def background_pair_segments() -> list[dict]:
    """两辆背景车近似同温，只改前一弯受热时长的高滑移发夹（4 s vs 8 s）。

    两车段前胎面同为 110°C（温度近似相等）；长受热车在段内跨过 125°C 永久
    磨耗阈值，短受热车停留阈值下方。分档模型须对跨越车结算前强制精算。
    """
    return [
        seg("BP_A", "背景车 A · 前一弯短受热（4 s）", "hairpin", 4, 9,
            slip=0.22, lat_g=1.7, direction=1,
            note="同初温 110°C；4 s 受热后粗档峰值仍低于磨耗阈值，可继续粗算"),
        seg("BP_B", "背景车 B · 前一弯长受热（8 s）", "hairpin", 8, 9,
            slip=0.22, lat_g=1.7, direction=1,
            note="同初温 110°C；8 s 受热跨过 125°C 磨耗阈值，误差界跨越须精算"),
    ]


def background_pending_segments() -> list[dict]:
    """对称高滑移段：四轮受热接近，多个非锚点轮粗档区间跨越磨耗阈值。

    用于把细算预算压低到只够锚点时，演示未决磨耗的保留。
    """
    return [
        seg("BP_PEND", "对称高滑移段 · 多轮贴近磨耗阈值", "hairpin", 8, 10,
            slip=0.20, lat_g=0.3, direction=1,
            note="小侧向载荷使四轮受热接近；113.5°C 起步后次热轮区间跨越 125°C"),
    ]


def cold_window_cross_segments() -> list[dict]:
    """冷胎突然驶过高滑移段：胎面从温窗下界下方跨入 80°C 温窗。"""
    return [
        seg("CW_PREP", "冷胎滚动预备段", "straight", 8, 16, slip=0.03),
        seg("CW_HIGHSLIP", "冷胎高滑移发夹 · 温窗跨越强制精算", "hairpin", 6, 10,
            slip=0.18, lat_g=1.5, direction=1,
            note="滑移率≥0.12 且粗档区间跨越 80°C 温窗下界，按首次超限轮强制精算"),
    ]


def fleet_load_lap_segments(cycles: int) -> list[dict]:
    """放大负载用的重复测试圈：每循环为一个冷热交替发夹+冷却组合。"""
    out: list[dict] = []
    for k in range(cycles):
        out.append(seg(f"FL_H{k}", f"负载圈{k} · 高滑移发夹", "hairpin", 6, 9,
                       slip=0.20, lat_g=1.6, direction=1))
        out.append(seg(f"FL_C{k}", f"负载圈{k} · 高速冷却直道", "cooling", 12, 32,
                       slip=0.01))
    return out
