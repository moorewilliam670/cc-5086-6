"""四轮轮胎状态：温窗摩擦模型、载荷分配、打滑/形变热源。

因果链（项目核心）：
    赛段输入（车速/滑移率/横向加速度）
        → 打滑摩擦功 + 滞后变形热（分别进入胎面/胎芯节点）
        → 双节点温度演化（thermal.WheelThermal）
        → 胎面温窗因子 × 胎芯温窗因子 → 本轮可用摩擦 μ
        → 下一段入弯抓地 / 初弯滑移 / 车队进站建议
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import params as P
from .thermal import ThermalConfig, WheelThermal

WHEEL_ORDER = ("FL", "FR", "RL", "RR")
WHEEL_LABELS_CN = {
    "FL": "左前",
    "FR": "右前",
    "RL": "左后",
    "RR": "右后",
}
WHEEL_POSITION_CN = {"FL": "前轴·左", "FR": "前轴·右", "RL": "后轴·左", "RR": "后轴·右"}


def _anchor_factor(t: float, anchors: tuple[tuple[float, float], ...]) -> float:
    """分段线性温窗因子；锚点外按端点值保持（物理上由锚点外推已含退化）。"""
    if t <= anchors[0][0]:
        return anchors[0][1]
    if t >= anchors[-1][0]:
        return anchors[-1][1]
    for (t0, f0), (t1, f1) in zip(anchors, anchors[1:]):
        if t0 <= t <= t1:
            if t1 == t0:
                return f0
            r = (t - t0) / (t1 - t0)
            return f0 + (f1 - f0) * r
    return anchors[-1][1]


def tread_window_factor(t_t: float) -> float:
    return _anchor_factor(t_t, P.TREAD_GRIP_ANCHORS)


def core_window_factor(t_c: float) -> float:
    return _anchor_factor(t_c, P.CORE_GRIP_ANCHORS)


def grip_mu(t_t: float, t_c: float, mu_ref: float = P.MU_REF) -> tuple[float, float, float]:
    """返回 ``(μ, 胎面因子, 胎芯因子)``。"""
    f_t = tread_window_factor(t_t)
    f_c = core_window_factor(t_c)
    return mu_ref * f_t * f_c, f_t, f_c


def window_status(t_t: float, lo: float = P.TREAD_WINDOW_LO, hi: float = P.TREAD_WINDOW_HI) -> str:
    if t_t < lo - 12:
        return "冷"
    if t_t < lo:
        return "偏冷"
    if t_t <= hi:
        return "温窗"
    if t_t <= hi + 12:
        return "偏热"
    return "过热"


def wheel_load_n(wheel: str, seg: dict) -> float:
    """单轮法向载荷 [N]：静态载荷 + 侧倾/俯仰载荷转移。

    seg 字段：
      dir: +1 左弯（外侧为右侧 FR/RR），-1 右弯，0 直线
      lat_g: 横向加速度（g）
      accel_g: 纵向加速度（g，正加速/负制动）
    """
    lat_g = float(seg.get("lat_g", 0.0))
    accel_g = float(seg.get("accel_g", 0.0))
    direction = int(seg.get("dir", 0))

    if wheel in ("FL", "FR"):
        axle = P.FRONT_BIAS
    else:
        axle = P.REAR_BIAS

    transfer = P.LOAD_TRANSFER_COEF * lat_g
    if direction > 0:  # 左弯：右轮外侧
        side = 1.0 + transfer if wheel in ("FR", "RR") else 1.0 - transfer
    elif direction < 0:  # 右弯：左轮外侧
        side = 1.0 + transfer if wheel in ("FL", "RL") else 1.0 - transfer
    else:
        side = 1.0

    # 加速时载荷向后轴转移；制动（accel_g<0）时前轴加载
    long_shift = P.LONG_LOAD_COEF * accel_g
    if wheel in ("FL", "FR"):
        long_factor = 1.0 - long_shift
    else:
        long_factor = 1.0 + long_shift

    return P.FZ_BASE_N * axle * side * long_factor


def segment_heat_w(wheel: str, seg: dict) -> tuple[float, float]:
    """计算某轮在一个赛段内恒定的 ``(进入胎面节点功率 W, 进入胎芯节点功率 W)``。

    打滑摩擦功 ``μ_heat·Fz·slip_ratio·v`` 全部进入胎面；
    侧向滞后功率 ``DEF_HEAT_FRAC·Fz·v·lat_g`` 按比例分配两节点。
    """
    speed = float(seg.get("speed", 0.0))
    slip_ratio = float(seg.get("slip", 0.0))
    lat_g = float(seg.get("lat_g", 0.0))
    fz = wheel_load_n(wheel, seg)

    q_slip = P.MU_HEAT_NOM * fz * slip_ratio * speed * P.SLIP_HEAT_EFF
    q_def = P.DEF_HEAT_FRAC * fz * speed * max(0.0, lat_g)
    q_tread = (q_slip + q_def * P.DEF_TREAD_SPLIT) * P.HEAT_INPUT_CAL
    q_core = q_def * (1.0 - P.DEF_TREAD_SPLIT) * P.HEAT_INPUT_CAL
    return q_tread, q_core


@dataclass
class Pack:
    """一套四条轮胎（一个候选车/胎组）的热状态集合。"""

    pack_id: str
    title: str
    wheels: dict[str, WheelThermal] = field(default_factory=dict)
    cold_set: bool = False  # 是否为车队唯一冷胎套装（换胎后生成）

    @classmethod
    def create(cls, pack_id: str, title: str, t_t: float, t_c: float,
               cfg: ThermalConfig | None = None,
               c_t: float | None = None, c_c: float | None = None) -> "Pack":
        cfg = cfg or ThermalConfig(
            c_t=c_t if c_t is not None else P.TREAD_CAPACITY_J_K,
            c_c=c_c if c_c is not None else P.CORE_CAPACITY_J_K,
        )
        wheels = {
            w: WheelThermal(name=w, t_t=t_t, t_c=t_c, cfg=cfg)
            for w in WHEEL_ORDER
        }
        return cls(pack_id=pack_id, title=title, wheels=wheels)

    def snapshot(self) -> dict:
        out = {"pack_id": self.pack_id, "title": self.title, "cold_set": self.cold_set,
               "wheels": {}}
        mus = []
        for w in WHEEL_ORDER:
            wh = self.wheels[w]
            mu, f_t, f_c = grip_mu(wh.t_t, wh.t_c)
            mus.append(mu)
            out["wheels"][w] = {
                "label": WHEEL_LABELS_CN[w],
                "position": WHEEL_POSITION_CN[w],
                "t_t": round(wh.t_t, 3),
                "t_c": round(wh.t_c, 3),
                "mu": round(mu, 4),
                "f_tread": round(f_t, 4),
                "f_core": round(f_c, 4),
                "status": window_status(wh.t_t),
                "q_tread_in_kj": round(wh.q_tread_in_j / 1000.0, 2),
                "q_core_in_kj": round(wh.q_core_in_j / 1000.0, 2),
                "q_cool_out_kj": round(wh.q_cool_out_j / 1000.0, 2),
                "energy_residual_j": round(wh.energy_residual_j(), 6),
            }
        out["mu_min"] = round(min(mus), 4)
        out["mu_mean"] = round(sum(mus) / len(mus), 4)
        out["t_t_mean"] = round(sum(self.wheels[w].t_t for w in WHEEL_ORDER) / 4, 2)
        out["t_c_mean"] = round(sum(self.wheels[w].t_c for w in WHEEL_ORDER) / 4, 2)
        return out

    def entry_reading(self, corner_id: str, time_s: float) -> dict:
        """在赛段入口记录四轮入弯温度与抓地（温窗 HUD / 计分的数据源）。"""
        wheels = {}
        for w in WHEEL_ORDER:
            wh = self.wheels[w]
            mu, f_t, f_c = grip_mu(wh.t_t, wh.t_c)
            wheels[w] = {
                "t_t": round(wh.t_t, 3),
                "t_c": round(wh.t_c, 3),
                "mu": round(mu, 4),
                "f_tread": round(f_t, 4),
                "f_core": round(f_c, 4),
                "status": window_status(wh.t_t),
            }
        return {
            "corner": corner_id,
            "time_s": round(time_s, 3),
            "pack_id": self.pack_id,
            "wheels": wheels,
            "mu_min": min(v["mu"] for v in wheels.values()),
            "mu_mean": sum(v["mu"] for v in wheels.values()) / 4,
        }

    def advance_segment_fine(self, seg: dict, dt: float = P.FINE_DT_S) -> None:
        """用细分热步跑完一个赛段（赛段内热源恒定，见 segment_heat_w）。"""
        duration = float(seg["duration_s"])
        h_t = ThermalConfig().h_tread(float(seg.get("speed", 0.0)))
        heats = {w: segment_heat_w(w, seg) for w in WHEEL_ORDER}
        for w in WHEEL_ORDER:
            q_t, q_c = heats[w]
            self.wheels[w].advance_fine_until(duration, q_t, q_c, h_t, dt=dt)

    def advance_segment_exact(self, seg: dict) -> None:
        """用合并稳态段精确解跑完一个赛段。"""
        duration = float(seg["duration_s"])
        h_t = ThermalConfig().h_tread(float(seg.get("speed", 0.0)))
        for w in WHEEL_ORDER:
            q_t, q_c = segment_heat_w(w, seg)
            self.wheels[w].advance_exact_segment(duration, q_t, q_c, h_t)

    def replace_with_cold_set(self, pack_id: str = "cold_set") -> "Pack":
        """换装车队唯一一套冷胎，返回新 Pack（调用方负责冷胎库存扣减）。"""
        new = Pack.create(
            pack_id=pack_id,
            title="唯一冷胎套装",
            t_t=P.COLD_SET_TREAD_C,
            t_c=P.COLD_SET_CORE_C,
        )
        new.cold_set = True
        return new
