"""局内目标：冷热交替测试圈的温窗挑战计分与局面解释。

得分完全由“各 Measured 入弯点的四轮入弯温度/摩擦”解释，
玩家操作（节奏、冷却延长、停站换胎）改变温度历史，从而改变进度与得分。
"""

from __future__ import annotations

from . import params as P
from .tires import WHEEL_ORDER, grip_mu, window_status


def wheel_window_score(t_t: float) -> float:
    """单轮胎面温窗符合度 0–1：80–110°C 内满分；出窗后按 ``TREAD_WINDOW_HALF`` 衰减带线性归零。"""
    lo, hi = P.TREAD_WINDOW_LO, P.TREAD_WINDOW_HI
    if lo <= t_t <= hi:
        return 1.0
    outside = lo - t_t if t_t < lo else t_t - hi
    return max(0.0, 1.0 - outside / P.TREAD_WINDOW_HALF)


def reading_explanation(reading: dict) -> dict:
    rows = {}
    corner_scores = []
    for w in WHEEL_ORDER:
        v = reading["wheels"][w]
        ww = wheel_window_score(v["t_t"])
        grip_score = max(0.0, min(1.0, (v["mu"] - 0.70) / (P.MU_REF - 0.70)))
        score = 0.7 * ww + 0.3 * grip_score
        rows[w] = {
            "t_t": v["t_t"], "t_c": v["t_c"], "mu": v["mu"],
            "status": v["status"], "window_score": round(ww, 3),
            "grip_score": round(grip_score, 3), "score": round(score, 3),
        }
        corner_scores.append(score)
    return {
        "corner": reading["corner"],
        "time_s": reading.get("time_s"),
        "corner_score": round(sum(corner_scores) / 4, 3),
        "all_in_window": all(P.TREAD_WINDOW_LO <= reading["wheels"][w]["t_t"] <= P.TREAD_WINDOW_HI
                             for w in WHEEL_ORDER),
        "wheels": rows,
    }


def evaluate_mission(readings: list[dict], completion: float, status: str = "running") -> dict:
    """返回进度、得分、分级、逐弯解释表与里程碑。

    completion: 0–1 赛段时间完成度。
    """
    explanations = [reading_explanation(r) for r in readings]
    if explanations:
        compliance = sum(e["corner_score"] for e in explanations) / len(explanations)
        all_window_hits = sum(1 for e in explanations if e["all_in_window"])
    else:
        compliance = 0.0
        all_window_hits = 0

    completion = max(0.0, min(1.0, completion))
    score = 100.0 * (
        P.MISSION_SCORE_WINDOW_WEIGHT * compliance
        + P.MISSION_SCORE_PROGRESS_WEIGHT * completion
    )
    progress = 100.0 * (0.5 * completion + 0.5 * compliance)

    if score >= 90:
        grade = "S · 温窗大师"
    elif score >= 80:
        grade = "A · 温窗稳定"
    elif score >= 70:
        grade = "B · 基本可控"
    elif score >= 60:
        grade = "C · 温窗偏移"
    else:
        grade = "D · 温窗失控"

    corner_ids = {r["corner"] for r in readings}
    c1 = next((e for e in explanations if e["corner"] == "C1"), None)
    milestones = [
        {"id": "M1", "name": "完成冷胎连续双发夹（H1+H2）",
         "done": {"H1", "H2"}.issubset(corner_ids),
         "detail": "两个发夹入弯测温均已记录，热源积分可核对"},
        {"id": "M2", "name": "冷却区后 C1 四轮不极端",
         "done": c1 is not None and all(68.0 <= c1["wheels"][w]["t_t"] <= 118.0
                                        for w in WHEEL_ORDER),
         "detail": "冷却区操作让胎面回落到可用区间，胎芯滞后另行观察"},
        {"id": "M3", "name": "至少 3 个入弯点四轮全在 80–110°C",
         "done": all_window_hits >= 3,
         "detail": f"当前 {all_window_hits}/5 个入弯点全温窗"},
        {"id": "M4", "name": "跑完全部测试圈（含停站与出站初弯）",
         "done": status == "done",
         "detail": "脚本结束并产出全部入弯测温"},
    ]

    situation = _situation_text(explanations)
    return {
        "title": "冷热交替温窗收官",
        "target_window_c": [P.TREAD_WINDOW_LO, P.TREAD_WINDOW_HI],
        "progress": round(progress, 1),
        "score": round(score, 1),
        "grade": grade,
        "completion": round(completion, 3),
        "compliance": round(compliance, 3),
        "all_window_corners": all_window_hits,
        "explanations": explanations,
        "milestones": milestones,
        "situation": situation,
    }


def _situation_text(explanations: list[dict]) -> str:
    if not explanations:
        return "尚未记录入弯测温：让车辆进入第一个发夹弯即可看到四轮温度与得分变化。"
    last = explanations[-1]
    parts = [f"最近入弯 {last['corner']}："]
    for w in WHEEL_ORDER:
        row = last["wheels"][w]
        parts.append(f"{w}{row['status']}({row['t_t']:.0f}/{row['t_c']:.0f}°C,μ{row['mu']:.2f})")
    cold = [w for w in WHEEL_ORDER if last["wheels"][w]["t_t"] < P.TREAD_WINDOW_LO]
    hot = [w for w in WHEEL_ORDER if last["wheels"][w]["t_t"] > P.TREAD_WINDOW_HI]
    if cold:
        parts.append(f"{'、'.join(cold)} 胎面偏冷，滑移会偏大，可缩短冷却或提高节奏升温。")
    if hot:
        parts.append(f"{'、'.join(hot)} 胎面过热，抓地衰减，应进入冷却区或考虑使用唯一冷胎。")
    if not cold and not hot:
        parts.append("四轮胎面均在温窗内，保持当前节奏与冷却策略。")
    return " ".join(parts)
