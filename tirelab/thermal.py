"""胎面/胎芯双节点热模型。

两个热节点（单位 °C）：
- ``t_t`` 胎面/表面温度：热容小、直接接受打滑摩擦热、直接与空气对流；
- ``t_c`` 胎芯/胎体温度：热容大、接受滞后变形热、经胎面与轮辋缓慢散热。

两种积分路径（供“细分热步 / 合并稳态段”选择与交叉核验）：
- :meth:`TwoNodeWheel.advance_fine`：固定小步长显式 Euler，逐步累计热源/冷源积分；
- :meth:`integrate_segment_exact`：赛段内热源与电导恒定，对线性 ODE 做
  2×2 矩阵指数精确积分（合并稳态段）。

内部导热项在两节点能量和中精确抵消，因此能量平衡可逐位核对
（见 :meth:`TwoNodeWheel.energy_residual_j`）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from . import params as P


@dataclass
class ThermalConfig:
    c_t: float = P.TREAD_CAPACITY_J_K
    c_c: float = P.CORE_CAPACITY_J_K
    g_tc: float = P.G_TC_W_K
    h_core: float = P.H_CORE_W_K
    ambient: float = P.AMBIENT_TEMP_C

    def h_tread(self, speed: float) -> float:
        """胎面对流电导随车速线性增大 [W/K]。"""
        return P.H_TREAD_STAND_W_K + P.H_TREAD_SPEED_COEF * max(0.0, float(speed))


def _expm2(a: float, b: float, c: float, d: float, t: float) -> tuple[float, float, float, float]:
    """2×2 矩阵 ``M=[[a,b],[c,d]]`` 的指数 ``exp(M t)``（特征值解析法）。"""
    tr = a + d
    det = a * d - b * c
    disc = tr * tr - 4.0 * det
    if disc < 0.0:
        # 物理热网络保证特征值为实根；兜底用缩放平方 Padé。
        return _expm2_pade(a, b, c, d, t)
    root = math.sqrt(disc)
    lam1 = 0.5 * (tr + root)
    lam2 = 0.5 * (tr - root)
    if abs(lam1 - lam2) < 1e-12:
        e = math.exp(lam1 * t)
        # exp(Mt) = e^{λt}(I + (M-λI)t)
        return (
            e * (1.0 + (a - lam1) * t),
            e * b * t,
            e * c * t,
            e * (1.0 + (d - lam1) * t),
        )
    e1, e2 = math.exp(lam1 * t), math.exp(lam2 * t)
    k = 1.0 / (lam1 - lam2)
    # exp = e1*(M-λ2 I)/(λ1-λ2) + e2*(λ1 I - M)/(λ1-λ2)
    m00 = (e1 * (a - lam2) + e2 * (lam1 - a)) * k
    m01 = (e1 * b - e2 * b) * k
    m10 = (e1 * c - e2 * c) * k
    m11 = (e1 * (d - lam2) + e2 * (lam1 - d)) * k
    return m00, m01, m10, m11


def _expm2_pade(a: float, b: float, c: float, d: float, t: float):
    """缩放-平方 Padé(3,3) 兜底矩阵指数。"""
    n = 0
    scale = t
    norm = max(abs(a), abs(b), abs(c), abs(d))
    while scale * norm > 0.5:
        scale *= 0.5
        n += 1
    x00, x01, x10, x11 = a * scale, b * scale, c * scale, d * scale
    # 对 M 做 Padé[3/3]：用矩阵幂
    m2_00 = x00 * x00 + x01 * x10
    m2_01 = x00 * x01 + x01 * x11
    m2_10 = x10 * x00 + x11 * x10
    m2_11 = x10 * x01 + x11 * x11
    m3_00 = m2_00 * x00 + m2_01 * x10
    m3_01 = m2_00 * x01 + m2_01 * x11
    m3_10 = m2_10 * x00 + m2_11 * x10
    m3_11 = m2_10 * x01 + m2_11 * x11
    # N = I + M/2 + M²/10 + M³/120 ; D = I - M/2 + M²/10 - M³/120
    n00 = 1 + x00 / 2 + m2_00 / 10 + m3_00 / 120
    n01 = x01 / 2 + m2_01 / 10 + m3_01 / 120
    n10 = x10 / 2 + m2_10 / 10 + m3_10 / 120
    n11 = 1 + x11 / 2 + m2_11 / 10 + m3_11 / 120
    d00 = 1 - x00 / 2 + m2_00 / 10 - m3_00 / 120
    d01 = -x01 / 2 + m2_01 / 10 - m3_01 / 120
    d10 = -x10 / 2 + m2_10 / 10 - m3_10 / 120
    d11 = 1 - x11 / 2 + m2_11 / 10 - m3_11 / 120
    det = d00 * d11 - d01 * d10
    inv_d00, inv_d01 = d11 / det, -d01 / det
    inv_d10, inv_d11 = -d10 / det, d00 / det
    r00 = n00 * inv_d00 + n01 * inv_d10
    r01 = n00 * inv_d01 + n01 * inv_d11
    r10 = n10 * inv_d00 + n11 * inv_d10
    r11 = n10 * inv_d01 + n11 * inv_d11
    for _ in range(n):
        r00, r01, r10, r11 = (
            r00 * r00 + r01 * r10,
            r00 * r01 + r01 * r11,
            r10 * r00 + r11 * r10,
            r10 * r01 + r11 * r11,
        )
    return r00, r01, r10, r11


@dataclass
class WheelThermal:
    """单轮双节点热状态与积分记账。"""

    name: str
    t_t: float
    t_c: float
    cfg: ThermalConfig
    # 能量积分账（焦耳）
    q_tread_in_j: float = 0.0
    q_core_in_j: float = 0.0
    q_cool_out_j: float = 0.0
    elapsed_s: float = 0.0
    fine_steps: int = 0
    u0_j: float = 0.0  # 初始相对环境的显热储存，能量平衡基准

    def __post_init__(self):
        if self.cfg is None:
            self.cfg = ThermalConfig()
        self.u0_j = self.stored_excess_j()

    def reset_energy_baseline(self) -> None:
        """外部直接改写温度后，重置能量平衡基准（预测用 Pack 构造后调用）。"""
        self.u0_j = self.stored_excess_j()

    # ------------------------------------------------------------ 细步积分
    def advance_fine(self, dt: float, q_tread_w: float, q_core_w: float, h_tread: float) -> None:
        """显式 Euler 推进一步；热源/冷源按步前状态记账，保证能量守恒可核对。"""
        amb = self.cfg.ambient
        c_t, c_c = self.cfg.c_t, self.cfg.c_c
        g, h_c = self.cfg.g_tc, self.cfg.h_core

        t_t0, t_c0 = self.t_t, self.t_c
        # 记账（与更新使用完全相同的步前量）
        self.q_tread_in_j += q_tread_w * dt
        self.q_core_in_j += q_core_w * dt
        self.q_cool_out_j += (
            h_tread * (t_t0 - amb) + h_c * (t_c0 - amb)
        ) * dt

        d_t = (
            q_tread_w
            + g * (t_c0 - t_t0)
            + h_tread * (amb - t_t0)
        ) / c_t
        d_c = (
            q_core_w
            + g * (t_t0 - t_c0)
            + h_c * (amb - t_c0)
        ) / c_c
        self.t_t = t_t0 + d_t * dt
        self.t_c = t_c0 + d_c * dt
        self.elapsed_s += dt
        self.fine_steps += 1

    def advance_fine_until(self, duration: float, q_tread_w: float, q_core_w: float,
                           h_tread: float, dt: float = P.FINE_DT_S) -> None:
        """把一个赛段按细分热步跑完（末步裁齐）。"""
        remaining = max(0.0, duration)
        while remaining > 1e-12:
            step = min(dt, remaining)
            self.advance_fine(step, q_tread_w, q_core_w, h_tread)
            remaining -= step

    # ------------------------------------------------------------ 精确段积分
    def advance_exact_segment(self, duration: float, q_tread_w: float, q_core_w: float,
                              h_tread: float) -> tuple[float, float]:
        """合并稳态段：段内常数热源/电导下的解析精确推进。

        同时把热源积分入账（冷源积分用解析平衡量补记，供报告使用）。
        返回 ``(t_t_end, t_c_end)``。
        """
        if duration <= 0:
            return self.t_t, self.t_c
        amb = self.cfg.ambient
        c_t, c_c = self.cfg.c_t, self.cfg.c_c
        g, h_c = self.cfg.g_tc, self.cfg.h_core

        a = -(g + h_tread) / c_t
        b = g / c_t
        cc = g / c_c
        d = -(g + h_c) / c_c
        # ODE: dT/dt = A T + vec；常数强迫（含环境项）
        f_t = q_tread_w / c_t + h_tread * amb / c_t
        f_c = q_core_w / c_c + h_c * amb / c_c
        # 平衡解 T* = -A^{-1} f
        det_a = a * d - b * cc
        eq_t = (-(d * f_t - b * f_c)) / det_a
        eq_c = (-(a * f_c - cc * f_t)) / det_a

        e00, e01, e10, e11 = _expm2(a, b, cc, d, duration)
        dt_t = self.t_t - eq_t
        dt_c = self.t_c - eq_c
        new_t = eq_t + e00 * dt_t + e01 * dt_c
        new_c = eq_c + e10 * dt_t + e11 * dt_c

        # 记账：热源按常数积分；冷源按能量差反推（内部导热抵消）。
        self.q_tread_in_j += q_tread_w * duration
        self.q_core_in_j += q_core_w * duration
        stored_delta = (
            c_t * ((new_t - amb) - (self.t_t - amb))
            + c_c * ((new_c - amb) - (self.t_c - amb))
        )
        q_in = q_tread_w * duration + q_core_w * duration
        self.q_cool_out_j += q_in - stored_delta

        self.t_t, self.t_c = new_t, new_c
        self.elapsed_s += duration
        return self.t_t, self.t_c

    def stored_excess_j(self) -> float:
        """相对于环境基准的显热储存在两节点中的总量 [J]。"""
        amb = self.cfg.ambient
        return self.cfg.c_t * (self.t_t - amb) + self.cfg.c_c * (self.t_c - amb)

    def energy_residual_j(self) -> float:
        """能量平衡残差：ΔU - (Q_in - Q_cool_out)，应接近 0 [J]。

        ΔU 为相对构造/重置时基准的显热变化，因此初始温度不必等于环境。
        """
        return (self.stored_excess_j() - self.u0_j) - (
            self.q_tread_in_j + self.q_core_in_j - self.q_cool_out_j
        )


def integrate_segment_curve(t_t0: float, t_c0: float, duration: float,
                           q_tread_w: float, q_core_w: float, h_tread: float,
                           cfg: ThermalConfig | None = None,
                           samples: int = 61) -> list[tuple[float, float, float]]:
    """用精确解采样一段轨迹，返回 ``[(time_s, t_t, t_c), ...]``。"""
    cfg = cfg or ThermalConfig()
    wheel = WheelThermal(name="curve", t_t=t_t0, t_c=t_c0, cfg=cfg)
    out: list[tuple[float, float, float]] = [(0.0, t_t0, t_c0)]
    if samples <= 1:
        wheel.advance_exact_segment(duration, q_tread_w, q_core_w, h_tread)
        out.append((duration, wheel.t_t, wheel.t_c))
        return out
    dt = duration / (samples - 1)
    for i in range(1, samples):
        wheel.advance_exact_segment(dt, q_tread_w, q_core_w, h_tread)
        out.append((round(i * dt, 6), wheel.t_t, wheel.t_c))
    return out
