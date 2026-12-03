"""参考输入与四轮入弯温度预期值。

- :func:`build_reference_input` 重新导出 ``track.build_main_lap`` 的数据；
- :func:`compute_expected` 用**合并稳态段精确积分**这条独立路径计算预期值，
  与界面/断言默认使用的细分热步路径交叉核对；
- :func:`freeze_reference` 把参考输入、预期值与原值快照写入 ``reference/``。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from . import params as P
from .provenance import (PROJECT_ROOT, REFERENCE_DIR, build_provenance, write_json,
                         sha256_file)
from .thermal import ThermalConfig, WheelThermal
from .tires import WHEEL_ORDER, grip_mu, segment_heat_w
from .track import build_main_lap

REFERENCE_INPUT_PATH = REFERENCE_DIR / "reference_input.json"
EXPECTED_PATH = REFERENCE_DIR / "expected_temps.json"
SNAPSHOT_PATH = REFERENCE_DIR / "original_values_snapshot.json"


def compute_expected(doc: dict) -> dict:
    """沿参考输入用精确段积分计算各 Measured 入弯点的四轮预期温度/μ。"""
    cfg = ThermalConfig()
    init = doc.get("initial", {"t_t": P.AMBIENT_TEMP_C, "t_c": P.AMBIENT_TEMP_C})
    wheels = {
        w: WheelThermal(name=w, t_t=float(init["t_t"]), t_c=float(init["t_c"]), cfg=cfg)
        for w in WHEEL_ORDER
    }
    measured = set(doc.get("measured_entries", []))
    pit_id = doc.get("pit_segment_id")
    pit_action = doc.get("default_pit_action", "stay")
    cold_left = int(doc.get("cold_sets_available", P.COLD_SETS_AVAILABLE))
    pace = float(doc.get("controls_default", {}).get("pace", 1.0))

    readings = []
    time_s = 0.0
    pit_events = []

    for seg in doc["segments"]:
        if seg["id"] in measured:
            row = {"corner": seg["id"], "segment_name": seg["name"],
                   "time_s": round(time_s, 3), "wheels": {}}
            for w in WHEEL_ORDER:
                wh = wheels[w]
                mu, f_t, f_c = grip_mu(wh.t_t, wh.t_c)
                row["wheels"][w] = {
                    "t_t": round(wh.t_t, 3),
                    "t_c": round(wh.t_c, 3),
                    "mu": round(mu, 4),
                    "f_tread": round(f_t, 4),
                    "f_core": round(f_c, 4),
                }
            row["mu_min"] = min(v["mu"] for v in row["wheels"].values())
            row["mu_mean"] = round(sum(v["mu"] for v in row["wheels"].values()) / 4, 4)
            readings.append(row)

        duration = float(seg["duration_s"])
        eff_seg = {**seg, "speed": float(seg.get("speed", 0.0)) * pace}
        h_t = cfg.h_tread(eff_seg["speed"])
        for w in WHEEL_ORDER:
            q_t, q_c = segment_heat_w(w, eff_seg)
            wheels[w].advance_exact_segment(duration, q_t, q_c, h_t)
        time_s += duration

        if seg["id"] == pit_id or seg.get("kind") == "pit":
            if pit_action == "swap_cold" and cold_left > 0:
                wheels = {
                    w: WheelThermal(name=w, t_t=P.COLD_SET_TREAD_C,
                                    t_c=P.COLD_SET_CORE_C, cfg=cfg)
                    for w in WHEEL_ORDER
                }
                cold_left -= 1
                pit_events.append({"time_s": round(time_s, 3), "action": "swap_cold",
                                   "cold_sets_left": cold_left})
            else:
                pit_events.append({"time_s": round(time_s, 3), "action": pit_action,
                                   "cold_sets_left": cold_left})

    return {
        "input_version": doc["input_version"],
        "calculator": "tirelab.reference.compute_expected",
        "integrator": "merged-steady-segment-2x2-matrix-exponential",
        "fine_step_reference_dt_s": P.FINE_DT_S,
        "tolerance_c": P.REFERENCE_TOL_C,
        "note": ("预期值由合并稳态段精确积分独立计算；默认界面/断言使用 0.05 s 细分热步，"
                 f"入弯温度允许偏差 {P.REFERENCE_TOL_C:g}°C。"),
        "pit_events": pit_events,
        "readings": readings,
        "final_wheels": {
            w: {"t_t": round(wheels[w].t_t, 3), "t_c": round(wheels[w].t_c, 3)}
            for w in WHEEL_ORDER
        },
    }


def load_reference_input() -> dict:
    return json.loads(REFERENCE_INPUT_PATH.read_text(encoding="utf-8"))


def load_expected() -> dict:
    return json.loads(EXPECTED_PATH.read_text(encoding="utf-8"))


def freeze_reference() -> dict:
    """生成/刷新 reference/ 下的输入、预期值与原值快照。"""
    doc = build_main_lap()
    expected = compute_expected(doc)
    write_json(REFERENCE_INPUT_PATH, doc)
    write_json(EXPECTED_PATH, expected)

    provenance = build_provenance()
    snapshot = {
        "snapshot_kind": "original-values-at-edit",
        "created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "model_version": P.MODEL_VERSION,
        "git": provenance["git"],
        "parameter_ledger": provenance["parameter_ledger"],
        "file_sha256": provenance["file_sha256"],
        "reference_input_sha256": sha256_file(REFERENCE_INPUT_PATH),
        "expected_temps_sha256": sha256_file(EXPECTED_PATH),
        "expected_readings": expected["readings"],
    }
    write_json(SNAPSHOT_PATH, snapshot)
    return {
        "reference_input": str(REFERENCE_INPUT_PATH),
        "expected_temps": str(EXPECTED_PATH),
        "snapshot": str(SNAPSHOT_PATH),
        "n_readings": len(expected["readings"]),
    }
