"""车队进站建议：热状态实际接入抓地预测，并受“唯一一套冷胎”库存约束。

建议不是查表面温度单值，而是：
1. 用当前四轮的胎面/胎芯状态沿剩余赛段做双节点前向预测；
2. 统计预测入弯 μ、温窗越界与同弯衰减；
3. 对比“保留当前胎”与“换上唯一冷胎”两条分支的收益；
4. 随真实轮胎历史（冷芯历史 / 热芯历史 / 同表面异胎芯）给出不同决策。
"""

from __future__ import annotations

import copy

from . import params as P
from .tires import WHEEL_ORDER, Pack, grip_mu
from .runner import Runner


def _pack_from_states(pack_id: str, title: str, states: dict[str, tuple[float, float]]) -> Pack:
    """从四轮 ``(t_t, t_c)`` 状态构造预测用 Pack。"""
    tt0 = sum(v[0] for v in states.values()) / 4
    tc0 = sum(v[1] for v in states.values()) / 4
    pack = Pack.create(pack_id, title, tt0, tc0)
    for w in WHEEL_ORDER:
        pack.wheels[w].t_t, pack.wheels[w].t_c = states[w]
        pack.wheels[w].reset_energy_baseline()
    return pack


def _forecast(states: dict[str, tuple[float, float]], segments: list[dict],
              controls: dict | None = None, measured: list[str] | None = None) -> dict:
    doc = {
        "title": "advisor-forecast",
        "segments": copy.deepcopy(segments),
        "measured_entries": measured or [s["id"] for s in segments if s.get("kind") in
                                          ("hairpin", "continuous")],
        "controls_default": {"pace": 1.0, "cooling_extra_s": 0.0, "pit_action": "stay"},
    }
    pack = _pack_from_states("forecast", "预测轮胎", states)
    runner = Runner(doc, controls=controls or {}, pack=pack)
    runner.run_to_end()
    readings = runner.readings
    mu_entries = [r["mu_min"] for r in readings]
    tt_max = max((v["t_t"] for r in readings for v in r["wheels"].values()), default=0.0)
    tc_max = max((v["t_c"] for r in readings for v in r["wheels"].values()), default=0.0)
    mu_first = mu_entries[0] if mu_entries else pack.snapshot()["mu_min"]
    mu_last = mu_entries[-1] if mu_entries else mu_first
    return {
        "readings": readings,
        "mu_entry_min": round(min(mu_entries), 4) if mu_entries else round(pack.snapshot()["mu_min"], 4),
        "mu_first": round(mu_first, 4),
        "mu_last": round(mu_last, 4),
        "mu_decay": round(mu_first - mu_last, 4),
        "t_t_entry_max": round(tt_max, 1),
        "t_c_entry_max": round(tc_max, 1),
        "out_of_window_corners": sum(
            1 for r in readings
            if any(v["t_t"] < P.TREAD_WINDOW_LO or v["t_t"] > P.TREAD_WINDOW_HI
                   for v in r["wheels"].values())
        ),
    }


def advise(current_pack_snapshot: dict, upcoming_segments: list[dict],
           cold_sets_left: int = P.COLD_SETS_AVAILABLE,
           controls: dict | None = None, history_label: str = "") -> dict:
    """生成进站建议。

    ``current_pack_snapshot`` 为 ``Pack.snapshot()`` 结构（含 wheels[w].t_t/t_c）。
    """
    states = {
        w: (current_pack_snapshot["wheels"][w]["t_t"],
            current_pack_snapshot["wheels"][w]["t_c"])
        for w in WHEEL_ORDER
    }
    cur_tc_mean = current_pack_snapshot.get("t_c_mean",
                                            sum(states[w][1] for w in WHEEL_ORDER) / 4)
    cur_tt_mean = current_pack_snapshot.get("t_t_mean",
                                            sum(states[w][0] for w in WHEEL_ORDER) / 4)

    # 两条分支都是“从当前状态出发沿剩余赛段”的预测：保留分支不得在脚本内执行换胎，
    # 换胎分支直接从冷胎状态起步（等价于此刻就把唯一冷胎换上）。
    fc_controls = {**(controls or {}), "pit_action": "stay"}
    keep = _forecast(states, upcoming_segments, fc_controls)

    swap = None
    if cold_sets_left > 0:
        cold_states = {w: (P.COLD_SET_TREAD_C, P.COLD_SET_CORE_C) for w in WHEEL_ORDER}
        swap = _forecast(cold_states, upcoming_segments, fc_controls)

    reasons: list[str] = []
    hot_core = cur_tc_mean >= P.CORE_HOT_ADVISE_C
    decay_alert = keep["mu_decay"] is not None and keep["mu_decay"] >= P.MU_DECAY_ALERT
    grip_warn = keep["mu_entry_min"] is not None and keep["mu_entry_min"] < P.GRIP_WARN_MU
    window_risk = keep["out_of_window_corners"] >= 2 or keep["t_t_entry_max"] > P.TREAD_WINDOW_HI + 12
    # 胎面已在温窗内、且预测同弯衰减伴随抓地跌破告警线：即使胎芯均值未到硬阈值也应换。
    warm_decay_pattern = (
        cur_tt_mean >= P.TREAD_WINDOW_LO
        and decay_alert and grip_warn
    )

    if cold_sets_left <= 0:
        action = "no_cold_set"
        action_cn = "冷胎已用完 · 只能管理当前轮胎"
        reasons.append("车队唯一一套冷胎已经换上，库存为 0，不能再次换胎。")
        if hot_core or grip_warn:
            reasons.append(f"当前胎芯均值 {cur_tc_mean:.0f}°C 仍偏高、预测 μ 最低 {keep['mu_entry_min']}，"
                           "应降低节奏并利用冷却区。")
        else:
            reasons.append(f"当前预测 μ 最低 {keep['mu_entry_min']} 尚可用，保持节奏与冷却。")
        confidence = 0.8
    elif (hot_core and (decay_alert or grip_warn or window_risk)) or warm_decay_pattern:
        action = "pit_now_swap_cold"
        action_cn = "立即进站 · 换上唯一一套冷胎"
        reasons.append(
            f"真实历史已使胎芯均值达 {cur_tc_mean:.0f}°C（阈值 {P.CORE_HOT_ADVISE_C:g}°C），"
            f"胎面均值 {cur_tt_mean:.0f}°C。"
        )
        reasons.append(
            f"沿剩余 {len(upcoming_segments)} 个赛段预测：入弯 μ 最低 {keep['mu_entry_min']}，"
            f"首末入弯衰减 {keep['mu_decay']:+.3f}，"
            f"{keep['out_of_window_corners']} 个入弯点四轮温窗越界。"
        )
        if swap is not None:
            gain = (keep["mu_entry_min"] or 0) - (swap["mu_entry_min"] or 0)
            reasons.append(
                f"换冷胎分支预测 μ 最低 {swap['mu_entry_min']}（冷胎需 1–2 弯暖机），"
                f"相对当前胎改善 {gain:+.3f}；冷胎只有一套，此为最佳使用窗口。"
            )
        confidence = 0.9
    else:
        action = "stay_delay"
        action_cn = "推迟换胎 · 保留唯一冷胎"
        reasons.append(
            f"当前胎芯均值 {cur_tc_mean:.0f}°C 未越过高温阈值 {P.CORE_HOT_ADVISE_C:g}°C，"
            f"胎面均值 {cur_tt_mean:.0f}°C。"
        )
        reasons.append(
            f"剩余赛段预测入弯 μ 最低 {keep['mu_entry_min']}，衰减 {keep['mu_decay']:+.3f}，"
            f"温窗越界入弯点 {keep['out_of_window_corners']} 个，当前胎仍可支撑。"
        )
        if swap is not None:
            reasons.append(
                f"此刻动用唯一冷胎的收益有限（冷胎预测 μ 最低 {swap['mu_entry_min']}，"
                "且冷胎起步偏冷）；应把冷胎留给更热的后续赛段。"
            )
        confidence = 0.78

    return {
        "action": action,
        "action_cn": action_cn,
        "confidence": confidence,
        "history_label": history_label,
        "cold_sets_left": cold_sets_left,
        "current": {"t_t_mean": round(cur_tt_mean, 2), "t_c_mean": round(cur_tc_mean, 2)},
        "forecast_keep": keep,
        "forecast_swap": swap,
        "reasons": reasons,
        "rules": {
            "core_hot_threshold_c": P.CORE_HOT_ADVISE_C,
            "grip_warn_mu": P.GRIP_WARN_MU,
            "decay_alert_mu": P.MU_DECAY_ALERT,
            "cold_sets_total": P.COLD_SETS_AVAILABLE,
        },
    }
