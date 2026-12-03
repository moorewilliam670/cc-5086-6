"""后台车队分档热模型：粗档预算 + 锚点高精度复算 + 误差包络驱动的强制精算。

设计目标（任务规格）：
- 背景车默认跑粗档（``FLEET_COARSE_DT_S`` 大步长显式 Euler），只对每段最热轮与
  最冷轮两个锚点保留 ``FINE_DT_S`` 高精度复算，锚点同时界定粗档实际误差与节省的开销；
- 永久磨耗只在胎面越过 ``WEAR_TREAD_THRESHOLD_C`` 后累计，且只增不减（玩家视角
  胎面不可能凭空恢复）；
- 粗档温度区间（点估计 ± 误差包络）跨越磨耗阈值/温窗边界时，结算前必须细算这一轮；
  细算预算耗尽而无法确认时，把该轮磨耗记为“未决”而不是直接结算；
- 冷胎突然驶过高滑移段（温窗跨越的强制精算）按首次超限轮核对误差与收益。

分档层只在本模块内叠加磨耗惩罚，不改动 :mod:`tirelab.tires` 中玩家主模型的温窗锚点。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from . import params as P
from .thermal import ThermalConfig, WheelThermal
from .tires import WHEEL_ORDER, grip_mu, segment_heat_w


# ---------------------------------------------------------------- 磨耗记账

def wear_increment_c(c_series: list[float], dt_s: float,
                     threshold_c: float = P.WEAR_TREAD_THRESHOLD_C) -> float:
    """按胎面温度序列积分永久磨耗量（只计超阈值部分，磨耗一旦累计即不可逆）。

    细档（小步长）用左矩形；粗档（大步长）用梯形，避免“整步跨阈值但步前点在
    阈值下方”的分辨率盲区，梯形对单调升温段是保守上界。
    """
    if dt_s > P.FINE_DT_S + 1e-12:
        total = 0.0
        for t0, t1 in zip(c_series, c_series[1:]):
            excess = 0.5 * (max(0.0, t0 - threshold_c)
                            + max(0.0, t1 - threshold_c))
            total += P.WEAR_RATE_PER_K_S * excess * dt_s
        return total
    total = 0.0
    for t_t in c_series[:-1]:
        excess = t_t - threshold_c
        if excess > 0.0:
            total += P.WEAR_RATE_PER_K_S * excess * dt_s
    return total


def wear_grip_factor(wear: float) -> float:
    """磨耗对 μ 的乘性惩罚因子（只降不升，下界 0.6 防止数值塌缩）。"""
    return max(0.6, 1.0 - P.WEAR_GRIP_PENALTY * wear)


@dataclass
class PendingWear:
    """预算耗尽、阈值跨越无法确认时保留的未决磨耗。"""

    segment_id: str
    wheel: str
    coarse_peak_tt: float          # 粗档点估计的段内峰值
    envelope_c: float              # 当时误差包络（半宽）
    provisional_wear: float        # 按粗点子步估出的临时磨耗（结算前不并入确认值）
    reason: str

    def as_dict(self) -> dict:
        return {
            "segment_id": self.segment_id, "wheel": self.wheel,
            "coarse_peak_tt": round(self.coarse_peak_tt, 3),
            "envelope_c": round(self.envelope_c, 3),
            "uncertain_interval_c": [
                round(self.coarse_peak_tt - self.envelope_c, 3),
                round(self.coarse_peak_tt + self.envelope_c, 3)],
            "provisional_wear": round(self.provisional_wear, 6),
            "reason": self.reason,
        }


@dataclass
class FleetWheel:
    """背景车单轮：粗档热状态 + 误差包络 + 永久磨耗账。"""

    name: str
    cfg: ThermalConfig
    coarse: WheelThermal
    envelope_c: float = 0.0        # 粗档点估计相对真值的保守误差半宽 [°C]
    wear: float = 0.0              # 已确认永久磨耗（只增不减）
    pending: list[PendingWear] = field(default_factory=list)
    fine_steps_used: int = 0
    escalations: int = 0           # 被误差包络强制升级为精算的次数

    def t_t(self) -> float:
        return self.coarse.t_t

    def t_c(self) -> float:
        return self.coarse.t_c

    def interval(self) -> tuple[float, float]:
        return self.t_t() - self.envelope_c, self.t_t() + self.envelope_c

    def grip_mu(self) -> tuple[float, float, float]:
        mu, f_t, f_c = grip_mu(self.t_t(), self.t_c())
        return mu * wear_grip_factor(self.wear), f_t, f_c

    def series_from(self, t_t0: float, t_c0: float, duration: float,
                    q_t: float, q_c: float, h_t: float,
                    dt: float = P.FINE_DT_S) -> tuple[list[float], float]:
        """从给定段前状态独立跑一段，返回（逐步胎面温度序列，末态胎芯）。"""
        probe = WheelThermal(self.name, t_t0, t_c0, self.cfg)
        series = [probe.t_t]
        remaining = duration
        while remaining > 1e-12:
            step = min(dt, remaining)
            probe.advance_fine(step, q_t, q_c, h_t)
            series.append(probe.t_t)
            remaining -= step
        return series, probe.t_c

    def adopt_fine(self, t_t0: float, t_c0: float, duration: float,
                   q_t: float, q_c: float, h_t: float,
                   settle_wear: bool) -> dict:
        """从段前状态细算本段并以细档结果为准（粗档对齐、包络清零）。"""
        series, end_t_c = self.series_from(
            t_t0, t_c0, duration, q_t, q_c, h_t)
        steps = len(series) - 1
        wear_added = wear_increment_c(series, P.FINE_DT_S) if settle_wear else 0.0
        self.wear += wear_added
        self.coarse.t_t, self.coarse.t_c = series[-1], end_t_c
        self.coarse.reset_energy_baseline()
        self.envelope_c = 0.0
        self.fine_steps_used += steps
        self.escalations += 1
        return {"steps": steps, "wear_added": wear_added,
                "fine_peak_tt": max(series), "series": series}


@dataclass
class BackgroundCar:
    """一辆背景车：四轮分档热状态与逐段审计记录。"""

    car_id: str
    title: str
    wheels: dict[str, FleetWheel]
    audit: list[dict] = field(default_factory=list)

    def wheel(self, name: str) -> FleetWheel:
        return self.wheels[name]

    def confirmed_wear(self) -> float:
        return sum(self.wheels[w].wear for w in WHEEL_ORDER)

    def pending_wear(self) -> list[PendingWear]:
        out: list[PendingWear] = []
        for w in WHEEL_ORDER:
            out.extend(self.wheels[w].pending)
        return out

    def entry_reading(self, corner_id: str, time_s: float) -> dict:
        wheels = {}
        for w in WHEEL_ORDER:
            fw = self.wheels[w]
            mu, _, _ = fw.grip_mu()
            wheels[w] = {
                "t_t": round(fw.t_t(), 3), "t_c": round(fw.t_c(), 3),
                "envelope_c": round(fw.envelope_c, 3),
                "mu": round(mu, 4), "wear": round(fw.wear, 6),
                "pending_count": len(fw.pending),
            }
        return {"corner": corner_id, "time_s": round(time_s, 3),
                "car_id": self.car_id, "wheels": wheels,
                "wear_total": round(self.confirmed_wear(), 6)}


class BackgroundFleet:
    """整个后台车队沿一份赛段脚本做分档热积分。"""

    def __init__(self, cars: list[BackgroundCar],
                 fine_budget_steps: int = P.FLEET_FINE_BUDGET_STEPS,
                 measured_entries: list[str] | None = None,
                 cfg: ThermalConfig | None = None):
        self.cars = cars
        self.fine_budget_steps = int(fine_budget_steps)
        self.fine_budget_left = int(fine_budget_steps)
        self.measured_entries = set(measured_entries or [])
        self.cfg = cfg or ThermalConfig()
        self.time_s = 0.0
        self.readings: dict[str, list[dict]] = {c.car_id: [] for c in cars}
        self.coarse_steps = 0
        self.fine_steps = 0
        self.anchor_events: list[dict] = []
        self.escalation_events: list[dict] = []
        self.pending_events: list[dict] = []
        self.window_cross_events: list[dict] = []
        self._segments_used: list[dict] = []

    # -------------------------------------------------------------- 构造
    @classmethod
    def merge(cls, fleets: list["BackgroundFleet"],
              segments_used: list[dict]) -> "BackgroundFleet":
        """合并多个独立跑完的车队为一个报告视图（不重新积分）。"""
        cars = [c for f in fleets for c in f.cars]
        budget = sum(f.fine_budget_steps for f in fleets)
        merged = cls(cars, fine_budget_steps=budget)
        merged.fine_budget_left = sum(f.fine_budget_left for f in fleets)
        merged.coarse_steps = sum(f.coarse_steps for f in fleets)
        merged.fine_steps = sum(f.fine_steps for f in fleets)
        merged.anchor_events = [e for f in fleets for e in f.anchor_events]
        merged.escalation_events = [e for f in fleets for e in f.escalation_events]
        merged.pending_events = [e for f in fleets for e in f.pending_events]
        merged.window_cross_events = [e for f in fleets
                                      for e in f.window_cross_events]
        merged.readings = {c.car_id: [] for c in cars}
        for f in fleets:
            for cid, rows in f.readings.items():
                merged.readings.setdefault(cid, []).extend(rows)
        merged._segments_used = segments_used
        merged.time_s = sum(f.time_s for f in fleets)
        return merged

    @classmethod
    def from_uniform_states(cls, car_states: list[tuple[str, str, dict[str, tuple[float, float]]]],
                            fine_budget_steps: int = P.FLEET_FINE_BUDGET_STEPS,
                            measured_entries: list[str] | None = None) -> "BackgroundFleet":
        """``car_states``：[(car_id, title, {wheel: (t_t, t_c)})]。"""
        cfg = ThermalConfig()
        cars: list[BackgroundCar] = []
        for car_id, title, states in car_states:
            wheels = {}
            for w in WHEEL_ORDER:
                t_t, t_c = states[w]
                wheels[w] = FleetWheel(
                    name=w, cfg=cfg,
                    coarse=WheelThermal(name=w, t_t=t_t, t_c=t_c, cfg=cfg))
            cars.append(BackgroundCar(car_id=car_id, title=title, wheels=wheels))
        return cls(cars, fine_budget_steps=fine_budget_steps,
                   measured_entries=measured_entries, cfg=cfg)

    # -------------------------------------------------------------- 运行
    def run(self, segments: list[dict]) -> "BackgroundFleet":
        self._segments_used = list(segments)
        for seg in segments:
            self._advance_segment(seg)
        return self

    def _advance_segment(self, seg: dict) -> None:
        duration = float(seg["duration_s"])
        speed = float(seg.get("speed", 0.0))
        h_t = self.cfg.h_tread(speed)
        heats = {c.car_id: {w: segment_heat_w(w, seg) for w in WHEEL_ORDER}
                 for c in self.cars}

        # 段前快照：所有细算都从同一基准重跑，粗档与细算的差异可逐位核对
        pre = {c.car_id: {w: (c.wheel(w).t_t(), c.wheel(w).t_c())
                          for w in WHEEL_ORDER} for c in self.cars}

        # 1) 全部车轮先跑粗档，记录段内粗档峰值
        coarse_peaks: dict[str, dict[str, float]] = {}
        coarse_ends: dict[str, dict[str, tuple[float, float]]] = {}
        for car in self.cars:
            coarse_peaks[car.car_id] = {}
            coarse_ends[car.car_id] = {}
            for w in WHEEL_ORDER:
                fw = car.wheel(w)
                q_t, q_c = heats[car.car_id][w]
                peak, n_sub = self._coarse_advance(fw, duration, q_t, q_c, h_t)
                coarse_peaks[car.car_id][w] = peak
                coarse_ends[car.car_id][w] = (fw.t_t(), fw.t_c())
                self.coarse_steps += n_sub

        # 2) 每段最热轮/最冷轮锚点：高精度复算，界定粗档误差与节省
        anchors = self._select_anchors()
        anchor_set = {(cid, w) for cid, w, _ in anchors}
        anchor_diffs: dict[str, list[float]] = {c.car_id: [] for c in self.cars}
        anchor_series: dict[tuple[str, str], list[float]] = {}
        for car_id, w, kind in anchors:
            car = self._car(car_id)
            fw = car.wheel(w)
            t_t0, t_c0 = pre[car_id][w]
            coarse_tt = coarse_ends[car_id][w][0]
            q_t, q_c = heats[car_id][w]
            steps = self._fine_steps_needed(duration)
            if self.fine_budget_left >= steps:
                self.fine_budget_left -= steps
                rec = fw.adopt_fine(t_t0, t_c0, duration, q_t, q_c, h_t,
                                    settle_wear=False)
                self.fine_steps += rec["steps"]
                diff = abs(fw.t_t() - coarse_tt)
                anchor_diffs[car_id].append(diff)
                anchor_series[(car_id, w)] = rec["series"]
                self.anchor_events.append({
                    "segment_id": seg["id"], "car_id": car_id, "wheel": w,
                    "kind": kind, "coarse_tt": round(coarse_tt, 3),
                    "fine_tt": round(fw.t_t(), 3),
                    "diff_c": round(diff, 4), "steps": rec["steps"]})
            else:
                # 预算连锚点都不够：保留粗档结果，误差只能走保守包络
                fw.coarse.t_t, fw.coarse.t_c = coarse_ends[car_id][w]
                fw.coarse.reset_energy_baseline()

        # 3) 非锚点轮更新误差包络：有同车锚点借标则取实测偏差，否则加保守地板
        for car in self.cars:
            growth = (max(anchor_diffs[car.car_id]) if anchor_diffs[car.car_id]
                      else P.FLEET_ENVELOPE_FLOOR_C)
            for w in WHEEL_ORDER:
                if (car.car_id, w) not in anchor_set:
                    car.wheel(w).envelope_c += growth + P.FLEET_ENVELOPE_FLOOR_C

        # 4) 误差包络跨越磨耗阈值 / 冷胎温窗跨越 → 结算前强制精算
        for car in self.cars:
            for w in WHEEL_ORDER:
                fw = car.wheel(w)
                q_t, q_c = heats[car.car_id][w]
                if (car.car_id, w) in anchor_set:
                    # 锚点已细算：若细档峰值确越阈值，按细档轨迹补结磨耗
                    series = anchor_series.get((car.car_id, w))
                    if series is not None and max(series) >= P.WEAR_TREAD_THRESHOLD_C:
                        added = wear_increment_c(series, P.FINE_DT_S)
                        fw.wear += added
                        self.escalation_events.append({
                            "segment_id": seg["id"], "car_id": car.car_id,
                            "wheel": w, "reason": "anchor_wear_settled",
                            "fine_peak_tt": round(max(series), 3),
                            "wear_added": round(added, 6),
                            "steps": len(series) - 1})
                    continue
                t_t0, t_c0 = pre[car.car_id][w]
                lo, hi = fw.interval()
                peak = coarse_peaks[car.car_id][w]
                # 区间（段前任一点估计 ± 包络，峰值约束上界）跨越阈值即须精算
                wear_straddle = (lo < P.WEAR_TREAD_THRESHOLD_C
                                 and max(hi, peak) >= P.WEAR_TREAD_THRESHOLD_C)
                # 温窗跨越按段内粗档峰值 ± 包络判断（冷胎可能段内越窗、段末回落）
                window_straddle = (
                    float(seg.get("slip", 0.0)) >= P.FLEET_HIGH_SLIP
                    and lo < P.FLEET_WINDOW_COLD_C
                    and peak + fw.envelope_c >= P.FLEET_WINDOW_COLD_C
                )
                if wear_straddle or window_straddle:
                    reason = ("wear_threshold" if wear_straddle
                              else "cold_window_high_slip")
                    self._escalate_or_pending(car, fw, seg, duration,
                                              t_t0, t_c0, q_t, q_c, h_t,
                                              peak, reason)
                elif peak - fw.envelope_c >= P.WEAR_TREAD_THRESHOLD_C:
                    # 区间下界已确认在阈值上方：不会跨越，按粗档子步保守结算磨耗
                    coarse_series = fw.series_from(
                        t_t0, t_c0, duration, q_t, q_c, h_t,
                        dt=P.FLEET_COARSE_DT_S)[0]
                    added = wear_increment_c(coarse_series, P.FLEET_COARSE_DT_S)
                    fw.wear += added
                    self.escalation_events.append({
                        "segment_id": seg["id"], "car_id": car.car_id,
                        "wheel": w, "reason": "confirmed_above_coarse_settled",
                        "coarse_peak_tt": round(peak, 3),
                        "envelope_c": round(fw.envelope_c, 3),
                        "wear_added": round(added, 6), "steps": 0})

        # 5) 入弯测温点
        if seg["id"] in self.measured_entries:
            for car in self.cars:
                self.readings[car.car_id].append(
                    car.entry_reading(seg["id"], self.time_s))
        self.time_s += duration

    # -------------------------------------------------------------- 内部
    def _coarse_advance(self, fw: FleetWheel, duration: float,
                        q_t: float, q_c: float, h_t: float) -> tuple[float, int]:
        peak = fw.t_t()
        remaining = duration
        n = 0
        while remaining > 1e-12:
            step = min(P.FLEET_COARSE_DT_S, remaining)
            fw.coarse.advance_fine(step, q_t, q_c, h_t)
            peak = max(peak, fw.coarse.t_t)
            remaining -= step
            n += 1
        return peak, n

    def _select_anchors(self) -> list[tuple[str, str, str]]:
        """全车队按段前胎面温度选最热/最冷两个锚点（同一轮则顺延次冷）。"""
        entries = [(c.car_id, w, c.wheel(w).t_t()) for c in self.cars
                   for w in WHEEL_ORDER]
        hottest = max(entries, key=lambda x: x[2])
        coldest = min(entries, key=lambda x: x[2])
        anchors = [(hottest[0], hottest[1], "hottest")]
        if (coldest[0], coldest[1]) != (hottest[0], hottest[1]):
            anchors.append((coldest[0], coldest[1], "coldest"))
        else:
            rest = [e for e in entries if (e[0], e[1]) != (hottest[0], hottest[1])]
            if rest:
                nxt = min(rest, key=lambda x: x[2])
                anchors.append((nxt[0], nxt[1], "coldest"))
        return anchors[: P.FLEET_ANCHOR_COUNT]

    def _fine_steps_needed(self, duration: float) -> int:
        return max(1, math.ceil(duration / P.FINE_DT_S - 1e-9))

    def _escalate_or_pending(self, car: BackgroundCar, fw: FleetWheel, seg: dict,
                             duration: float, t_t0: float, t_c0: float,
                             q_t: float, q_c: float, h_t: float,
                             coarse_peak: float, reason: str) -> None:
        steps = self._fine_steps_needed(duration)
        coarse_series = fw.series_from(
            t_t0, t_c0, duration, q_t, q_c, h_t,
            dt=P.FLEET_COARSE_DT_S)[0]
        provisional = wear_increment_c(coarse_series, P.FLEET_COARSE_DT_S)
        envelope_before = fw.envelope_c
        if self.fine_budget_left >= steps:
            self.fine_budget_left -= steps
            rec = fw.adopt_fine(t_t0, t_c0, duration, q_t, q_c, h_t,
                                settle_wear=True)
            self.fine_steps += rec["steps"]
            event = {"segment_id": seg["id"], "car_id": car.car_id,
                     "wheel": fw.name, "reason": reason,
                     "coarse_peak_tt": round(coarse_peak, 3),
                     "envelope_before_c": round(envelope_before, 3),
                     "fine_peak_tt": round(rec["fine_peak_tt"], 3),
                     "wear_added": round(rec["wear_added"], 6),
                     "steps": rec["steps"]}
            self.escalation_events.append(event)
            if reason == "cold_window_high_slip":
                self.window_cross_events.append(event)
            car.audit.append(event)
        else:
            pending = PendingWear(
                segment_id=seg["id"], wheel=fw.name,
                coarse_peak_tt=coarse_peak, envelope_c=envelope_before,
                provisional_wear=provisional,
                reason=reason + "（细算预算耗尽，保留未决磨耗）")
            fw.pending.append(pending)
            event = pending.as_dict() | {"car_id": car.car_id,
                                         "budget_left_steps": self.fine_budget_left}
            self.pending_events.append(event)
            car.audit.append(event)

    def _car(self, car_id: str) -> BackgroundCar:
        return next(c for c in self.cars if c.car_id == car_id)

    # ---------------------------------------------------------- 汇总
    def cost_report(self) -> dict:
        all_fine = sum(self._fine_steps_needed(float(s["duration_s"]))
                       for s in self._segments_used) * 4 * len(self.cars)
        savings = 1.0 - (self.fine_steps / all_fine) if all_fine else 0.0
        return {
            "cars": len(self.cars), "wheels": 4 * len(self.cars),
            "coarse_steps": self.coarse_steps,
            "fine_steps_tiered": self.fine_steps,
            "fine_steps_all_fine_baseline": all_fine,
            "fine_budget_steps": self.fine_budget_steps,
            "fine_budget_left": self.fine_budget_left,
            "fine_fraction": round(self.fine_steps / all_fine, 5) if all_fine else None,
            "step_saving_fraction": round(savings, 4),
            "anchor_events": len(self.anchor_events),
            "escalation_events": len(self.escalation_events),
            "window_cross_events": len(self.window_cross_events),
            "pending_events": len(self.pending_events),
        }

    def wear_report(self) -> dict:
        out = {}
        for car in self.cars:
            out[car.car_id] = {
                "title": car.title,
                "confirmed_wear": round(car.confirmed_wear(), 6),
                "pending": [p.as_dict() for p in car.pending_wear()],
                "wheels": {w: {"wear": round(car.wheel(w).wear, 6),
                               "pending_count": len(car.wheel(w).pending),
                               "t_t": round(car.wheel(w).t_t(), 3),
                               "envelope_c": round(car.wheel(w).envelope_c, 3)}
                           for w in WHEEL_ORDER},
            }
        return out
