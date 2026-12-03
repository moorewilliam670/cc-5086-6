"""仿真执行器：把参考输入赛段脚本驱动为逐时间步的轮胎热状态序列。

图形界面会话（session.py）与断言套件（checks.py）共用本执行器，
保证“界面看到的结果”和“断言实际输出”来自同一条代码路径。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

from . import params as P
from .tires import WHEEL_ORDER, Pack, segment_heat_w
from .thermal import ThermalConfig


@dataclass
class Runner:
    """单套轮胎沿一份赛段脚本运行的有状态执行器。"""

    doc: dict
    controls: dict = field(default_factory=dict)
    method: str = "fine"                 # "fine" | "exact"
    pack: Pack | None = None
    sample_dt_s: float = 1.0

    def __post_init__(self):
        self.controls = {**self.doc.get("controls_default", {}), **(self.controls or {})}
        self.segments: list[dict] = copy.deepcopy(self.doc["segments"])
        init = self.doc.get("initial", {"t_t": P.AMBIENT_TEMP_C, "t_c": P.AMBIENT_TEMP_C})
        if self.pack is None:
            self.pack = Pack.create(
                pack_id=self.doc.get("pack_id", "main"),
                title=self.doc.get("pack_title", self.doc.get("title", "主车轮胎")),
                t_t=float(init["t_t"]), t_c=float(init["t_c"]),
                c_t=self.doc.get("c_t"), c_c=self.doc.get("c_c"),
            )
        self.idx = 0
        self.time_s = 0.0
        self.seg_time_s = 0.0
        self.status = "ready"            # ready | running | paused | done
        self.readings: list[dict] = []
        self.history: list[dict] = []
        self.events: list[dict] = []
        self.cold_sets_left = int(self.doc.get("cold_sets_available", P.COLD_SETS_AVAILABLE))
        self.pit_action_taken: str | None = None
        self._next_sample = 0.0
        self._record_sample(force=True)
        self._enter_segment()

    # ------------------------------------------------------------ 控制操作
    def set_pace(self, pace: float) -> None:
        self.controls["pace"] = max(0.7, min(1.3, float(pace)))

    def add_cooling(self, seconds: float) -> str:
        """向当前/下一个冷却赛段追加冷却时间（玩家“驶入冷却区”操作）。"""
        seconds = max(1.0, min(120.0, float(seconds)))
        target = None
        if 0 <= self.idx < len(self.segments) and self.segments[self.idx].get("kind") == "cooling":
            target = self.segments[self.idx]
        else:
            for j in range(self.idx, len(self.segments)):
                if self.segments[j].get("kind") == "cooling":
                    target = self.segments[j]
                    break
        if target is not None:
            target["duration_s"] = float(target["duration_s"]) + seconds
            where = target["id"]
        else:
            extra = {
                "id": f"COOL_EXTRA_{len(self.segments)}",
                "name": "玩家驶入冷却区（延长通风）",
                "kind": "cooling", "duration_s": seconds, "speed": 32.0,
                "slip": 0.0, "lat_g": 0.0, "dir": 0, "accel_g": 0.0,
                "note": "由界面操作插入",
            }
            pos = min(self.idx + 1, len(self.segments))
            self.segments.insert(pos, extra)
            where = extra["id"]
        self._event(f"冷却操作：{where} 追加 {seconds:.0f} s 通风冷却")
        return where

    def decide_pit(self, action: str) -> None:
        """停站决策：``swap_cold`` 使用唯一冷胎，``stay`` 保留当前胎。"""
        if action not in ("swap_cold", "stay"):
            raise ValueError(f"未知停站动作: {action}")
        self.controls["pit_action"] = action
        self._event(f"车队停站决策：{'更换唯一一套冷胎' if action == 'swap_cold' else '保留当前轮胎、推迟换胎'}")

    # ------------------------------------------------------------ 事件/采样
    def _event(self, text: str, level: str = "info") -> None:
        self.events.append({"time_s": round(self.time_s, 2), "level": level, "text": text})

    def _enter_segment(self) -> None:
        if self.idx >= len(self.segments):
            return
        seg = self.segments[self.idx]
        self._event(f"进入赛段 {seg['id']} · {seg['name']}（{seg['duration_s']:g} s）")
        measured = self.doc.get("measured_entries", [])
        if seg["id"] in measured:
            reading = self.pack.entry_reading(seg["id"], self.time_s)
            reading["segment_name"] = seg["name"]
            self.readings.append(reading)
            self._event(
                f"入弯测温 {seg['id']}：" + " / ".join(
                    f"{w} 胎面{v['t_t']:.0f}°C 胎芯{v['t_c']:.0f}°C μ{v['mu']:.2f}"
                    for w, v in reading["wheels"].items()
                ),
                level="measure",
            )

    def _record_sample(self, force: bool = False) -> None:
        if not force and self.time_s + 1e-9 < self._next_sample:
            return
        snap = self.pack.snapshot()
        self.history.append({
            "t": round(self.time_s, 2),
            "mu_mean": snap["mu_mean"],
            "t_t_mean": snap["t_t_mean"],
            "t_c_mean": snap["t_c_mean"],
            "wheels": {
                w: {
                    "tt": round(self.pack.wheels[w].t_t, 2),
                    "tc": round(self.pack.wheels[w].t_c, 2),
                    "mu": round(grip_mu_safe(self.pack.wheels[w].t_t, self.pack.wheels[w].t_c), 3),
                }
                for w in WHEEL_ORDER
            },
        })
        self._next_sample = self.time_s + self.sample_dt_s

    # ------------------------------------------------------------ 推进
    def advance(self, seconds: float) -> None:
        """推进仿真 ``seconds`` 秒（可在任意位置停下）。"""
        if self.status == "done":
            return
        self.status = "running"
        budget = max(0.0, float(seconds))
        pace = float(self.controls.get("pace", 1.0))
        cfg = ThermalConfig()

        while budget > 1e-12 and self.idx < len(self.segments):
            seg = self.segments[self.idx]
            seg_remaining = float(seg["duration_s"]) - self.seg_time_s
            if seg_remaining <= 1e-9:
                self._finish_segment(seg)
                continue

            step = min(budget, seg_remaining)
            if self.method == "fine":
                step = min(step, P.FINE_DT_S)
            eff_seg = {**seg, "speed": float(seg.get("speed", 0.0)) * pace}
            h_t = cfg.h_tread(eff_seg["speed"])
            heats = {w: segment_heat_w(w, eff_seg) for w in WHEEL_ORDER}
            for w in WHEEL_ORDER:
                q_t, q_c = heats[w]
                wh = self.pack.wheels[w]
                if self.method == "exact":
                    wh.advance_exact_segment(step, q_t, q_c, h_t)
                else:
                    wh.advance_fine(step, q_t, q_c, h_t)

            self.time_s += step
            self.seg_time_s += step
            budget -= step
            self._record_sample()

            if self.seg_time_s >= float(seg["duration_s"]) - 1e-9:
                self._finish_segment(seg)

        if self.idx >= len(self.segments):
            self.status = "done"
            self._record_sample(force=True)
            self._event("测试圈脚本结束")

    def run_to_end(self) -> "Runner":
        self.advance(1e9)
        return self

    def _finish_segment(self, seg: dict) -> None:
        # 停站段结束：执行车队决策（唯一冷胎只换一次）
        pit_id = self.doc.get("pit_segment_id")
        if seg["id"] == pit_id or seg.get("kind") == "pit":
            action = self.controls.get("pit_action", self.doc.get("default_pit_action", "stay"))
            if action == "swap_cold":
                if self.cold_sets_left > 0:
                    self.pack = self.pack.replace_with_cold_set(pack_id=f"{self.pack.pack_id}-cold")
                    self.cold_sets_left -= 1
                    self.pit_action_taken = "swap_cold"
                    self._event(
                        f"停站完成：换上唯一一套冷胎（剩余冷胎套数 {self.cold_sets_left}），"
                        f"新胎四轮胎面 {P.COLD_SET_TREAD_C:g}°C / 胎芯 {P.COLD_SET_CORE_C:g}°C",
                        level="pit",
                    )
                else:
                    self.pit_action_taken = "swap_denied"
                    self._event("冷胎库存为 0：无法再次换胎，只能保留现有轮胎", level="warn")
            else:
                self.pit_action_taken = "stay"
                self._event("停站完成：不换胎，保留当前轮胎历史", level="pit")
        self.idx += 1
        self.seg_time_s = 0.0
        self._enter_segment()

    # ------------------------------------------------------------ 结果
    def snapshot(self) -> dict:
        seg = self.segments[self.idx] if self.idx < len(self.segments) else None
        return {
            "status": self.status,
            "method": self.method,
            "time_s": round(self.time_s, 2),
            "duration_s": round(sum(float(s["duration_s"]) for s in self.segments), 2),
            "segment_index": self.idx,
            "segment_count": len(self.segments),
            "current_segment": None if seg is None else {
                "id": seg["id"], "name": seg["name"], "kind": seg["kind"],
                "duration_s": seg["duration_s"],
                "progress": round(min(1.0, self.seg_time_s / max(1e-9, seg["duration_s"])), 3),
                "note": seg.get("note", ""),
            },
            "controls": dict(self.controls),
            "cold_sets_left": self.cold_sets_left,
            "pit_action_taken": self.pit_action_taken,
            "pack": self.pack.snapshot(),
            "readings": self.readings,
            "history": _downsample(self.history, 600),
            "events": self.events[-80:],
        }


def _downsample(series: list[dict], max_points: int) -> list[dict]:
    if len(series) <= max_points:
        return series
    step = len(series) / max_points
    return [series[min(len(series) - 1, int(i * step))] for i in range(max_points)]


def grip_mu_safe(t_t: float, t_c: float) -> float:
    from .tires import grip_mu
    return grip_mu(t_t, t_c)[0]


def execute_doc(doc: dict, controls: dict | None = None, method: str = "fine",
                initial: dict | None = None) -> dict:
    """一次性跑完整份脚本，返回断言/报告所需的完整结果。"""
    d = copy.deepcopy(doc)
    if initial is not None:
        d["initial"] = initial
    runner = Runner(d, controls=controls or {}, method=method)
    runner.run_to_end()
    snap = runner.snapshot()
    residual_max = 0.0
    for w in WHEEL_ORDER:
        residual_max = max(residual_max, abs(runner.pack.wheels[w].energy_residual_j()))
    return {
        "doc": d,
        "runner": runner,
        "snapshot": snap,
        "readings": runner.readings,
        "history": runner.history,
        "events": runner.events,
        "final_pack": runner.pack.snapshot(),
        "cold_sets_left": runner.cold_sets_left,
        "pit_action_taken": runner.pit_action_taken,
        "energy_residual_max_j": residual_max,
        "time_s": runner.time_s,
    }
