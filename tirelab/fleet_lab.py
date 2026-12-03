"""后台车队分档热模型的实验编排：把任务中的每条规定动作落成可复现实验。

与 :mod:`tirelab.checks` 的断言分离：本模块只产出结构化实验结果，
断言阈值在 checks 中声明，``main.py fleet`` 子命令消费同一份结果做无头演示。
"""

from __future__ import annotations

import copy
import time

from . import params as P
from .fleet import BackgroundFleet
from .runner import Runner, execute_doc
from .thermal import ThermalConfig, WheelThermal
from .tires import WHEEL_ORDER, Pack, grip_mu, segment_heat_w
from .track import (background_pair_segments, background_pending_segments,
                    cold_window_cross_segments, fleet_load_lap_segments,
                    build_main_lap)

# 背景两车“温度近似相等”的段前初温（只改前一弯受热时长）
PAIR_INIT_TT = 110.0
PAIR_INIT_TC = 92.0
# 未决磨耗演示的对称段初温
PENDING_INIT_TT = 113.5
PENDING_INIT_TC = 92.0
# 冷胎温窗跨越演示的段前初温（经预备段后最冷轮粗档峰值区间刚好跨越 80°C）
COLD_CROSS_INIT_TT = 74.0
COLD_CROSS_INIT_TC = 62.0


def uniform_states(tt: float, tc: float) -> dict[str, tuple[float, float]]:
    return {w: (tt, tc) for w in WHEEL_ORDER}


def build_background_pair(budget: int = P.FLEET_FINE_BUDGET_STEPS) -> BackgroundFleet:
    """两辆背景车同初温，分别跑 4 s / 8 s 的前一弯高滑移段。

    两车温度近似相等（段前同为 110°C），唯一差异是前一弯受热时长；各自在独立
    车队中只跑属于自己的赛段，锚点在各自四轮内选取。返回一个把两车结果合并的
    车队对象（A 车附 4 s 段、B 车附 8 s 段，互不串段）。
    """
    seg_a, seg_b = background_pair_segments()
    fleet_a = BackgroundFleet.from_uniform_states([
        ("BG_A", "背景车 A · 前一弯短受热",
         uniform_states(PAIR_INIT_TT, PAIR_INIT_TC)),
    ], fine_budget_steps=budget)
    fleet_a.run([seg_a])
    fleet_b = BackgroundFleet.from_uniform_states([
        ("BG_B", "背景车 B · 前一弯长受热",
         uniform_states(PAIR_INIT_TT, PAIR_INIT_TC)),
    ], fine_budget_steps=budget)
    fleet_b.run([seg_b])
    return BackgroundFleet.merge([fleet_a, fleet_b], [seg_a, seg_b])


def build_pending_fleet(budget: int = P.FLEET_TIGHT_BUDGET_STEPS) -> BackgroundFleet:
    """对称高滑移段 + 压低预算：非锚点轮阈值跨越无法确认，保留未决磨耗。"""
    fleet = BackgroundFleet.from_uniform_states([
        ("BG_P", "背景车 · 低预算未决磨耗",
         uniform_states(PENDING_INIT_TT, PENDING_INIT_TC)),
    ], fine_budget_steps=budget)
    fleet.run(background_pending_segments())
    return fleet


def build_cold_window_fleet(budget: int = P.FLEET_FINE_BUDGET_STEPS) -> BackgroundFleet:
    """冷胎（74°C）经预备段后突然驶过高滑移发夹，触发温窗跨越强制精算。"""
    fleet = BackgroundFleet.from_uniform_states([
        ("BG_C", "背景车 · 冷胎高滑移温窗跨越",
         uniform_states(COLD_CROSS_INIT_TT, COLD_CROSS_INIT_TC)),
    ], fine_budget_steps=budget, measured_entries=["CW_HIGHSLIP"])
    fleet.run(cold_window_cross_segments())
    return fleet


# ------------------------------------------------------------ 全细算基准与等价性

def run_all_fine(car_states: dict[str, tuple[float, float]],
                 segments: list[dict]) -> dict[str, WheelThermal]:
    """同一初态/赛段的全程细算基准（FINE_DT_S），供分档结果核对。"""
    cfg = ThermalConfig()
    wheels = {w: WheelThermal(w, car_states[w][0], car_states[w][1], cfg)
              for w in WHEEL_ORDER}
    for seg in segments:
        h_t = cfg.h_tread(float(seg.get("speed", 0.0)))
        duration = float(seg["duration_s"])
        for w in WHEEL_ORDER:
            q_t, q_c = segment_heat_w(w, seg)
            wheels[w].advance_fine_until(duration, q_t, q_c, h_t)
    return wheels


def run_all_coarse(car_states: dict[str, tuple[float, float]],
                   segments: list[dict]) -> dict[str, WheelThermal]:
    """全程粗算基准（FLEET_COARSE_DT_S），用于量化分档相对纯粗档的精度收益。"""
    cfg = ThermalConfig()
    wheels = {w: WheelThermal(w, car_states[w][0], car_states[w][1], cfg)
              for w in WHEEL_ORDER}
    for seg in segments:
        h_t = cfg.h_tread(float(seg.get("speed", 0.0)))
        duration = float(seg["duration_s"])
        for w in WHEEL_ORDER:
            q_t, q_c = segment_heat_w(w, seg)
            wheels[w].advance_fine_until(duration, q_t, q_c, h_t,
                                         dt=P.FLEET_COARSE_DT_S)
    return wheels


def equivalence_experiment(segments: list[dict],
                           init: tuple[float, float] = (30.0, 30.0)
                           ) -> dict:
    """小规模冷热交替圈：分档 vs 全程细算 vs 全程粗算的末端温度/磨耗等价性。"""
    states = uniform_states(*init)
    fine_wheels = run_all_fine(states, segments)
    coarse_wheels = run_all_coarse(states, segments)

    fleet = BackgroundFleet.from_uniform_states(
        [("EQ", "等价性核对车", states)],
        fine_budget_steps=P.FLEET_FINE_BUDGET_STEPS)
    fleet.run(copy.deepcopy(segments))

    rows = {}
    max_vs_fine = 0.0
    max_coarse_vs_fine = 0.0
    for w in WHEEL_ORDER:
        fw = fleet.cars[0].wheel(w)
        d_fine = abs(fw.t_t() - fine_wheels[w].t_t)
        d_coarse = abs(coarse_wheels[w].t_t - fine_wheels[w].t_t)
        max_vs_fine = max(max_vs_fine, d_fine)
        max_coarse_vs_fine = max(max_coarse_vs_fine, d_coarse)
        rows[w] = {
            "tiered_tt": round(fw.t_t(), 3),
            "all_fine_tt": round(fine_wheels[w].t_t, 3),
            "all_coarse_tt": round(coarse_wheels[w].t_t, 3),
            "tiered_vs_fine_c": round(d_fine, 4),
            "coarse_vs_fine_c": round(d_coarse, 4),
            "envelope_c": round(fw.envelope_c, 3),
            "wear": round(fw.wear, 6),
        }
    # 全程细算基准下的磨耗（细档逐步积分）
    fine_wear = _all_fine_wear(states, segments)
    return {
        "segments": len(segments),
        "max_tiered_vs_fine_c": round(max_vs_fine, 4),
        "max_coarse_vs_fine_c": round(max_coarse_vs_fine, 4),
        "tiered_improves_on_coarse": max_vs_fine <= max_coarse_vs_fine + 1e-9,
        "all_fine_wear": {w: round(fine_wear[w], 6) for w in WHEEL_ORDER},
        "cost": fleet.cost_report(),
        "wheels": rows,
    }


def _all_fine_wear(states: dict[str, tuple[float, float]],
                   segments: list[dict]) -> dict[str, float]:
    cfg = ThermalConfig()
    out = {}
    for w in WHEEL_ORDER:
        wh = WheelThermal(w, states[w][0], states[w][1], cfg)
        wear = 0.0
        for seg in segments:
            h_t = cfg.h_tread(float(seg.get("speed", 0.0)))
            q_t, q_c = segment_heat_w(w, seg)
            duration = float(seg["duration_s"])
            remaining = duration
            while remaining > 1e-12:
                step = min(P.FINE_DT_S, remaining)
                t_before = wh.t_t
                wh.advance_fine(step, q_t, q_c, h_t)
                excess = t_before - P.WEAR_TREAD_THRESHOLD_C
                if excess > 0.0:
                    wear += P.WEAR_RATE_PER_K_S * excess * step
                remaining -= step
        out[w] = wear
    return out


# ------------------------------------------------------------ 放大负载与成本

def scaled_load_experiment(n_cars: int, cycles: int) -> dict:
    """放大车队规模与圈数，测分档工作量，并列出仍须回到完整计算的数据类别。"""
    segments = fleet_load_lap_segments(cycles)
    car_states = [
        (f"BG_{i:03d}", f"背景车 {i}", uniform_states(30.0, 30.0))
        for i in range(n_cars)
    ]
    fleet = BackgroundFleet.from_uniform_states(
        car_states, fine_budget_steps=P.FLEET_FINE_BUDGET_STEPS * max(1, n_cars // 4))
    t0 = time.perf_counter()
    fleet.run(segments)
    elapsed = time.perf_counter() - t0
    report = fleet.cost_report()
    report["wallclock_s"] = round(elapsed, 4)
    report["load_cycles"] = cycles
    report["still_require_full_fine"] = [
        "每段最热轮/最冷轮锚点（界定粗档误差与节省的基准）",
        "粗档误差包络跨越永久磨耗阈值（125°C）的车轮与赛段",
        "冷胎驶过高滑移段（滑移≥0.12）时温窗下界（80°C）的首次超限轮",
        "细算预算不足时只能记未决磨耗，补预算后须回到完整细算结算",
        "玩家本车与进站决策相关的预测（advisor 始终走完整双节点积分）",
    ]
    return report


# ------------------------------------------------------------ 玩家视角：磨耗不可逆

def player_view_wear_monotonicity() -> dict:
    """切回玩家视角：同一轮胎的确认磨耗只增不减，胎面温度回落不得恢复磨耗。

    用分档背景车先在高滑移段累计磨耗，再给一段长冷却让胎面显著回落，
    核对冷却后磨耗不减少、μ 惩罚不凭空消失。
    """
    init = uniform_states(PENDING_INIT_TT, PENDING_INIT_TC)
    fleet = BackgroundFleet.from_uniform_states(
        [("PV", "玩家视角核对车", init)], fine_budget_steps=P.FLEET_FINE_BUDGET_STEPS)
    heat_seg = background_pending_segments()[0]
    cool_seg = {"id": "PV_COOL", "name": "长冷却通风段", "kind": "cooling",
                "duration_s": 30.0, "speed": 34.0, "slip": 0.0, "lat_g": 0.0,
                "dir": 0, "accel_g": 0.0}
    fleet.run([heat_seg])
    wear_after_heat = {w: fleet.cars[0].wheel(w).wear for w in WHEEL_ORDER}
    tt_after_heat = {w: fleet.cars[0].wheel(w).t_t() for w in WHEEL_ORDER}
    mu_after_heat = {w: fleet.cars[0].wheel(w).grip_mu()[0] for w in WHEEL_ORDER}
    fleet.run([cool_seg])
    wear_after_cool = {w: fleet.cars[0].wheel(w).wear for w in WHEEL_ORDER}
    tt_after_cool = {w: fleet.cars[0].wheel(w).t_t() for w in WHEEL_ORDER}
    mu_after_cool = {w: fleet.cars[0].wheel(w).grip_mu()[0] for w in WHEEL_ORDER}

    monotonic = all(wear_after_cool[w] + 1e-12 >= wear_after_heat[w]
                    for w in WHEEL_ORDER)
    cooled = all(tt_after_cool[w] < tt_after_heat[w] for w in WHEEL_ORDER)
    # 有磨耗的轮：即使胎面回落，μ 仍保留磨耗惩罚（不允许凭空恢复）
    worn = [w for w in WHEEL_ORDER if wear_after_heat[w] > 0.0]
    no_recovery = all(
        mu_after_cool[w] <= grip_mu(tt_after_cool[w],
                                    fleet.cars[0].wheel(w).t_c())[0] + 1e-12
        for w in worn
    )
    return {
        "wear_after_heat": {w: round(wear_after_heat[w], 6) for w in WHEEL_ORDER},
        "wear_after_cool": {w: round(wear_after_cool[w], 6) for w in WHEEL_ORDER},
        "tt_after_heat": {w: round(tt_after_heat[w], 2) for w in WHEEL_ORDER},
        "tt_after_cool": {w: round(tt_after_cool[w], 2) for w in WHEEL_ORDER},
        "mu_after_heat": {w: round(mu_after_heat[w], 4) for w in WHEEL_ORDER},
        "mu_after_cool": {w: round(mu_after_cool[w], 4) for w in WHEEL_ORDER},
        "tread_cooled_down": cooled,
        "wear_monotonic": monotonic,
        "no_grip_recovery_from_wear": no_recovery,
        "worn_wheels": worn,
    }


# ------------------------------------------------ 长直道末端改抓地：局部重算 vs 全程记录

def local_recompute_experiment(mu_factor: float = 1.05,
                               straight_id: str = "COOL") -> dict:
    """在最长直道（COOL）末端改一次抓地参数，比较局部重算与全程记录。

    热演化只依赖热源/电导，与 μ 锚点无关，因此从直道末端四轮状态重放后续段，
    入弯温度应与全程记录逐位一致，而细算步数与墙钟时间显著下降。
    """
    doc = build_main_lap()
    base = execute_doc(copy.deepcopy(doc),
                       controls={"pit_action": "stay"}, method="fine")
    runner = base["runner"]
    straight_idx = next(i for i, s in enumerate(runner.segments)
                        if s["id"] == straight_id)
    cut_time = sum(float(s["duration_s"])
                   for s in runner.segments[:straight_idx + 1])

    # 跑到直道末端，抓取四轮状态作为局部重算起点
    r0 = Runner(copy.deepcopy(doc), controls={"pit_action": "stay"}, method="fine")
    r0.advance(cut_time)
    states = {w: (r0.pack.wheels[w].t_t, r0.pack.wheels[w].t_c)
              for w in WHEEL_ORDER}
    remaining = r0.segments[straight_idx + 1:]

    local_doc = {
        "title": "local-grip-replay",
        "segments": copy.deepcopy(remaining),
        "measured_entries": list(doc["measured_entries"]),
        "controls_default": {"pace": 1.0, "pit_action": "stay"},
    }
    tt0 = sum(v[0] for v in states.values()) / 4
    tc0 = sum(v[1] for v in states.values()) / 4
    pack = Pack.create("local", "局部重放胎组", tt0, tc0)
    for w in WHEEL_ORDER:
        pack.wheels[w].t_t, pack.wheels[w].t_c = states[w]
        pack.wheels[w].reset_energy_baseline()
    r_local = Runner(local_doc, controls={"pit_action": "stay"},
                     method="fine", pack=pack)

    original_mu = P.MU_REF
    P.MU_REF = original_mu * mu_factor
    try:
        t0 = time.perf_counter()
        r_local.run_to_end()
        local_wall = time.perf_counter() - t0
        t0 = time.perf_counter()
        full = execute_doc(copy.deepcopy(doc),
                           controls={"pit_action": "stay"}, method="fine")
        full_wall = time.perf_counter() - t0
    finally:
        P.MU_REF = original_mu

    lm = {(r["corner"], w): r["wheels"][w]
          for r in r_local.readings for w in WHEEL_ORDER}
    fm = {(r["corner"], w): r["wheels"][w]
          for r in full["readings"] for w in WHEEL_ORDER}
    common = sorted(set(lm) & set(fm))
    max_dt = max(abs(lm[k]["t_t"] - fm[k]["t_t"]) for k in common)
    max_dmu = max(abs(lm[k]["mu"] - fm[k]["mu"]) for k in common)
    local_steps = r_local.pack.wheels["FL"].fine_steps
    full_steps = full["runner"].pack.wheels["FL"].fine_steps
    return {
        "straight_id": straight_id,
        "cut_time_s": cut_time,
        "mu_ref_factor": mu_factor,
        "replayed_corners": sorted({k[0] for k in common}),
        "max_temp_diff_c": round(max_dt, 8),
        "max_mu_diff": round(max_dmu, 6),
        "local_fine_steps_per_wheel": local_steps,
        "full_fine_steps_per_wheel": full_steps,
        "step_fraction": round(local_steps / full_steps, 4),
        "local_wallclock_s": round(local_wall, 5),
        "full_wallclock_s": round(full_wall, 5),
        "wallclock_ratio": round(local_wall / max(full_wall, 1e-9), 4),
        "cut_states": {w: {"t_t": round(states[w][0], 3),
                           "t_c": round(states[w][1], 3)} for w in WHEEL_ORDER},
    }


# -------------------------------- 同输入重跑：沿赛道找四轮入弯温度变化最大地点

def biggest_entry_change_experiment() -> dict:
    """用同一条驾驶输入重跑练习场景，逐入弯点比较四轮胎面温度变化。

    两次独立运行必须确定性一致；沿赛道相邻入弯点的四轮均值温差最大处，
    即温度变化最大的地点（换冷胎导致的跳变单独标注，不计入赛道加热/冷却）。
    """
    doc = build_main_lap()
    run1 = execute_doc(copy.deepcopy(doc), method="fine")
    run2 = execute_doc(copy.deepcopy(doc), method="fine")
    r1 = {(r["corner"], w): r["wheels"][w]["t_t"]
          for r in run1["readings"] for w in WHEEL_ORDER}
    r2 = {(r["corner"], w): r["wheels"][w]["t_t"]
          for r in run2["readings"] for w in WHEEL_ORDER}
    rerun_diff = max(abs(r1[k] - r2[k]) for k in r1)

    corners = [r["corner"] for r in run1["readings"]]
    means = {c: sum(r1[(c, w)] for w in WHEEL_ORDER) / 4
             for c in corners}
    jumps = []
    for a, b in zip(corners, corners[1:]):
        delta = means[b] - means[a]
        # PIT 换冷胎发生在 C2 与 OUT_H 之间
        involves_pit = a == "C2" and b == "OUT_H"
        jumps.append({
            "from": a, "to": b,
            "mean_tt_a": round(means[a], 3),
            "mean_tt_b": round(means[b], 3),
            "delta_c": round(delta, 3),
            "abs_delta_c": round(abs(delta), 3),
            "due_to_cold_swap": involves_pit,
        })
    track_jumps = [j for j in jumps if not j["due_to_cold_swap"]]
    biggest_track = max(track_jumps, key=lambda j: j["abs_delta_c"])
    biggest_overall = max(jumps, key=lambda j: j["abs_delta_c"])
    per_wheel_biggest = {}
    for w in WHEEL_ORDER:
        wj = []
        for a, b in zip(corners, corners[1:]):
            d = r1[(b, w)] - r1[(a, w)]
            wj.append({"from": a, "to": b, "delta_c": round(d, 3),
                       "abs_delta_c": round(abs(d), 3)})
        per_wheel_biggest[w] = max(wj, key=lambda x: x["abs_delta_c"])
    return {
        "rerun_deterministic_max_diff_c": round(rerun_diff, 8),
        "corner_order": corners,
        "corner_mean_tt": {c: round(means[c], 3) for c in corners},
        "jumps": jumps,
        "biggest_track_location": biggest_track,
        "biggest_overall_location": biggest_overall,
        "per_wheel_biggest": per_wheel_biggest,
    }
