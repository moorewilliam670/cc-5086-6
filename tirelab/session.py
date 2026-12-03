"""图形界面背后的交互式仿真会话。

一个 Session 对应界面当前加载的一个练习场景：
- 普通场景：一个 Runner 驱动一套轮胎；
- core_compare：两个 Runner 同脚本并行（A 低胎芯储热 / B 高胎芯储热）；
- 每次快照聚合四轮温度、入弯读数、历史曲线、局内目标与车队建议。
"""

from __future__ import annotations

import threading

from . import params as P
from .advisor import advise
from .mission import evaluate_mission
from .runner import Runner
from .scenarios import get_scenario
from .tires import WHEEL_ORDER, grip_mu, tread_window_factor


class Session:
    def __init__(self):
        self.lock = threading.RLock()
        self.scenario = None
        self.runners: list[Runner] = []
        self.active_pack_id: str | None = None
        self._advisor_cache = None

    def load(self, scenario_id: str, controls: dict | None = None) -> dict:
        with self.lock:
            sc = get_scenario(scenario_id)
            self.scenario = sc
            self.runners = []
            if sc.mode == "compare":
                for run_spec in sc.runs:
                    doc = dict(sc.doc)
                    doc["initial"] = dict(run_spec["initial"])
                    doc["pack_id"] = run_spec["pack_id"]
                    doc["pack_title"] = run_spec["pack_title"]
                    runner = Runner(doc, controls=controls or {}, method="fine")
                    self.runners.append(runner)
                self.active_pack_id = sc.runs[0]["pack_id"]
            else:
                runner = Runner(sc.doc, controls=controls or {}, method="fine")
                self.runners.append(runner)
                self.active_pack_id = runner.pack.pack_id
            return self.snapshot()

    @property
    def primary(self) -> Runner:
        return self.runners[0]

    def set_active_pack(self, pack_id: str) -> None:
        with self.lock:
            if any(r.pack.pack_id == pack_id or r.doc.get("pack_id") == pack_id for r in self.runners):
                self.active_pack_id = pack_id

    def play(self) -> None:
        with self.lock:
            for r in self.runners:
                if r.status != "done":
                    r.status = "running"

    def pause(self) -> None:
        with self.lock:
            for r in self.runners:
                if r.status == "running":
                    r.status = "paused"

    def reset(self) -> dict:
        return self.load(self.scenario.id if self.scenario else "main_lap")

    def set_pace(self, pace: float) -> dict:
        with self.lock:
            for r in self.runners:
                r.set_pace(pace)
            return self.snapshot()

    def add_cooling(self, seconds: float) -> dict:
        with self.lock:
            where = []
            for r in self.runners:
                where.append(r.add_cooling(seconds))
            return self.snapshot()

    def decide_pit(self, action: str) -> dict:
        with self.lock:
            for r in self.runners:
                r.decide_pit(action)
            return self.snapshot()

    def advance(self, seconds: float) -> dict:
        """推进所有并行 Runner（界面定时器调用）。"""
        with self.lock:
            for r in self.runners:
                if r.status in ("running", "ready"):
                    r.advance(seconds)
                    if r.status == "done":
                        r.status = "done"
            return self.snapshot()

    # ------------------------------------------------------------ 聚合快照
    def snapshot(self) -> dict:
        with self.lock:
            if self.scenario is None:
                return {"loaded": False}
            sc = self.scenario
            runner_snaps = [r.snapshot() for r in self.runners]
            primary = self.primary
            duration = max(s["duration_s"] for s in runner_snaps)
            time_s = max(r.time_s for r in self.runners)
            all_done = all(r.status == "done" for r in self.runners)
            any_running = any(r.status == "running" for r in self.runners)
            status = "done" if all_done else ("running" if any_running else "ready/paused")

            packs = []
            for r, snap in zip(self.runners, runner_snaps):
                packs.append({
                    "pack_id": r.doc.get("pack_id", r.pack.pack_id),
                    "title": r.doc.get("pack_title", r.pack.title),
                    "snapshot": snap["pack"],
                    "readings": snap["readings"],
                    "history": snap["history"],
                    "events": snap["events"],
                    "cold_sets_left": snap["cold_sets_left"],
                    "pit_action_taken": snap["pit_action_taken"],
                    "current_segment": snap["current_segment"],
                    "segment_index": snap["segment_index"],
                    "segment_count": snap["segment_count"],
                    "time_s": snap["time_s"],
                })

            mission = None
            if sc.mission:
                completion = min(1.0, time_s / max(1e-9, duration))
                mission = evaluate_mission(primary.readings, completion,
                                           "done" if all_done else "running")

            advisor_view = self._advisor_view()
            compare_view = self._compare_view() if sc.mode == "compare" else None

            telemetry = sc.doc.get("out_corner_telemetry")
            slip_check = self._slip_check_view(telemetry) if telemetry else None

            track_segments = [
                {"id": s["id"], "name": s["name"], "kind": s["kind"],
                 "duration_s": float(s["duration_s"]),
                 "corner_key": s.get("corner_key", "")}
                for s in self.primary.segments
            ]

            return {
                "loaded": True,
                "scenario": {
                    "id": sc.id, "title": sc.title, "tagline": sc.tagline,
                    "mode": sc.mode, "mission": sc.mission, "features": sc.features,
                    "description": sc.doc.get("description", ""),
                },
                "status": status,
                "time_s": round(time_s, 2),
                "duration_s": round(duration, 2),
                "track_segments": track_segments,
                "controls": primary.controls,
                "active_pack_id": self.active_pack_id,
                "packs": packs,
                "mission": mission,
                "advisor": advisor_view,
                "compare": compare_view,
                "slip_check": slip_check,
                "cold_sets_available": int(sc.doc.get("cold_sets_available", P.COLD_SETS_AVAILABLE)),
            }

    def _advisor_view(self) -> dict | None:
        sc = self.scenario
        if sc.id in ("heat_stop",):
            return None
        views = []
        for r in self.runners:
            remaining = r.segments[r.idx:] if r.idx < len(r.segments) else []
            if not remaining:
                remaining = r.segments[-2:]
            try:
                adv = advise(
                    r.pack.snapshot(),
                    remaining,
                    cold_sets_left=r.cold_sets_left,
                    controls=r.controls,
                    history_label=r.doc.get("pack_title", sc.title),
                )
                views.append({"pack_id": r.doc.get("pack_id", r.pack.pack_id),
                              "pack_title": r.doc.get("pack_title", r.pack.title),
                              "advice": adv})
            except Exception as exc:  # 界面不应因建议计算中断
                views.append({"pack_id": r.doc.get("pack_id", r.pack.pack_id),
                              "pack_title": r.doc.get("pack_title", r.pack.title),
                              "error": str(exc)})
        if len(views) == 1:
            return views[0]["advice"]
        return {"packs": views}

    def _compare_view(self) -> dict:
        from .checks import _adiabatic_upper_bound
        rows = []
        for r in self.runners:
            readings = {rd["corner"]: rd for rd in r.readings}
            start = readings.get("CC_A")
            mid = readings.get("CC_B")
            decay = None
            if start and mid:
                decay = round(start["mu_min"] - mid["mu_min"], 4)
            initial = r.doc["initial"]
            ub_entry = _adiabatic_upper_bound(initial, r.segments[:1])
            ub_end = _adiabatic_upper_bound(initial, r.segments)
            ub_mu_min_end = min(grip_mu(ub_end[w]["t_t"], ub_end[w]["t_c"])[0]
                                for w in WHEEL_ORDER)
            rows.append({
                "pack_id": r.doc["pack_id"],
                "pack_title": r.doc["pack_title"],
                "initial": initial,
                "start_mu_min": start["mu_min"] if start else None,
                "mid_mu_min": mid["mu_min"] if mid else None,
                "mu_decay_through_corner": decay,
                "mid_t_tread": {w: mid["wheels"][w]["t_t"] for w in WHEEL_ORDER} if mid else None,
                "mid_t_core": {w: mid["wheels"][w]["t_c"] for w in WHEEL_ORDER} if mid else None,
                "ub_cc_b_entry_max_tt": round(max(ub_entry[w]["t_t"] for w in WHEEL_ORDER), 1),
                "ub_cc_b_entry_max_tc": round(max(ub_entry[w]["t_c"] for w in WHEEL_ORDER), 1),
                "ub_end_max_tt": round(max(ub_end[w]["t_t"] for w in WHEEL_ORDER), 1),
                "ub_end_max_tc": round(max(ub_end[w]["t_c"] for w in WHEEL_ORDER), 1),
                "ub_end_mu_min": round(ub_mu_min_end, 4),
                "final": r.pack.snapshot(),
            })
        # 轮胎排序：入弯最低 μ 越高（抓地衰减越小）排名越靠前
        ranking = sorted(rows, key=lambda x: -(x["mid_mu_min"] if x["mid_mu_min"] is not None else -9))
        for i, row in enumerate(ranking, 1):
            row["rank"] = i
        return {"rows": rows, "ranking_order": [r["pack_id"] for r in ranking],
                "best_pack_id": ranking[0]["pack_id"] if ranking else None}

    def _slip_check_view(self, telemetry: dict) -> dict | None:
        """出站初弯滑移：双节点预测 vs 表面单值预测，对照参考遥测。"""
        r = self.primary
        target = telemetry["corner"]
        reading = next((rd for rd in r.readings if rd["corner"] == target), None)
        if reading is None:
            return {"telemetry": telemetry, "ready": False,
                    "message": "车辆尚未到达出站初弯，到达后显示滑移判模结果"}
        from .tires import tread_window_factor
        mu2 = reading["mu_mean"]
        slip_two = P.SLIP_CAL_REF * P.MU_REF / mu2
        mu_surface = sum(P.MU_REF * tread_window_factor(v["t_t"])
                         for v in reading["wheels"].values()) / 4
        slip_surface = P.SLIP_CAL_REF * P.MU_REF / mu_surface
        obs = float(telemetry["slip_observed"])
        return {
            "ready": True,
            "telemetry": telemetry,
            "observed_slip": obs,
            "two_node": {"mu_mean": round(mu2, 4), "slip": round(slip_two, 4),
                         "error": round(abs(slip_two - obs), 4)},
            "surface_only": {"mu_mean": round(mu_surface, 4), "slip": round(slip_surface, 4),
                             "error": round(abs(slip_surface - obs), 4)},
            "two_node_passes": abs(slip_two - obs) <= P.SLIP_OBS_TOL,
            "surface_is_worse": abs(slip_surface - obs) > abs(slip_two - obs) + 0.005,
            "reading": reading,
        }


# 全局单会话（本地单机图形入口）
SESSION = Session()
