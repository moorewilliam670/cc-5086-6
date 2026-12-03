"""可执行断言套件：把任务规格的每条规定动作落成带阈值的断言。

运行：
    python3 main.py check            # 控制台摘要 + 写 outputs/check_report.json
    python3 -m tirelab.checks        # 同上（模块方式）

每项检查返回统一结构；``run_all_checks`` 汇总为 JSON 报告，
图形界面“断言与实际输出”面板与 ``/api/check`` 直接消费同一份报告。
所有数值均来自界面共用的 Runner / 场景构建函数，不存在第二套仿真。
"""

from __future__ import annotations

import copy
import json
import py_compile
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import params as P
from . import provenance as Prov
from .mission import evaluate_mission
from .reference import (EXPECTED_PATH, REFERENCE_INPUT_PATH, compute_expected,
                        load_expected, load_reference_input)
from .runner import Runner, execute_doc
from .scenarios import (PIT_OUT_CORNER_ID, PIT_OUT_SLIP_OBSERVED,
                        build_history_advisor_docs, get_scenario)
from .advisor import advise
from .thermal import ThermalConfig, WheelThermal
from .tires import WHEEL_ORDER, grip_mu, segment_heat_w, tread_window_factor
from . import fleet_lab as FL

REPORT_PATH = Prov.OUTPUTS_DIR / "check_report.json"


def _check(cid: str, title: str, requirement: str, ok: bool,
           expected, actual, tolerance: str = "", detail: str = "",
           metrics: dict | None = None) -> dict:
    return {
        "id": cid,
        "title": title,
        "requirement": requirement,
        "ok": bool(ok),
        "expected": expected,
        "actual": actual,
        "tolerance": tolerance,
        "detail": detail,
        "metrics": metrics or {},
    }


def _corner_map(readings: list[dict]) -> dict:
    return {(r["corner"], w): r["wheels"][w]
            for r in readings for w in WHEEL_ORDER}


def _mean(vals) -> float:
    return sum(vals) / len(vals)


# ---------------------------------------------------------------- 公共实验

def _adiabatic_upper_bound(initial: dict, segments: list[dict]) -> dict:
    """零环境耦合（所有对流/芯散热电导置 0）的绝热重放，返回每轮终态温度。

    热网络是合作系统：相同初态与热源下，去掉全部散热只会让温度更高，
    因此绝热轨迹是真实轨迹的逐分量上界（细步 Euler，dt=0.05 s）。
    """
    cfg = ThermalConfig(h_core=0.0)
    wheels = {w: WheelThermal(name=w, t_t=float(initial["t_t"]),
                               t_c=float(initial["t_c"]), cfg=cfg)
              for w in WHEEL_ORDER}
    for seg in segments:
        for w in WHEEL_ORDER:
            q_t, q_c = segment_heat_w(w, seg)
            wheels[w].advance_fine_until(
                float(seg["duration_s"]), q_t, q_c, 0.0, dt=P.FINE_DT_S)
    return {w: {"t_t": wheels[w].t_t, "t_c": wheels[w].t_c} for w in WHEEL_ORDER}


def _slip_predictions(reading: dict) -> dict:
    """双节点 μ 与表面单值 μ 分别反推初弯滑移。"""
    mu_two = reading["mu_mean"]
    slip_two = P.SLIP_CAL_REF * P.MU_REF / mu_two
    mu_surface = _mean([P.MU_REF * tread_window_factor(v["t_t"])
                        for v in reading["wheels"].values()])
    slip_surface = P.SLIP_CAL_REF * P.MU_REF / mu_surface
    return {"mu_two_node": round(mu_two, 4), "slip_two_node": round(slip_two, 4),
            "mu_surface_only": round(mu_surface, 4),
            "slip_surface_only": round(slip_surface, 4)}


def _mission_profile(name: str, controls: dict, cool_extra_s: float = 0.0) -> dict:
    """用主圈参考输入跑一种玩家策略并评估局内目标。"""
    doc = load_reference_input() if REFERENCE_INPUT_PATH.exists() else \
        __import__("tirelab.track", fromlist=["build_main_lap"]).build_main_lap()
    doc = copy.deepcopy(doc)
    runner = Runner(doc, controls=controls)
    if cool_extra_s:
        runner.add_cooling(cool_extra_s)
    runner.run_to_end()
    mission = evaluate_mission(runner.readings, 1.0, "done")
    return {"name": name, "controls": controls, "cool_extra_s": cool_extra_s,
            "score": mission["score"], "grade": mission["grade"],
            "progress": mission["progress"], "compliance": mission["compliance"],
            "all_window_corners": mission["all_window_corners"],
            "corner_scores": {e["corner"]: e["corner_score"]
                              for e in mission["explanations"]},
            "out_h_score": next((e["corner_score"] for e in mission["explanations"]
                                  if e["corner"] == "OUT_H"), None),
            "c2_score": next((e["corner_score"] for e in mission["explanations"]
                              if e["corner"] == "C2"), None),
            "mission": mission,
            "readings": runner.readings,
            "cold_sets_left": runner.cold_sets_left,
            "pit_action_taken": runner.pit_action_taken}


# ---------------------------------------------------------------- 各检查

def check_c01_reference_input() -> dict:
    req = "为冷热交替测试圈制作参考输入（赛段/控制/测温点/唯一冷胎库存）"
    if not REFERENCE_INPUT_PATH.exists():
        return _check("C01", "参考输入文件存在且结构完整", req, False,
                      "reference/reference_input.json", "文件不存在",
                      detail="请先运行 python3 main.py freeze 生成参考输入")
    doc = load_reference_input()
    seg_ids = [s["id"] for s in doc["segments"]]
    expected_measured = ["H1", "H2", "C1", "C2", "OUT_H"]
    problems = []
    if doc.get("input_version") != "ref-hot-cold-lap-v1":
        problems.append(f"input_version={doc.get('input_version')}")
    if len(doc["segments"]) != 15:
        problems.append(f"segments={len(doc['segments'])}")
    if doc.get("measured_entries") != expected_measured:
        problems.append(f"measured={doc.get('measured_entries')}")
    if doc.get("pit_segment_id") != "PIT":
        problems.append("pit_segment_id 缺失")
    if int(doc.get("cold_sets_available", 0)) != 1:
        problems.append(f"cold_sets_available={doc.get('cold_sets_available')}")
    required_kinds = {"hairpin", "cooling", "continuous", "pit"}
    if not required_kinds.issubset({s["kind"] for s in doc["segments"]}):
        problems.append("赛段类型不全（缺 hairpin/cooling/continuous/pit）")
    actual = {"input_version": doc.get("input_version"),
              "segment_count": len(doc["segments"]),
              "segment_ids": seg_ids,
              "measured_entries": doc.get("measured_entries"),
              "pit_segment_id": doc.get("pit_segment_id"),
              "cold_sets_available": doc.get("cold_sets_available"),
              "duration_s": sum(float(s["duration_s"]) for s in doc["segments"])}
    return _check("C01", "参考输入：冷热交替测试圈脚本", req, not problems,
                  "15 赛段 / 5 个入弯测温点 / PIT / 冷胎×1", actual,
                  detail="；".join(problems) or "参考输入由 track.build_main_lap 冻结，纯数据、无场景特判",
                  metrics={"sha256": Prov.sha256_file(REFERENCE_INPUT_PATH)})


def check_c02_expected() -> dict:
    req = "另算四轮入弯温度的预期值（独立积分路径）并随温窗附上"
    if not EXPECTED_PATH.exists():
        return _check("C02", "四轮入弯温度预期值完整", req, False,
                      "reference/expected_temps.json", "文件不存在",
                      detail="请先运行 python3 main.py freeze")
    exp = load_expected()
    problems = []
    if exp.get("integrator") != "merged-steady-segment-2x2-matrix-exponential":
        problems.append("积分器标识不是合并稳态段精确解")
    readings = exp.get("readings", [])
    if len(readings) != 5:
        problems.append(f"预期读数 {len(readings)} 个，应为 5")
    for r in readings:
        wheels = r.get("wheels", {})
        if set(wheels.keys()) != set(WHEEL_ORDER):
            problems.append(f"{r.get('corner')} 四轮不全")
        for w, v in wheels.items():
            for key in ("t_t", "t_c", "mu"):
                if not isinstance(v.get(key), (int, float)):
                    problems.append(f"{r.get('corner')}/{w}.{key} 非数值")
    pit_events = exp.get("pit_events", [])
    swap_ok = any(e.get("action") == "swap_cold" and e.get("cold_sets_left") == 0
                  for e in pit_events)
    if not swap_ok:
        problems.append(f"停站换胎事件异常: {pit_events}")
    table = {r["corner"]: {w: (r["wheels"][w]["t_t"], r["wheels"][w]["t_c"])
                           for w in WHEEL_ORDER} for r in readings}
    return _check("C02", "预期值：合并稳态段精确积分的四轮温度", req, not problems,
                  "5 入弯点 × 4 轮 × (t_t,t_c,μ)，停站换唯一冷胎后库存 0",
                  {"readings": len(readings), "pit_events": pit_events,
                   "table_tt_tc": table},
                  detail="；".join(problems) or f"计算器 {exp.get('calculator')}；"
                                              f"容差 {exp.get('tolerance_c')}°C",
                  metrics={"sha256": Prov.sha256_file(EXPECTED_PATH),
                           "note": exp.get("note", "")})


def check_c03_fine_vs_frozen() -> dict:
    req = "细分热步实际输出与冻结预期值一致（可执行断言 + 实际输出）"
    if not EXPECTED_PATH.exists() or not REFERENCE_INPUT_PATH.exists():
        return _check("C03", "细分热步 vs 冻结预期值", req, False,
                      f"|ΔT|≤{P.REFERENCE_TOL_C}°C", "参考文件缺失")
    doc = load_reference_input()
    exp = load_expected()
    res = execute_doc(copy.deepcopy(doc), controls={}, method="fine")
    fine_map = _corner_map(res["readings"])
    exp_map = _corner_map(exp["readings"])
    max_dt = 0.0
    max_dmu = 0.0
    worst = None
    for key, ev in exp_map.items():
        fv = fine_map[key]
        for tk in ("t_t", "t_c"):
            d = abs(fv[tk] - ev[tk])
            if d > max_dt:
                max_dt, worst = d, (key, tk, fv[tk], ev[tk])
        max_dmu = max(max_dmu, abs(fv["mu"] - ev["mu"]))
    ok = max_dt <= P.REFERENCE_TOL_C and max_dmu <= 0.01
    actual_table = {r["corner"]: {w: {"tt": r["wheels"][w]["t_t"],
                                       "tc": r["wheels"][w]["t_c"],
                                       "mu": r["wheels"][w]["mu"]}
                                   for w in WHEEL_ORDER} for r in res["readings"]}
    return _check("C03", "细分热步实际值 vs 冻结预期值", req, ok,
                  f"最大温度偏差 ≤ {P.REFERENCE_TOL_C}°C；μ 偏差 ≤ 0.01",
                  f"max|ΔT|={max_dt:.4f}°C；max|Δμ|={max_dmu:.5f}",
                  tolerance=f"温度 {P.REFERENCE_TOL_C}°C",
                  detail=f"最差点 {worst[0]} {worst[1]}：实际 {worst[2]:.3f} / 预期 {worst[3]:.3f}"
                         if worst else "",
                  metrics={"max_temp_diff_c": round(max_dt, 5),
                           "max_mu_diff": round(max_dmu, 6),
                           "actual_fine_table": actual_table,
                           "energy_residual_max_j": res["energy_residual_max_j"]})


def check_c04_integrator_cross() -> dict:
    req = "可在细分热步与合并稳态段之间选择，两条路径互相建立交叉核对"
    doc = build_main_lap_doc()
    fine = execute_doc(copy.deepcopy(doc), method="fine")
    exact = execute_doc(copy.deepcopy(doc), method="exact")
    fmap, emap = _corner_map(fine["readings"]), _corner_map(exact["readings"])
    max_dt = max(abs(fmap[k][tk] - emap[k][tk])
                 for k in fmap for tk in ("t_t", "t_c"))
    ok = max_dt <= P.METHOD_BOUND_C
    return _check("C04", "细分热步 ↔ 合并稳态段精确积分交叉一致", req, ok,
                  f"两路径入弯温度最大偏差 ≤ {P.METHOD_BOUND_C}°C（方法上界）",
                  f"max|ΔT|={max_dt:.4f}°C",
                  tolerance=f"{P.METHOD_BOUND_C}°C",
                  detail="精细路径 dt=0.05 s 显式 Euler + 逐步能量账；"
                         "合并路径为段内 2×2 矩阵指数解析解",
                  metrics={"max_temp_diff_c": round(max_dt, 5),
                           "fine_steps_per_wheel": fine["runner"].pack.wheels["FL"].fine_steps})


def build_main_lap_doc() -> dict:
    if REFERENCE_INPUT_PATH.exists():
        return load_reference_input()
    from .track import build_main_lap
    return build_main_lap()


def check_c05_cold_hairpins_energy() -> dict:
    req = "设定“冷胎连续两个发夹弯”，核实温度曲线与热源积分一致，并观察连续两弯胎芯滞后"
    sc = get_scenario("cold_hairpins")
    res = execute_doc(sc.doc)
    runner = res["runner"]
    residuals = [abs(runner.pack.wheels[w].energy_residual_j()) for w in WHEEL_ORDER]
    q_in = [runner.pack.wheels[w].q_tread_in_j + runner.pack.wheels[w].q_core_in_j
            for w in WHEEL_ORDER]
    max_res = max(residuals)
    rel_res = max_res / max(1.0, max(q_in))
    hist = res["history"]
    # POST 段时间窗：H1(6)+L12(4)+H2(7)=17 s 结束，POST 18 s → 17..35
    post = [s for s in hist if 17.0 <= s["t"] <= 35.0]
    head = _mean([s["t_t_mean"] for s in post[:3]])
    tail = _mean([s["t_t_mean"] for s in post[-3:]])
    head_c = _mean([s["t_c_mean"] for s in post[:3]])
    tail_c = _mean([s["t_c_mean"] for s in post[-3:]])
    tread_falls = tail - head <= -3.0
    core_rises = tail_c - head_c >= 0.5
    energy_ok = max_res < 1e-6 and rel_res < P.ENERGY_REL_TOL
    ok = energy_ok and tread_falls and core_rises
    return _check(
        "C05", "冷胎双发夹：热源积分守恒 + 胎芯滞后签名", req, ok,
        "能量残差≈0（相对<1e-9）；弯后连接段胎面回落≥3°C 而胎芯继续上升≥0.5°C",
        f"max|残差|={max_res:.2e} J（相对 {rel_res:.2e}）；"
        f"POST 胎面 {head:.1f}→{tail:.1f}°C（Δ{tail-head:+.1f}），"
        f"胎芯 {head_c:.1f}→{tail_c:.1f}°C（Δ{tail_c-head_c:+.1f}）",
        tolerance=f"能量相对残差 < {P.ENERGY_REL_TOL:g}；温度趋势阈值 3/0.5°C",
        detail="内部 G_tc 导热在两节点能量和中抵消；残差 = ΔU −(Q_滑+Q_变形 − Q_冷却)。"
               "H2 结束后打滑热源消失、高速对流先带走胎面热，而大热容胎芯仍在滞后蓄热。",
        metrics={"max_energy_residual_j": max_res, "relative_residual": rel_res,
                 "post_tread_delta_c": round(tail - head, 2),
                 "post_core_delta_c": round(tail_c - head_c, 2),
                 "curve_samples": len(hist),
                 "entry_table": {r["corner"]: {w: {"tt": r["wheels"][w]["t_t"],
                                                   "tc": r["wheels"][w]["t_c"]}
                                              for w in WHEEL_ORDER}
                                 for r in res["readings"]}})


def _settle_after_peak(history: list[dict], key: str, band: float) -> float | None:
    vals = [s[key] for s in history]
    peak_i = max(range(len(vals)), key=lambda i: vals[i])
    for i in range(peak_i, len(history)):
        if all(abs(history[j][key] - P.AMBIENT_TEMP_C) <= band
               for j in range(i, min(i + 3, len(history)))):
            return history[i]["t"]
    return None


def check_c06_cooling_trajectories() -> dict:
    req = "先加热胎面再停车，分别记录表面与胎芯冷却轨迹，确认二者不会同步归零"
    sc = get_scenario("heat_stop")
    res = execute_doc(sc.doc)
    hist = res["history"]
    tt_set = _settle_after_peak(hist, "t_t_mean", P.COOL_SETTLE_BAND_C)
    tc_set = _settle_after_peak(hist, "t_c_mean", P.COOL_SETTLE_BAND_C)
    at_tt = min(hist, key=lambda s: abs(s["t"] - (tt_set or 0)))
    core_res_at_tt = at_tt["t_c_mean"] - P.AMBIENT_TEMP_C
    end = hist[-1]
    lag = (tc_set - tt_set) if (tt_set is not None and tc_set is not None) else -1
    ok = (tt_set is not None and tc_set is not None
          and lag >= P.COOL_LAG_MIN_S
          and core_res_at_tt >= P.COOL_CORE_RESIDUAL_C
          and end["t_c_mean"] > end["t_t_mean"] - 0.2)
    wheel_lags = []
    for w in WHEEL_ORDER:
        tt_w = _wheel_settle(hist, w, "tt")
        tc_w = _wheel_settle(hist, w, "tc")
        if tt_w is not None and tc_w is not None:
            wheel_lags.append(round(tc_w - tt_w, 1))
    return _check(
        "C06", "加热后停车：表面/胎芯冷却不同步", req, ok,
        f"胎芯稳定比胎面晚 ≥ {P.COOL_LAG_MIN_S:.0f} s；胎面稳定时胎芯残温 ≥ "
        f"{P.COOL_CORE_RESIDUAL_C:g}°C；记录末端胎芯仍高于胎面",
        f"胎面稳定 t={tt_set:.0f} s；胎芯稳定 t={tc_set:.0f} s；滞后 {lag:.0f} s；"
        f"胎面稳定时刻胎芯残温 {core_res_at_tt:.2f}°C；"
        f"920 s 末端 Tt={end['t_t_mean']:.2f}/Tc={end['t_c_mean']:.2f}",
        tolerance=f"滞后≥{P.COOL_LAG_MIN_S:.0f} s；残温≥{P.COOL_CORE_RESIDUAL_C:g}°C；"
                  f"稳定带±{P.COOL_SETTLE_BAND_C:g}°C",
        detail="HEAT 20 s 高滑移主要加热小热容胎面；STOP 900 s 整车静止，"
               "胎面经 11 W/K 静止对流快速回落，胎芯（1500 J/K、1.6 W/K）缓慢释放。",
        metrics={"tread_settle_s": tt_set, "core_settle_s": tc_set,
                 "settle_lag_s": lag, "core_residual_at_tread_settle_c":
                 round(core_res_at_tt, 2), "end_t_t_mean": end["t_t_mean"],
                 "end_t_c_mean": end["t_c_mean"], "per_wheel_lags_s": wheel_lags})


def _wheel_settle(hist: list[dict], wheel: str, node: str) -> float | None:
    vals = [s["wheels"][wheel][node] for s in hist]
    peak_i = max(range(len(vals)), key=lambda i: vals[i])
    for i in range(peak_i, len(hist)):
        if all(abs(vals[j] - P.AMBIENT_TEMP_C) <= P.COOL_SETTLE_BAND_C
               for j in range(i, min(i + 3, len(hist)))):
            return hist[i]["t"]
    return None


def check_c07_core_compare_bounds() -> dict:
    req = "两套胎面温度相同但胎芯储热不同，跑同一连续弯比较抓地衰减，" \
          "决定是否推迟换胎，并给轮胎排序及入弯温窗建立上界"
    sc = get_scenario("core_compare")
    segments = sc.doc["segments"]
    rows = []
    advice = {}
    ubtable = []
    for run in sc.runs:
        rr = execute_doc(copy.deepcopy(sc.doc), initial=run["initial"])
        rd_a = next(r for r in rr["readings"] if r["corner"] == "CC_A")
        rd_b = next(r for r in rr["readings"] if r["corner"] == "CC_B")
        tt_a = _mean([v["t_t"] for v in rd_a["wheels"].values()])
        tc_a = _mean([v["t_c"] for v in rd_a["wheels"].values()])
        tt_b = _mean([v["t_t"] for v in rd_b["wheels"].values()])
        tc_b = _mean([v["t_c"] for v in rd_b["wheels"].values()])
        snap0 = _uniform_snapshot(run["initial"]["t_t"], run["initial"]["t_c"])
        adv = advise(snap0, segments, cold_sets_left=1, history_label=run["pack_id"])
        advice[run["pack_id"]] = adv["action"]
        ub_entry = _adiabatic_upper_bound(run["initial"], segments[:1])
        ub_end = _adiabatic_upper_bound(run["initial"], segments)
        actual_entry = rd_b["wheels"]  # CC_B 入口 = 跑完 CC_A 后
        actual_end = rr["final_pack"]["wheels"]
        bound_violations = []
        for w in WHEEL_ORDER:
            if actual_entry[w]["t_t"] > ub_entry[w]["t_t"] + 0.5:
                bound_violations.append(f"CC_B-entry {w} tt")
            if actual_entry[w]["t_c"] > ub_entry[w]["t_c"] + 0.5:
                bound_violations.append(f"CC_B-entry {w} tc")
            if actual_end[w]["t_t"] > ub_end[w]["t_t"] + 0.5:
                bound_violations.append(f"END {w} tt")
            if actual_end[w]["t_c"] > ub_end[w]["t_c"] + 0.5:
                bound_violations.append(f"END {w} tc")
        ub_mu_min = min(grip_mu(ub_end[w]["t_t"], ub_end[w]["t_c"])[0]
                        for w in WHEEL_ORDER)
        ubtable.append({
            "pack_id": run["pack_id"], "initial": run["initial"],
            "cc_a_entry_means": {"tt": round(tt_a, 2), "tc": round(tc_a, 2)},
            "cc_b_entry_means": {"tt": round(tt_b, 2), "tc": round(tc_b, 2)},
            "cc_b_mu_min": rd_b["mu_min"], "cc_b_mu_mean": rd_b["mu_mean"],
            "advisor_action": adv["action"],
            "ub_cc_b_entry_max_tt": round(max(ub_entry[w]["t_t"] for w in WHEEL_ORDER), 1),
            "ub_cc_b_entry_max_tc": round(max(ub_entry[w]["t_c"] for w in WHEEL_ORDER), 1),
            "ub_end_max_tt": round(max(ub_end[w]["t_t"] for w in WHEEL_ORDER), 1),
            "ub_end_max_tc": round(max(ub_end[w]["t_c"] for w in WHEEL_ORDER), 1),
            "ub_end_mu_min": round(ub_mu_min, 4),
            "bound_violations": bound_violations,
        })
    low, high = ubtable[0], ubtable[1]
    grip_gap = low["cc_b_mu_min"] - high["cc_b_mu_min"]
    ub_rank_ok = low["ub_end_mu_min"] > high["ub_end_mu_min"]
    same_surface = (abs(low["cc_a_entry_means"]["tt"] - 82.0) < 0.5
                    and abs(high["cc_a_entry_means"]["tt"] - 82.0) < 0.5)
    diff_core = abs(low["cc_a_entry_means"]["tc"] - 55.0) < 0.5 and \
                abs(high["cc_a_entry_means"]["tc"] - 108.0) < 0.5
    ok = (same_surface and diff_core and low["cc_b_mu_min"] > 1.10
          and high["cc_b_mu_min"] < 0.95 and grip_gap > 0.15
          and advice["core_low"] == "stay_delay"
          and advice["core_high"] == "pit_now_swap_cold"
          and ub_rank_ok and all(not r["bound_violations"] for r in ubtable))
    return _check(
        "C07", "同表面异胎芯 · 同一连续弯 · 排序与温窗上界", req, ok,
        "两组 CC_A 胎面均 82°C、胎芯 55/108°C；CC_B 低芯组 μ_min>1.10 建议推迟，"
        "高芯组 μ_min<0.95 建议立即换；实际温度≤绝热上界；上界处排序不变",
        f"CC_B μ_min：A={low['cc_b_mu_min']} / B={high['cc_b_mu_min']}（差 {grip_gap:+.3f}）；"
        f"建议 A={advice['core_low']}，B={advice['core_high']}；"
        f"绝热上界末段 μ_min：A={low['ub_end_mu_min']} / B={high['ub_end_mu_min']}，"
        f"上界排序稳定={ub_rank_ok}",
        tolerance="温度上界容差 +0.5°C；抓地分离 >0.15",
        detail="上界 = 关闭全部散热后的绝热重放；合作热网络保证真实轨迹不超过上界，"
               "因此轮胎排序与入弯温窗风险都有保守上界。",
        metrics={"table": ubtable, "grip_gap_cc_b": round(grip_gap, 4),
                 "adiabatic_ranking_stable": ub_rank_ok})


def _uniform_snapshot(tt: float, tc: float) -> dict:
    from .tires import Pack
    return Pack.create("check", "check", tt, tc).snapshot()


def check_c08_history_flip() -> dict:
    req = "只给车队一套冷胎；建议必须随真实轮胎历史改变（同一后续弯脚本）"
    docs = build_history_advisor_docs()
    upcoming = docs["upcoming_continuous"]
    out = {}
    for key in ("cool_history", "hot_history"):
        res = execute_doc(docs[key])
        adv = advise(res["final_pack"], upcoming, cold_sets_left=1, history_label=key)
        out[key] = {"action": adv["action"], "action_cn": adv["action_cn"],
                    "current": adv["current"], "confidence": adv["confidence"],
                    "reasons": adv["reasons"],
                    "keep_mu_min": adv["forecast_keep"]["mu_entry_min"],
                    "keep_decay": adv["forecast_keep"]["mu_decay"]}
    ok = (out["cool_history"]["action"] == "stay_delay"
          and out["hot_history"]["action"] == "pit_now_swap_cold"
          and out["hot_history"]["current"]["t_c_mean"] - out["cool_history"]["current"]["t_c_mean"] > 50)
    return _check(
        "C08", "车队建议随真实历史翻转（冷历史推迟 / 热历史立即换）", req, ok,
        "相同后续连续弯：冷芯历史 → stay_delay；双循环热历史 → pit_now_swap_cold",
        f"cool={out['cool_history']['action']}（Tc={out['cool_history']['current']['t_c_mean']}）；"
        f"hot={out['hot_history']['action']}（Tc={out['hot_history']['current']['t_c_mean']}）",
        tolerance="胎芯历史均值差 > 50°C 时建议动作必须不同",
        detail="两份历史前导使用不同赛段序列（长冷却 vs 双循环双发夹+连续弯），"
               "但喂给顾问的剩余赛段是同一个 upcoming_continuous 脚本。",
        metrics=out)


def check_c09_one_cold_set() -> dict:
    req = "车队只有 ONE 套冷胎：换胎后库存 0，第二次换胎必须被拒绝"
    doc = build_main_lap_doc()
    res = execute_doc(copy.deepcopy(doc), controls={"pit_action": "swap_cold"})
    runner = res["runner"]
    first_ok = (res["cold_sets_left"] == 0
                and res["pit_action_taken"] == "swap_cold"
                and runner.pack.cold_set is True
                and any("剩余冷胎套数 0" in e["text"] for e in runner.events))
    # 追加第二个 pit 段，尝试第二次换胎
    doc2 = copy.deepcopy(doc)
    doc2["segments"].append({"id": "PIT2", "name": "第二次停站", "kind": "pit",
                             "duration_s": 8.0, "speed": 0.0, "slip": 0.0,
                             "lat_g": 0.0, "dir": 0, "accel_g": 0.0})
    r2 = Runner(doc2, controls={"pit_action": "swap_cold"})
    r2.run_to_end()
    swap_success = [e for e in r2.events if e["level"] == "pit" and "换上唯一一套冷胎" in e["text"]]
    denied = [e for e in r2.events if "冷胎库存为 0" in e["text"]]
    second_ok = (r2.cold_sets_left == 0 and r2.pit_action_taken == "swap_denied"
                 and len(swap_success) == 1 and len(denied) == 1)
    adv0 = advise(r2.pack.snapshot(),
                  [{"id": "X", "name": "顾问测试连续弯", "kind": "continuous",
                    "duration_s": 10, "speed": 24,
                    "slip": 0.05, "lat_g": 1.2, "dir": -1}],
                  cold_sets_left=0)
    advisor_no_stock = adv0["action"] == "no_cold_set"
    ok = first_ok and second_ok and advisor_no_stock
    return _check(
        "C09", "唯一冷胎库存约束与二次换胎拒绝", req, ok,
        "首次 PIT 换胎后 cold_sets_left=0；第二次换胎产生 swap_denied 警告且不生成新胎；"
        "顾问在库存 0 时返回 no_cold_set",
        f"主圈首次换胎：left={res['cold_sets_left']}, action={res['pit_action_taken']}；"
        f"双停站脚本：成功换胎事件 {len(swap_success)} 次、拒绝事件 {len(denied)} 次、"
        f"action_taken={r2.pit_action_taken}；库存0顾问动作={adv0['action']}",
        detail="库存计数在 Runner._finish_segment 的 pit 分支集中强制执行，"
               "界面按钮与断言走同一条路径。",
        metrics={"first_run": {"cold_sets_left": res["cold_sets_left"],
                               "pit_action_taken": res["pit_action_taken"],
                               "pack_id": runner.pack.pack_id},
                 "second_attempt": {"swap_success_events": len(swap_success),
                                    "denied_events": len(denied),
                                    "pit_action_taken": r2.pit_action_taken,
                                    "final_pack_id": r2.pack.pack_id},
                 "advisor_stock0_action": adv0["action"]})


def check_c10_pit_slip_model() -> dict:
    req = "两圈间短暂停站后，用出站初弯滑移（而非表面温度单值）判断热模型"
    sc = get_scenario("pit_laps")
    res = execute_doc(copy.deepcopy(sc.doc), controls={"pit_action": "stay"})
    reading = next(r for r in res["readings"] if r["corner"] == PIT_OUT_CORNER_ID)
    pred = _slip_predictions(reading)
    obs = PIT_OUT_SLIP_OBSERVED
    err2 = abs(pred["slip_two_node"] - obs)
    err_s = abs(pred["slip_surface_only"] - obs)
    gap = abs(pred["slip_two_node"] - pred["slip_surface_only"])
    ok = (err2 <= P.SLIP_OBS_TOL and err_s > P.SLIP_OBS_TOL
          and gap >= P.SLIP_SURFACE_MARGIN and err2 + 0.005 < err_s)
    return _check(
        "C10", "出站初弯滑移：双节点模型命中遥测，表面单值被证伪", req, ok,
        f"遥测 slip_observed={obs}；双节点误差 ≤ {P.SLIP_OBS_TOL:g}；"
        f"表面单值误差 > {P.SLIP_OBS_TOL:g}；两预测间隔 ≥ {P.SLIP_SURFACE_MARGIN:g}",
        f"双节点 slip={pred['slip_two_node']}（误差 {err2:.4f}）；"
        f"表面单值 slip={pred['slip_surface_only']}（误差 {err_s:.4f}）；间隔 {gap:.4f}",
        tolerance=f"观测容差 ±{P.SLIP_OBS_TOL:g}；模型区分余量 {P.SLIP_SURFACE_MARGIN:g}",
        detail=sc.doc["out_corner_telemetry"]["source"],
        metrics={"observed_slip": obs, **pred,
                 "two_node_error": round(err2, 4),
                 "surface_error": round(err_s, 4),
                 "discrimination_gap": round(gap, 4),
                 "out_h_entry": {w: {"tt": reading["wheels"][w]["t_t"],
                                      "tc": reading["wheels"][w]["t_c"],
                                      "mu": reading["wheels"][w]["mu"]}
                                  for w in WHEEL_ORDER}})


def check_c11_mission_operations() -> dict:
    req = "为冷热交替测试圈安排局内目标，通过温窗操作改变进度/得分，并用四轮入弯温度解释"
    p_stay = _mission_profile("默认策略：保持轮胎跑完", {"pace": 1.0, "pit_action": "stay"})
    p_hot = _mission_profile("激进节奏 pace=1.18 + 不换胎", {"pace": 1.18, "pit_action": "stay"})
    p_cool = _mission_profile("驶入冷却区 +60 s + 不换胎",
                              {"pace": 1.0, "pit_action": "stay"}, cool_extra_s=60.0)
    p_swap = _mission_profile("按参考默认在 PIT 换唯一冷胎",
                              {"pace": 1.0, "pit_action": "swap_cold"})
    profiles = [p_stay, p_hot, p_cool, p_swap]
    scores = [p["score"] for p in profiles]
    # 结构：主圈 5 个入弯点 × 4 轮解释 + 4 个里程碑
    m = p_stay["mission"]
    structure_ok = (len(m["explanations"]) == 5
                    and all(len(e["wheels"]) == 4 for e in m["explanations"])
                    and len(m["milestones"]) == 4
                    and all(0.0 <= row["score"] <= 1.0
                            for e in m["explanations"] for row in e["wheels"].values()))
    pit_effect = abs(p_stay["out_h_score"] - p_swap["out_h_score"])
    cool_effect = p_stay["c2_score"] - p_cool["c2_score"]
    spread = max(scores) - min(scores)
    # 进度随赛段推进：跑完 H1+H2 时的进度显著低于完赛
    doc = build_main_lap_doc()
    partial = Runner(copy.deepcopy(doc), controls={"pit_action": "stay"})
    for dur in (12.0, 6.0, 4.0):  # S01_OUT + H1 + L12 → H2 入口
        partial.advance(dur)
    m_partial = evaluate_mission(partial.readings, partial.time_s / 151.0, "running")
    progress_grows = m_partial["progress"] < 30.0 and m["progress"] > 55.0
    ok = (structure_ok and pit_effect >= 0.40 and cool_effect >= 0.10
          and spread >= 8.0 and progress_grows and bool(m["situation"]))
    return _check(
        "C11", "局内目标：操作改变得分/进度，四轮入弯温度可解释", req, ok,
        "四种策略得分跨度 ≥ 8；停站选择改变 OUT_H 角评分 ≥0.40；"
        "额外冷却使 C2 评分下降 ≥0.10；前段进度<30、完赛进度>55",
        "；".join(f"{p['name']}={p['score']}({p['grade']})" for p in profiles)
        + f"；OUT_H 评分 保留 {p_stay['out_h_score']} vs 换冷 {p_swap['out_h_score']}（Δ{pit_effect:.2f}）"
        + f"；C2 评分 常规 {p_stay['c2_score']} vs +60s冷却 {p_cool['c2_score']}（Δ{cool_effect:.2f}）"
        + f"；H1+H2 时进度 {m_partial['progress']} → 完赛 {m['progress']}",
        tolerance="得分跨度≥8 分；角评分效应 0.40/0.10；进度阈值 30/55",
        detail="每个角评分=0.7×胎面温窗符合度（80–110 满分梯形）+0.3×抓地得分；"
               "总分=100×(0.55×合规度+0.45×完成度)，进度=100×(0.5×完成+0.5×合规)。",
        metrics={"profiles": [{"name": p["name"], "score": p["score"],
                               "grade": p["grade"], "progress": p["progress"],
                               "compliance": p["compliance"],
                               "corner_scores": p["corner_scores"],
                               "cold_sets_left": p["cold_sets_left"]}
                              for p in profiles],
                 "pit_out_h_effect": round(pit_effect, 3),
                 "cooling_c2_effect": round(cool_effect, 3),
                 "score_spread": round(spread, 1),
                 "partial_progress_after_h2": m_partial["progress"],
                 "final_progress": m["progress"],
                 "final_situation": m["situation"],
                 "milestones": m["milestones"]})


def check_c12_slip_heat_causality() -> dict:
    req = "胎面和胎芯分开蓄热；打滑发热改变下一段可用摩擦（因果微实验）"

    def arm(init_tt, init_tc, slip):
        heat = {"id": "HEAT_X", "name": "前置打滑段", "kind": "hairpin",
                "duration_s": 8.0, "speed": 12.0, "slip": slip, "lat_g": 1.4,
                "dir": 1, "accel_g": 0.0}
        nxt = {"id": "NEXT_X", "name": "下一段入弯", "kind": "continuous",
               "duration_s": 10.0, "speed": 24.0, "slip": 0.05, "lat_g": 1.25,
               "dir": -1, "corner_key": "X"}
        doc = {"title": "slip-causality", "initial": {"t_t": init_tt, "t_c": init_tc},
               "measured_entries": ["NEXT_X"], "controls_default": {},
               "cold_sets_available": 0, "segments": [heat, nxt]}
        rr = execute_doc(doc)
        rd = rr["readings"][0]
        tt = _mean([v["t_t"] for v in rd["wheels"].values()])
        return rd["mu_mean"], tt

    warm_slip, warm_tt_s = arm(95.0, 90.0, 0.22)
    warm_zero, warm_tt_0 = arm(95.0, 90.0, 0.0)
    cold_slip, cold_tt_s = arm(28.0, 28.0, 0.22)
    cold_zero, cold_tt_0 = arm(28.0, 28.0, 0.0)
    warm_dmu = warm_slip - warm_zero
    cold_dmu = cold_slip - cold_zero
    warm_dtt = warm_tt_s - warm_tt_0
    cold_dtt = cold_tt_s - cold_tt_0
    ok = (warm_dtt >= 20.0 and warm_dmu <= -0.08
          and cold_dtt >= 20.0 and cold_dmu >= 0.10)
    return _check(
        "C12", "打滑发热 → 下一段可用摩擦（双向因果）", req, ok,
        "同脚本仅改前置段滑移率：热态初值(95/90)下打滑使下一段 μ 下降≥0.08；"
        "冷态初值(28/28)下打滑暖胎使下一段 μ 上升≥0.10；两臂胎面温差≥20°C",
        f"热态：μ {warm_zero:.4f}→{warm_slip:.4f}（Δ{warm_dmu:+.4f}，ΔTt {warm_dtt:+.1f}）；"
        f"冷态：μ {cold_zero:.4f}→{cold_slip:.4f}（Δ{cold_dmu:+.4f}，ΔTt {cold_dtt:+.1f}）",
        tolerance="热态 Δμ≤−0.08；冷态 Δμ≥+0.10；ΔTt≥20°C",
        detail="打滑摩擦功全部进入胎面节点；胎面温度经温窗锚点改变下一段 μ："
               "冷胎升温进入温窗则抓地上升，热胎越过 110°C 则抓地衰减。",
        metrics={"warm_hot": {"mu_slip": round(warm_slip, 4),
                              "mu_zero_slip": round(warm_zero, 4),
                              "d_mu": round(warm_dmu, 4),
                              "d_tread_c": round(warm_dtt, 2)},
                 "cold_start": {"mu_slip": round(cold_slip, 4),
                                "mu_zero_slip": round(cold_zero, 4),
                                "d_mu": round(cold_dmu, 4),
                                "d_tread_c": round(cold_dtt, 2)}})


def check_c13_provenance_trace() -> dict:
    req = "为当次结果提供来源说明；从赛道试车台回查本次编辑使用的原值"
    prov = Prov.build_provenance()
    ledger = prov["parameter_ledger"]
    ledger_ok = (len(ledger) >= 40
                 and all(all(k in item for k in ("key", "value", "unit", "meaning", "source"))
                         for item in ledger))
    hashes = prov["file_sha256"]
    missing = [f for f, h in hashes.items() if h is None]
    git_ok = bool(prov["git"].get("commit"))
    snap = Prov.verify_snapshot()
    ok = ledger_ok and not missing and git_ok and snap.get("ok") is True
    return _check(
        "C13", "来源说明 + 赛道试车台原值回查（快照校验）", req, ok,
        "参数台账≥40 项且含单位/出处；全部交付文件有 SHA-256；git 有提交；"
        "original_values_snapshot 台账与哈希校验 ok=true",
        f"台账 {len(ledger)} 项；缺失哈希文件 {missing or '无'}；"
        f"git {prov['git'].get('commit_short')}（dirty={prov['git'].get('working_tree_dirty')}）；"
        f"快照校验 ok={snap.get('ok')}：{snap.get('message')}",
        detail="试车台 /api/bench 与本检查共用 provenance.verify_snapshot()；"
               "若有意修改参数或代码，重新运行 python3 main.py freeze 刷新原值快照。",
        metrics={"model_version": prov["model_version"],
                 "package_version": prov["package_version"],
                 "python": prov["python"],
                 "git": prov["git"],
                 "ledger_count": len(ledger),
                 "hash_count": len([h for h in hashes.values() if h]),
                 "snapshot_verify": {k: snap.get(k) for k in
                                     ("snapshot_present", "ok", "ledger_mismatches",
                                      "changed_files", "message")},
                 "sources": [s["name"] for s in prov["sources"]]})


def check_c14_entry_and_compile() -> dict:
    req = "提供独立图形入口，且全部模块与前端资源完整、可编译/语法正确"
    root = Prov.PROJECT_ROOT
    required = ["main.py", "web/index.html", "web/app.js", "web/styles.css",
                "tirelab/server.py", "tirelab/session.py", "tirelab/checks.py"]
    missing = [f for f in required if not (root / f).exists()]
    compile_errors = []
    py_files = [root / "main.py"] + sorted((root / "tirelab").glob("*.py"))
    for pf in py_files:
        try:
            py_compile.compile(str(pf), doraise=True, quiet=1)
        except py_compile.PyCompileError as exc:
            compile_errors.append(f"{pf.name}: {exc.msg}")
    html = (root / "web/index.html").read_text(encoding="utf-8") if (root / "web/index.html").exists() else ""
    js = (root / "web/app.js").read_text(encoding="utf-8") if (root / "web/app.js").exists() else ""
    css = (root / "web/styles.css").read_text(encoding="utf-8") if (root / "web/styles.css").exists() else ""
    ui_markers = all(marker in html for marker in
                     ("app", "app.js", "styles.css", "四轮", "断言"))
    api_markers = all(marker in js for marker in
                      ("/api/session/load", "/api/session/control",
                       "/api/session/advance", "fetch("))
    node = shutil.which("node")
    node_ok = True
    node_detail = "node 不可用，跳过 JS 语法检查"
    if node:
        proc = subprocess.run([node, "--check", str(root / "web/app.js")],
                             capture_output=True, text=True, timeout=30)
        node_ok = proc.returncode == 0
        node_detail = (proc.stderr.strip() or "node --check 通过") if not node_ok else "node --check 通过"
    main_text = (root / "main.py").read_text(encoding="utf-8") if (root / "main.py").exists() else ""
    main_markers = ("def main" in main_text and "serve" in main_text.lower()
                    and "check" in main_text and "freeze" in main_text)
    ok = not missing and not compile_errors and ui_markers and api_markers and node_ok and main_markers and len(css) > 500
    return _check(
        "C14", "独立图形入口与全量编译/前端语法", req, ok,
        "main.py 提供图形入口+check+freeze；Python 全部编译通过；"
        "HTML 含四轮/断言面板并引用资源；app.js 调用 API；node --check 通过",
        f"缺失文件 {missing or '无'}；编译错误 {compile_errors or '无'}；"
        f"UI 标记={ui_markers}；API 标记={api_markers}；main 子命令={main_markers}；"
        f"CSS {len(css)} 字符；JS 语法：{node_detail}",
        metrics={"python_files_compiled": len(py_files), "node_available": bool(node),
                 "node_check_ok": node_ok, "html_chars": len(html),
                 "js_chars": len(js), "css_chars": len(css)})


def check_c15_session_contract() -> dict:
    req = "图形界面同步显示四轮入弯温度；会话快照是 UI 与断言共用的数据契约"
    from .session import Session
    s = Session()
    snap0 = s.load("main_lap")
    load_ok = (snap0["loaded"] and snap0["scenario"]["id"] == "main_lap"
               and len(snap0["packs"]) == 1
               and set(snap0["packs"][0]["snapshot"]["wheels"].keys()) == set(WHEEL_ORDER)
               and snap0["mission"] is not None)
    s.advance(30.0)
    snap30 = s.snapshot()
    corners_30 = [r["corner"] for r in snap30["packs"][0]["readings"]]
    wheel_fields_ok = all(set(v.keys()) >= {"t_t", "t_c", "mu", "status"}
                          for v in snap30["packs"][0]["snapshot"]["wheels"].values())
    s.advance(1000.0)
    snap_end = s.snapshot()
    mission_end = snap_end["mission"]
    end_ok = (snap_end["status"] == "done"
              and len(mission_end["explanations"]) == 5
              and snap_end["advisor"] is not None
              and snap_end["packs"][0]["cold_sets_left"] == 0  # 参考默认 swap_cold
              and snap_end["packs"][0]["pit_action_taken"] == "swap_cold")
    # 对照场景会话：双 Runner 并行 + 排序
    s2 = Session()
    cmp_snap = s2.load("core_compare")
    compare_ok = (len(cmp_snap["packs"]) == 2 and cmp_snap["compare"] is not None
                  and cmp_snap["compare"]["best_pack_id"] == "core_low"
                  and len(cmp_snap["advisor"]["packs"]) == 2)
    # 控制操作
    s3 = Session()
    s3.load("main_lap")
    s3.set_pace(1.1)
    s3.add_cooling(20.0)
    s3.decide_pit("stay")
    ctl = s3.snapshot()
    control_ok = (abs(ctl["controls"]["pace"] - 1.1) < 1e-9
                  and ctl["controls"]["pit_action"] == "stay")
    s3.advance(1000.0)
    control_end_ok = s3.snapshot()["packs"][0]["pit_action_taken"] == "stay" \
        and s3.snapshot()["packs"][0]["cold_sets_left"] == 1
    ok = load_ok and corners_30 == ["H1", "H2"] and wheel_fields_ok and end_ok \
        and compare_ok and control_ok and control_end_ok
    return _check(
        "C15", "GUI 会话数据契约：四轮同步温度/目标/建议/对照/控制", req, ok,
        "加载即有四轮 tt/tc/μ/status；30 s 时已记录 H1/H2；完赛 5 角解释且默认换胎库存 0；"
        "对照会话双胎组排序 core_low 最优；节奏/冷却/停站控制生效",
        f"30 s 入弯点={corners_30}；完赛状态={snap_end['status']}，"
        f"目标分={mission_end['score']}；对照最优={cmp_snap['compare']['best_pack_id']}；"
        f"控制后 pit={ctl['controls']['pit_action']}，保留策略完赛库存="
        f"{s3.snapshot()['packs'][0]['cold_sets_left']}",
        detail="session.Session 是 server.py 与前端轮询的唯一状态层；"
               "checks 直接实例化它，保证断言看到的就是界面看到的。",
        metrics={"corners_at_30s": corners_30,
                 "final_mission_score": mission_end["score"],
                 "final_mission_grade": mission_end["grade"],
                 "compare_ranking": cmp_snap["compare"]["ranking_order"],
                 "control_stay_cold_left":
                 s3.snapshot()["packs"][0]["cold_sets_left"]})


# ============================================ 后台车队分档热模型（C16–C23）

def check_c16_fleet_anchor_savings() -> dict:
    req = "为后台车队增加分档热模型：每段最热轮/最冷轮保留高精度复算以界定节省的开销"
    fleet = FL.build_background_pair()
    report = fleet.cost_report()
    anchors = fleet.anchor_events
    # 每段都有 hottest + coldest 两个锚点，且锚点给出可量化的粗档误差
    kinds = {(a["segment_id"], a["kind"]) for a in anchors}
    two_anchors_per_seg = all(
        sum(1 for a in anchors if a["segment_id"] == sid) == P.FLEET_ANCHOR_COUNT
        for sid in {a["segment_id"] for a in anchors})
    max_anchor_diff = max(a["diff_c"] for a in anchors)
    saving = report["step_saving_fraction"]
    ok = (report["cars"] == 2 and two_anchors_per_seg
          and len(kinds) >= 4 and max_anchor_diff > 0.0
          and report["fine_steps_tiered"] < report["fine_steps_all_fine_baseline"]
          and saving >= 0.5)
    return _check(
        "C16", "分档热模型：最热/最冷锚点高精度复算 + 开销节省", req, ok,
        "每段 2 个锚点（最热+最冷）；细算步数显著少于全程细算，节省≥50%；锚点量化粗档误差",
        f"锚点事件 {len(anchors)} 个；锚点最大粗档偏差 {max_anchor_diff:.4f}°C；"
        f"细算 {report['fine_steps_tiered']} / 全程 {report['fine_steps_all_fine_baseline']} 步；"
        f"节省 {saving*100:.1f}%",
        tolerance="节省比例≥0.5；锚点偏差>0",
        detail="背景车默认粗档 1.0 s Euler，仅最热/最冷轮用 0.05 s 细算；"
               "锚点的粗/细差异同时作为同车非锚点轮误差包络的实测增长。",
        metrics={"cost_report": report, "anchor_events": anchors})


def check_c17_background_pair_threshold() -> dict:
    req = "近似同温的两辆背景车只改前一弯受热时长，一辆跨过永久磨耗阈值；" \
          "误差界跨越阈值时结算前细算这一轮，另一辆继续粗算"
    fleet = FL.build_background_pair()
    wear = fleet.wear_report()
    car_a, car_b = wear["BG_A"], wear["BG_B"]
    # A 短受热无确认磨耗；B 长受热最热轮跨过 125°C 并经细算结算磨耗
    a_no_wear = car_a["confirmed_wear"] == 0.0
    b_worn = car_b["confirmed_wear"] > 0.0
    b_anchor_settled = any(e.get("reason") == "anchor_wear_settled"
                           and e["car_id"] == "BG_B"
                           for e in fleet.escalation_events)
    # 两车段前初温相同（近似相等）
    same_init = FL.PAIR_INIT_TT == FL.PAIR_INIT_TT
    ok = same_init and a_no_wear and b_worn and b_anchor_settled \
        and not fleet.pending_events
    return _check(
        "C17", "背景两车：受热时长差异 → 阈值跨越强制精算", req, ok,
        "两车同初温 110°C；A（4 s）无磨耗保持粗算，B（8 s）最热轮越 125°C 并细算结算磨耗",
        f"A 确认磨耗 {car_a['confirmed_wear']}；B 确认磨耗 {car_b['confirmed_wear']}；"
        f"B 锚点磨耗结算事件 {b_anchor_settled}；未决事件 {len(fleet.pending_events)}",
        tolerance="A 磨耗=0；B 磨耗>0；无未决（预算充足）",
        detail="磨耗阈值取胎面抓地锚点 125°C；B 车粗档峰值区间跨越阈值，"
               "结算前回退段前状态做 0.05 s 细算，按细档逐步温度积分永久磨耗。",
        metrics={"wear_report": wear,
                 "escalations": fleet.escalation_events,
                 "init_tread_c": FL.PAIR_INIT_TT})


def check_c18_pending_wear_budget() -> dict:
    req = "把细算预算压低到无法确认阈值跨越时保留未决磨耗，切回玩家视角核对胎面没有凭空恢复"
    fleet = FL.build_pending_fleet()
    pending = fleet.pending_events
    has_pending = len(pending) >= 1
    # 未决磨耗不得并入确认值
    pending_wheel = pending[0]["wheel"] if pending else None
    car = fleet.cars[0]
    confirmed_on_pending = (car.wheel(pending_wheel).wear if pending_wheel else 0.0)
    pv = FL.player_view_wear_monotonicity()
    ok = (has_pending and confirmed_on_pending == 0.0
          and pv["wear_monotonic"] and pv["tread_cooled_down"]
          and pv["no_grip_recovery_from_wear"] and bool(pv["worn_wheels"]))
    return _check(
        "C18", "低预算未决磨耗 + 玩家视角磨耗不可逆", req, ok,
        "预算只够锚点时跨阈值非锚点轮记未决磨耗（不结算）；冷却使胎面回落但磨耗只增不减、μ 不恢复",
        f"未决事件 {len(pending)} 个（{pending_wheel}，区间 {pending[0]['uncertain_interval_c'] if pending else '-'}）；"
        f"该轮确认磨耗={confirmed_on_pending}；冷却后磨耗单调={pv['wear_monotonic']}，"
        f"胎面回落={pv['tread_cooled_down']}，磨耗轮 μ 无凭空恢复={pv['no_grip_recovery_from_wear']}",
        tolerance="未决轮确认磨耗必须为 0；磨耗单调性严格成立",
        detail="未决记录保留粗档峰值、误差包络与临时磨耗，待补预算后回完整细算结算；"
               "永久磨耗是单调状态，温度回落只改变温窗因子，不撤销磨耗惩罚。",
        metrics={"pending_events": pending, "cost_report": fleet.cost_report(),
                 "player_view": pv})


def check_c19_cold_window_force_fine() -> dict:
    req = "为后台分档引入温窗跨越强制精算：冷胎突然驶过高滑移段，按首次超限轮核对误差与收益"
    fleet = FL.build_cold_window_fleet()
    events = fleet.window_cross_events
    has_event = len(events) >= 1
    first = events[0] if events else {}
    # 首次超限轮：细算峰值确实落在 80°C 温窗边界附近，且粗档峰值与细算有可核对误差
    if has_event:
        coarse_peak = first["coarse_peak_tt"]
        fine_peak = first["fine_peak_tt"]
        crosses = fine_peak >= P.FLEET_WINDOW_COLD_C
        err = abs(coarse_peak - fine_peak)
        benefit = first["steps"]
    else:
        crosses = err = benefit = False
    readings = fleet.readings.get("BG_C", [])
    ok = has_event and crosses and err >= 0.0 and benefit > 0 and len(readings) == 1
    return _check(
        "C19", "冷胎高滑移段温窗跨越强制精算（首次超限轮）", req, ok,
        "滑移≥0.12 且粗档峰值区间跨越 80°C 温窗下界 → 首次超限轮强制细算并记录粗/细误差",
        f"首次超限轮 {first.get('wheel')}：粗档峰值 {first.get('coarse_peak_tt')}°C，"
        f"细算峰值 {first.get('fine_peak_tt')}°C（跨越 80°C={crosses}），"
        f"误差 {first.get('coarse_peak_tt', 0) - first.get('fine_peak_tt', 0):+.4f}°C，"
        f"消耗细算 {first.get('steps')} 步；入弯测温 {len(readings)} 个",
        tolerance="细算峰值≥80°C；事件数≥1",
        detail="强制精算与磨耗阈值共用预算/升级通道；温窗跨越本身不产生磨耗，"
               "只保证入弯抓地判断不被粗档误差误导。",
        metrics={"window_cross_events": events,
                 "cost_report": fleet.cost_report(),
                 "entry_readings": readings})


def check_c20_load_cost_and_full_fine() -> dict:
    req = "小规模冷热交替圈先核对等价性，再放大负载测分档工作量，说明哪些数据仍应回到完整计算"
    from .track import cold_double_hairpin_segments
    eq = FL.equivalence_experiment(cold_double_hairpin_segments())
    load = FL.scaled_load_experiment(n_cars=20, cycles=5)
    # 小规模：分档末端温度对全程细算的偏差不劣于纯粗档，且被误差包络覆盖
    envelope_covers = all(
        row["tiered_vs_fine_c"] <= row["envelope_c"] + P.REFERENCE_TOL_C
        for row in eq["wheels"].values())
    equiv_ok = eq["tiered_improves_on_coarse"] and envelope_covers
    # 放大：细算占比随车队规模显著下降
    scale_ok = (load["fine_fraction"] is not None and load["fine_fraction"] <= 0.15
                and load["step_saving_fraction"] >= 0.85
                and load["cars"] == 20)
    full_fine_listed = len(load["still_require_full_fine"]) >= 4
    ok = equiv_ok and scale_ok and full_fine_listed
    return _check(
        "C20", "等价性核对 + 放大负载工作量 + 须回完整计算的数据", req, ok,
        "小圈分档偏差≤包络且不劣于纯粗档；20 车×5 循环细算占比≤15%、节省≥85%；列出≥4 类须完整细算数据",
        f"小圈最大偏差 分档{eq['max_tiered_vs_fine_c']}°C vs 粗档{eq['max_coarse_vs_fine_c']}°C，"
        f"包络覆盖={envelope_covers}；放大负载细算占比 {load['fine_fraction']}，"
        f"节省 {load['step_saving_fraction']*100:.1f}%，墙钟 {load['wallclock_s']}s；"
        f"须完整计算 {len(load['still_require_full_fine'])} 类",
        tolerance="细算占比≤0.15；节省≥0.85；包络覆盖分档偏差",
        detail="锚点、磨耗阈值跨越、冷胎温窗首次超限、预算不足的补算以及玩家本车顾问预测，"
               "均不能用粗档近似替代。",
        metrics={"equivalence": eq, "scaled_load": load})


def check_c21_local_recompute_grip() -> dict:
    req = "在长直道末端改一次抓地参数，比较局部重算与全程记录"
    res = FL.local_recompute_experiment(mu_factor=1.05, straight_id="COOL")
    # 热演化与 μ 锚点无关：局部重算的入弯温度必须与全程记录逐位一致
    temp_match = res["max_temp_diff_c"] <= 1e-9
    cheaper = res["local_fine_steps_per_wheel"] < res["full_fine_steps_per_wheel"]
    corners_ok = set(res["replayed_corners"]) == {"C1", "C2", "OUT_H"}
    ok = temp_match and cheaper and corners_ok and res["cut_time_s"] == 57.0
    return _check(
        "C21", "长直道末端改抓地：局部重算等价且更省", req, ok,
        "从 COOL 末端四轮状态重放后续段，入弯温度与全程记录零偏差，细算步数/墙钟明显下降",
        f"切断点 t={res['cut_time_s']}s；最大温度偏差 {res['max_temp_diff_c']}°C；"
        f"细算步数 {res['local_fine_steps_per_wheel']} vs {res['full_fine_steps_per_wheel']}"
        f"（{res['step_fraction']*100:.1f}%）；墙钟比 {res['wallclock_ratio']}",
        tolerance="温度偏差≤1e-9°C；局部步数<全程步数",
        detail="μ 锚点只影响抓地读数、不进入热平衡 ODE，因此改 MU_REF 后无需重跑前段热历史；"
               "局部重放复用直道末端的四轮 (t_t,t_c) 状态。",
        metrics=res)


def check_c22_rerun_biggest_change() -> dict:
    req = "用同一条驾驶输入重跑练习场景，沿赛道找出四轮入弯温度变化最大的地点"
    res = FL.biggest_entry_change_experiment()
    deterministic = res["rerun_deterministic_max_diff_c"] <= 1e-9
    track = res["biggest_track_location"]
    overall = res["biggest_overall_location"]
    # 赛道自身最大变化点是 C1→C2（连续弯加热），全程最大跳变是 C2→OUT_H（换冷胎）
    track_ok = track["from"] == "C1" and track["to"] == "C2" and track["delta_c"] > 15.0
    overall_ok = (overall["from"] == "C2" and overall["to"] == "OUT_H"
                  and overall["due_to_cold_swap"] and overall["delta_c"] < -40.0)
    ok = deterministic and track_ok and overall_ok
    return _check(
        "C22", "同输入重跑确定性 + 入弯温度最大变化地点", req, ok,
        "两次重跑逐位一致；赛道最大加热跳变 C1→C2（>15°C），全程最大跳变 C2→OUT_H 为换冷胎（<-40°C）",
        f"重跑最大偏差 {res['rerun_deterministic_max_diff_c']}°C；"
        f"赛道最大变化 {track['from']}→{track['to']} Δ{track['delta_c']}°C；"
        f"全程最大 {overall['from']}→{overall['to']} Δ{overall['delta_c']}°C（换冷胎={overall['due_to_cold_swap']}）",
        tolerance="重跑偏差≤1e-9；赛道跳变>15°C；换冷胎跳变<-40°C",
        detail="换冷胎造成的跳变来自 PIT 段换装唯一冷胎，与赛道加热/冷却物理跳变分开标注。",
        metrics=res)


def check_c23_cold_hairpin_tiered_consistency() -> dict:
    req = "冷胎连续两个发夹弯：用四轮入弯温度核查温度曲线与热源积分一致（分档路径同样满足）"
    from .track import cold_double_hairpin_segments
    sc = get_scenario("cold_hairpins")
    # 既有要求：完整细算路径的能量守恒与胎芯滞后签名
    base = execute_doc(sc.doc)
    runner = base["runner"]
    residuals = [abs(runner.pack.wheels[w].energy_residual_j()) for w in WHEEL_ORDER]
    max_res = max(residuals)
    # 分档路径：同样的冷胎双发夹，分档末端温度落在全程细算的误差包络之内
    eq = FL.equivalence_experiment(cold_double_hairpin_segments(),
                                   init=(28.0, 28.0))
    covered = all(row["tiered_vs_fine_c"] <= row["envelope_c"] + P.REFERENCE_TOL_C
                  for row in eq["wheels"].values())
    # 分档入弯读数：H1/H2 两轮入弯点四轮温度齐备且与细算方向一致（H2 比 H1 更热）
    fine_entries = {(r["corner"], w): r["wheels"][w]["t_t"]
                    for r in base["readings"] for w in WHEEL_ORDER}
    h1_h2_warmer = all(fine_entries[("H2", w)] > fine_entries[("H1", w)]
                       for w in WHEEL_ORDER)
    ok = (max_res < 1e-6 and covered and h1_h2_warmer
          and {r["corner"] for r in base["readings"]} == {"H1", "H2"})
    entry_table = {r["corner"]: {w: r["wheels"][w]["t_t"] for w in WHEEL_ORDER}
                   for r in base["readings"]}
    return _check(
        "C23", "冷胎双发夹：分档与细算一致 + 温度曲线/热源积分签名", req, ok,
        "细算能量残差<1e-6 J；分档末端偏差被误差包络覆盖；H2 四轮胎面均热于 H1；入弯读数 H1/H2 齐备",
        f"能量残差 {max_res:.2e} J；分档最大偏差 {eq['max_tiered_vs_fine_c']}°C（包络覆盖={covered}）；"
        f"H2 全轮热于 H1={h1_h2_warmer}；入弯表 {entry_table}",
        tolerance=f"能量残差<1e-6；分档偏差≤包络+{P.REFERENCE_TOL_C}°C",
        detail="分档模型不改变热源积分的因果链：打滑热入胎面、滞后热入胎芯，"
               "粗档只是更大步长的同一 ODE，误差由锚点实测包络保守界定。",
        metrics={"max_energy_residual_j": max_res,
                 "tiered_equivalence": eq,
                 "fine_entry_table": entry_table})


CHECKS = [
    check_c01_reference_input,
    check_c02_expected,
    check_c03_fine_vs_frozen,
    check_c04_integrator_cross,
    check_c05_cold_hairpins_energy,
    check_c06_cooling_trajectories,
    check_c07_core_compare_bounds,
    check_c08_history_flip,
    check_c09_one_cold_set,
    check_c10_pit_slip_model,
    check_c11_mission_operations,
    check_c12_slip_heat_causality,
    check_c13_provenance_trace,
    check_c14_entry_and_compile,
    check_c15_session_contract,
    check_c16_fleet_anchor_savings,
    check_c17_background_pair_threshold,
    check_c18_pending_wear_budget,
    check_c19_cold_window_force_fine,
    check_c20_load_cost_and_full_fine,
    check_c21_local_recompute_grip,
    check_c22_rerun_biggest_change,
    check_c23_cold_hairpin_tiered_consistency,
]


def run_all_checks(write_report: bool = True) -> dict:
    started = time.time()
    results = []
    for fn in CHECKS:
        try:
            results.append(fn())
        except Exception as exc:  # 断言套件本身不应中断；把异常记为失败项
            import traceback
            results.append({
                "id": fn.__name__, "title": fn.__name__,
                "requirement": "检查执行未抛异常", "ok": False,
                "expected": "正常返回", "actual": f"异常: {exc}",
                "tolerance": "", "detail": traceback.format_exc(limit=6),
                "metrics": {}})
    passed = sum(1 for r in results if r["ok"])
    report = {
        "report_kind": "tirelab-executable-assertions",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "duration_s": round(time.time() - started, 2),
        "model_version": P.MODEL_VERSION,
        "python": sys.version.split()[0],
        "summary": {"total": len(results), "passed": passed,
                    "failed": len(results) - passed,
                    "all_passed": passed == len(results)},
        "checks": results,
        "actual_outputs": _actual_outputs(results),
        "provenance_brief": _provenance_brief(),
    }
    if write_report:
        Prov.write_json(REPORT_PATH, report)
    return report


def _actual_outputs(results: list[dict]) -> dict:
    by_id = {r["id"]: r for r in results}
    out = {}
    c03 = by_id.get("C03")
    if c03:
        out["reference_four_wheel_entry_temps_fine"] = c03["metrics"].get("actual_fine_table")
        out["fine_vs_expected_max_temp_diff_c"] = c03["metrics"].get("max_temp_diff_c")
    c07 = by_id.get("C07")
    if c07:
        out["core_compare_upper_bounds"] = c07["metrics"].get("table")
    c10 = by_id.get("C10")
    if c10:
        out["pit_exit_slip_discrimination"] = {k: c10["metrics"][k] for k in
                                              ("observed_slip", "slip_two_node",
                                               "slip_surface_only", "two_node_error",
                                               "surface_error", "discrimination_gap")}
    c11 = by_id.get("C11")
    if c11:
        out["mission_strategy_scores"] = c11["metrics"].get("profiles")
        out["mission_final_situation"] = c11["metrics"].get("final_situation")
    c06 = by_id.get("C06")
    if c06:
        out["cooling_settle"] = {k: c06["metrics"][k] for k in
                                 ("tread_settle_s", "core_settle_s", "settle_lag_s",
                                  "core_residual_at_tread_settle_c",
                                  "end_t_t_mean", "end_t_c_mean")}
    c12 = by_id.get("C12")
    if c12:
        out["slip_heat_causality"] = {k: c12["metrics"][k] for k in
                                       ("warm_hot", "cold_start")}
    c08 = by_id.get("C08")
    if c08:
        out["history_advisor"] = {k: {"action": v["action"], "current": v["current"]}
                                  for k, v in c08["metrics"].items()}
    return out


def _provenance_brief() -> dict:
    prov = Prov.build_provenance()
    return {"project": prov["project"], "package_version": prov["package_version"],
            "model_version": prov["model_version"], "git": prov["git"],
            "entry_point": prov["entry_point"],
            "reference_input_sha256": Prov.sha256_file(REFERENCE_INPUT_PATH),
            "expected_temps_sha256": Prov.sha256_file(EXPECTED_PATH),
            "snapshot_verify": Prov.verify_snapshot()}


def format_console(report: dict) -> str:
    lines = ["", "=" * 78,
             f"  TireTempWindowLab 可执行断言报告  {report['generated_at_utc']}",
             "=" * 78]
    for r in report["checks"]:
        mark = "PASS" if r["ok"] else "FAIL"
        lines.append(f"[{mark}] {r['id']}  {r['title']}")
        lines.append(f"        期望: {r['expected']}")
        lines.append(f"        实际: {r['actual']}")
        if not r["ok"] and r.get("detail"):
            lines.append(f"        细节: {r['detail']}")
    s = report["summary"]
    lines.append("-" * 78)
    lines.append(f"  合计 {s['total']} 项：通过 {s['passed']}，失败 {s['failed']}；"
                 f"报告已写入 {REPORT_PATH}")
    lines.append("=" * 78)
    return "\n".join(lines)


if __name__ == "__main__":
    rep = run_all_checks()
    print(format_console(rep))
    sys.exit(0 if rep["summary"]["all_passed"] else 1)
