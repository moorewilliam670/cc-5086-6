"""模型常量与参数原值台账。

台账是“赛道试车台”回查本次编辑所用原值的唯一来源：
- 引擎、参考计算、断言、界面全部从这里取默认值；
- reference/original_values_snapshot.json 冻结建项时的台账与文件哈希；
- 试车台页面/``python3 main.py bench`` 展示每一项的数值、单位与出处。

所有温度均为摄氏度（温差与开尔文温差数值相同）。
"""

from __future__ import annotations

MODEL_VERSION = "2.2.0"

# ---------------------------------------------------------------- 环境与温窗
AMBIENT_TEMP_C = 25.0          # 环境/冷却基准温度 [°C]
TRACK_TEMP_C = 30.0            # 赛道表面温度（仅记录，不直接进热平衡）[°C]

# 入弯胎面目标温窗（局内目标与得分使用）[°C]
TREAD_WINDOW_LO = 80.0
TREAD_WINDOW_HI = 110.0
TREAD_WINDOW_CENTER = 95.0
TREAD_WINDOW_HALF = 15.0

# 胎芯（帘布/胎体）适宜温窗 [°C]
CORE_WINDOW_LO = 65.0
CORE_WINDOW_HI = 100.0

# 车队策略阈值
GRIP_WARN_MU = 0.98            # 预测入弯 μ 低于此值视为抓地告警
CORE_HOT_ADVISE_C = 100.0      # 胎芯超过此值且衰减时建议立即换胎
MU_DECAY_ALERT = 0.08          # 同弯内 μ 衰减超过该值触发换胎倾向

# ------------------------------------------------- 双节点热容量（每轮）
TREAD_CAPACITY_J_K = 950.0     # 胎面橡胶节点热容 C_t [J/K]
CORE_CAPACITY_J_K = 1500.0     # 胎芯/胎体节点热容 C_c [J/K]

# ------------------------------------------------- 节点间与环境换热
G_TC_W_K = 7.0                 # 胎面↔胎芯导热电导 G_tc [W/K]
H_TREAD_STAND_W_K = 11.0        # 停车/低速时胎面对流+辐射等效电导 [W/K]
H_TREAD_SPEED_COEF = 0.42      # 车速对流增益：H_t(v)=H0+coef*v [W/(K·m/s)]
H_CORE_W_K = 1.6               # 胎芯经轮辋/空气向外散热电导 [W/K]

# ------------------------------------------------- 力学与热源
MU_REF = 1.18                  # 温窗内参考峰值摩擦系数 μ0 [-]
MU_HEAT_NOM = 1.15             # 热源折算用名义摩擦系数（打滑耗散功率）[-]
FZ_BASE_N = 3100.0             # 单轮静态法向载荷 [N]
LOAD_TRANSFER_COEF = 0.22      # 侧向载荷转移系数（乘 lat_g）[-]
LONG_LOAD_COEF = 0.10          # 加减速前后轴载荷转移系数（乘 accel_g）[-]
FRONT_BIAS = 1.04              # 前轴静态载荷系数
REAR_BIAS = 0.96               # 后轴静态载荷系数

DEF_HEAT_FRAC = 0.05          # 侧向功率中转化为轮胎滞后热的比例 [-]
DEF_TREAD_SPLIT = 0.35         # 滞后热进入胎面节点的比例，其余进胎芯 [-]
SLIP_HEAT_EFF = 1.0            # 打滑摩擦功进入胎面的比例 [-]
HEAT_INPUT_CAL = 0.42          # 机械功率代理→轮胎节点净热输入的集总标定系数 [-]

# ------------------------------------------------- 参考输入/积分
FINE_DT_S = 0.05               # 细分热步步长 [s]
REFERENCE_TOL_C = 0.25         # 细分步实际值 vs 合并段预期值容差 [°C]
METHOD_BOUND_C = 2.0           # 两种积分路径差异的声明上界 [°C]
ENERGY_REL_TOL = 1e-9          # 热源积分-能量平衡相对容差

# 冷胎（车队唯一一套备用冷胎）存储/出站初始温度 [°C]
COLD_SET_TREAD_C = 26.0
COLD_SET_CORE_C = 26.0
COLD_SETS_AVAILABLE = 1        # 车队只给一套冷胎

# 冷却轨迹核验参数
COOL_SETTLE_BAND_C = 3.0      # 相对环境进入 ±3°C 视为“回到基准”
COOL_CHECK_DURATION_S = 900.0  # 停车冷却轨迹记录时长 [s]
COOL_LAG_MIN_S = 60.0          # 胎芯与胎面归基准时间差的最小要求 [s]
COOL_CORE_RESIDUAL_C = 6.0     # 胎面归基准时胎芯至少仍高出环境 [°C]

# 初弯滑移模型校验
SLIP_CAL_REF = 0.16            # 参考 μ 下初弯名义滑移率 [-]
SLIP_OBS_TOL = 0.01            # 双节点滑移预测对实测的容差 [-]
SLIP_SURFACE_MARGIN = 0.014    # 单表面模型对实测滑移的最小误差（应被双节点超越）[-]

# -------------------------------- 后台车队分档热模型（背景车预算核算）
FLEET_COARSE_DT_S = 1.0        # 粗档显式 Euler 步长（细档仍用 FINE_DT_S=0.05 s）[s]
FLEET_ENVELOPE_FLOOR_C = 0.35  # 无锚点轮可借标时，每段保守误差包络增量 [°C]
FLEET_ANCHOR_COUNT = 2         # 每段保留高精度复算的锚点数（最热轮 + 最冷轮）
WEAR_TREAD_THRESHOLD_C = 125.0  # 胎面越过该温度开始留下永久磨耗 [°C]
WEAR_RATE_PER_K_S = 2.5e-5     # 每开氏秒超阈值磨耗率（磨耗量为无量纲累计量）[-]
WEAR_GRIP_PENALTY = 0.35       # 单位磨耗量对应的 μ 乘性惩罚系数 [-]
FLEET_HIGH_SLIP = 0.12         # 冷胎温窗跨越强制精算的高滑移段判定阈值 [-]
FLEET_WINDOW_COLD_C = TREAD_WINDOW_LO  # 冷胎跨越的温窗下界 [°C]
FLEET_FINE_BUDGET_STEPS = 6000  # 单车队单次分档运行的细算步数总预算 [步]
FLEET_TIGHT_BUDGET_STEPS = 240  # 压到无法确认阈值跨越的低预算（未决磨耗演示）[步]

# 局内目标计分
MISSION_SCORE_WINDOW_WEIGHT = 0.55
MISSION_SCORE_PROGRESS_WEIGHT = 0.45

# 摩擦-温度锚点（分段线性，(温度°C, 摩擦系数因子)）
TREAD_GRIP_ANCHORS = (
    (25.0, 0.70),
    (50.0, 0.86),
    (82.0, 1.00),
    (108.0, 1.00),
    (125.0, 0.90),
    (140.0, 0.62),
)
CORE_GRIP_ANCHORS = (
    (25.0, 0.97),
    (60.0, 1.00),
    (95.0, 1.00),
    (110.0, 0.90),
    (125.0, 0.72),
    (150.0, 0.55),
)

# 每项：key, 值, 单位, 分组, 含义, 来源说明
PARAM_LEDGER: list[dict] = [
    {"key": "MODEL_VERSION", "value": MODEL_VERSION, "unit": "-", "group": "版本",
     "meaning": "热模型与参考输入版本", "source": "本次建项编辑定值"},
    {"key": "AMBIENT_TEMP_C", "value": AMBIENT_TEMP_C, "unit": "°C", "group": "环境",
     "meaning": "环境温度与冷却基准", "source": "任务设定：冷热交替测试圈的冷端基准"},
    {"key": "TRACK_TEMP_C", "value": TRACK_TEMP_C, "unit": "°C", "group": "环境",
     "meaning": "赛道表面温度（记录项）", "source": "典型干燥赛道工况假设"},
    {"key": "TREAD_WINDOW_LO", "value": TREAD_WINDOW_LO, "unit": "°C", "group": "温窗",
     "meaning": "入弯胎面目标温窗下界", "source": "轮胎工作温窗工程经验区间 80–110°C"},
    {"key": "TREAD_WINDOW_HI", "value": TREAD_WINDOW_HI, "unit": "°C", "group": "温窗",
     "meaning": "入弯胎面目标温窗上界", "source": "轮胎工作温窗工程经验区间 80–110°C"},
    {"key": "CORE_WINDOW_LO", "value": CORE_WINDOW_LO, "unit": "°C", "group": "温窗",
     "meaning": "胎芯适宜温窗下界", "source": "胎体储热滞后建模标定值"},
    {"key": "CORE_WINDOW_HI", "value": CORE_WINDOW_HI, "unit": "°C", "group": "温窗",
     "meaning": "胎芯适宜温窗上界", "source": "胎体储热滞后建模标定值"},
    {"key": "GRIP_WARN_MU", "value": GRIP_WARN_MU, "unit": "μ", "group": "策略",
     "meaning": "抓地告警摩擦系数阈值", "source": "车队策略规则（本次编辑）"},
    {"key": "CORE_HOT_ADVISE_C", "value": CORE_HOT_ADVISE_C, "unit": "°C", "group": "策略",
     "meaning": "建议立即换胎的胎芯高温阈值", "source": "与 CORE_WINDOW_HI 对齐"},
    {"key": "MU_DECAY_ALERT", "value": MU_DECAY_ALERT, "unit": "Δμ", "group": "策略",
     "meaning": "同弯抓地衰减告警幅度", "source": "车队策略规则（本次编辑）"},
    {"key": "TREAD_CAPACITY_J_K", "value": TREAD_CAPACITY_J_K, "unit": "J/K", "group": "热容量",
     "meaning": "单轮胎面节点热容", "source": "约 1.1–1.3 kg 胎面胶 × 1.5 kJ/(kg·K) 折算"},
    {"key": "CORE_CAPACITY_J_K", "value": CORE_CAPACITY_J_K, "unit": "J/K", "group": "热容量",
     "meaning": "单轮胎芯/胎体节点热容（集总）", "source": "胎体+帘布热容按双节点集总标定为 1500 J/K"},
    {"key": "G_TC_W_K", "value": G_TC_W_K, "unit": "W/K", "group": "换热",
     "meaning": "胎面-胎芯导热电导", "source": "橡胶内部导热与接触面积集总标定"},
    {"key": "H_TREAD_STAND_W_K", "value": H_TREAD_STAND_W_K, "unit": "W/K", "group": "换热",
     "meaning": "停车时胎面等效散热电导", "source": "自然对流+辐射+ pit 区气流集总值"},
    {"key": "H_TREAD_SPEED_COEF", "value": H_TREAD_SPEED_COEF, "unit": "W/(K·m/s)", "group": "换热",
     "meaning": "车速对胎面对流的增益", "source": "强制对流随车速近似线性标定"},
    {"key": "H_CORE_W_K", "value": H_CORE_W_K, "unit": "W/K", "group": "换热",
     "meaning": "胎芯向轮辋/空气散热电导", "source": "胎芯慢冷通道集总标定"},
    {"key": "MU_REF", "value": MU_REF, "unit": "-", "group": "摩擦",
     "meaning": "温窗内参考峰值摩擦系数", "source": "干地比赛胎典型 μ≈1.1–1.2"},
    {"key": "MU_HEAT_NOM", "value": MU_HEAT_NOM, "unit": "-", "group": "热源",
     "meaning": "打滑耗散功率折算用名义 μ", "source": "热源积分采用名义值，保证积分可核对"},
    {"key": "FZ_BASE_N", "value": FZ_BASE_N, "unit": "N", "group": "力学",
     "meaning": "单轮静态法向载荷", "source": "整车约 12.4 kN / 4 轮"},
    {"key": "LOAD_TRANSFER_COEF", "value": LOAD_TRANSFER_COEF, "unit": "1/g", "group": "力学",
     "meaning": "侧向载荷转移系数", "source": "悬架几何集总系数"},
    {"key": "LONG_LOAD_COEF", "value": LONG_LOAD_COEF, "unit": "1/g", "group": "力学",
     "meaning": "纵向加减速载荷转移系数", "source": "悬架几何集总系数"},
    {"key": "FRONT_BIAS", "value": FRONT_BIAS, "unit": "-", "group": "力学",
     "meaning": "前轴静态载荷系数", "source": "前置/中置赛车轴荷分配假设"},
    {"key": "REAR_BIAS", "value": REAR_BIAS, "unit": "-", "group": "力学",
     "meaning": "后轴静态载荷系数", "source": "前置/中置赛车轴荷分配假设"},
    {"key": "DEF_HEAT_FRAC", "value": DEF_HEAT_FRAC, "unit": "-", "group": "热源",
     "meaning": "侧向功率转为滞后热比例", "source": "橡胶滞后损耗典型占比 4–8%"},
    {"key": "DEF_TREAD_SPLIT", "value": DEF_TREAD_SPLIT, "unit": "-", "group": "热源",
     "meaning": "滞后热进入胎面节点比例", "source": "变形主要发生在胎面/胎体交界的集总分配"},
    {"key": "SLIP_HEAT_EFF", "value": SLIP_HEAT_EFF, "unit": "-", "group": "热源",
     "meaning": "打滑摩擦功进入胎面比例", "source": "接触 patch 摩擦功几乎全部进入胎面"},
    {"key": "HEAT_INPUT_CAL", "value": HEAT_INPUT_CAL, "unit": "-", "group": "热源",
     "meaning": "机械功率代理到轮胎净热输入的集总标定",
     "source": "折算接触热分配、弹性滑移与脚本名义滑移，使圈温落在 80–110°C 温窗"},
    {"key": "FINE_DT_S", "value": FINE_DT_S, "unit": "s", "group": "积分",
     "meaning": "细分热步步长", "source": "远小于最快热时间常数（≈50 s）"},
    {"key": "REFERENCE_TOL_C", "value": REFERENCE_TOL_C, "unit": "°C", "group": "断言",
     "meaning": "细步实际值对预期值容差", "source": "按 Euler 离散误差余量设定"},
    {"key": "METHOD_BOUND_C", "value": METHOD_BOUND_C, "unit": "°C", "group": "断言",
     "meaning": "细分步/合并段路径差异上界", "source": "两种积分交叉验证的声明上界"},
    {"key": "ENERGY_REL_TOL", "value": ENERGY_REL_TOL, "unit": "-", "group": "断言",
     "meaning": "热源积分能量平衡相对容差", "source": "双精度浮点守恒余量"},
    {"key": "COLD_SET_TREAD_C", "value": COLD_SET_TREAD_C, "unit": "°C", "group": "冷胎",
     "meaning": "唯一冷胎套装胎面初始温度", "source": "车队恒温帐存放，略高于环境"},
    {"key": "COLD_SET_CORE_C", "value": COLD_SET_CORE_C, "unit": "°C", "group": "冷胎",
     "meaning": "唯一冷胎套装胎芯初始温度", "source": "车队恒温帐存放，略高于环境"},
    {"key": "COLD_SETS_AVAILABLE", "value": COLD_SETS_AVAILABLE, "unit": "套", "group": "冷胎",
     "meaning": "本场车队可换冷胎套数", "source": "任务约束：只给车队换一套冷胎"},
    {"key": "COOL_SETTLE_BAND_C", "value": COOL_SETTLE_BAND_C, "unit": "°C", "group": "冷却核验",
     "meaning": "回到环境基准的判定带", "source": "冷却轨迹核验规则"},
    {"key": "COOL_CHECK_DURATION_S", "value": COOL_CHECK_DURATION_S, "unit": "s", "group": "冷却核验",
     "meaning": "停车冷却轨迹记录时长", "source": "覆盖胎芯慢时间常数，使两条冷却轨迹分别归基准"},
    {"key": "COOL_LAG_MIN_S", "value": COOL_LAG_MIN_S, "unit": "s", "group": "冷却核验",
     "meaning": "胎面/胎芯归基准最小时间差", "source": "双节点分离蓄热的可观测判据"},
    {"key": "COOL_CORE_RESIDUAL_C", "value": COOL_CORE_RESIDUAL_C, "unit": "°C", "group": "冷却核验",
     "meaning": "胎面归基准时胎芯最小剩余温升", "source": "二者不同步归零的量化判据"},
    {"key": "SLIP_CAL_REF", "value": SLIP_CAL_REF, "unit": "-", "group": "滑移校验",
     "meaning": "参考 μ 下初弯名义滑移率", "source": "发夹弯实测滑移量级标定"},
    {"key": "SLIP_OBS_TOL", "value": SLIP_OBS_TOL, "unit": "-", "group": "滑移校验",
     "meaning": "双节点滑移预测对实测容差", "source": "遥测与模型标定余量"},
    {"key": "SLIP_SURFACE_MARGIN", "value": SLIP_SURFACE_MARGIN, "unit": "-", "group": "滑移校验",
     "meaning": "单表面滑移预测对实测的最小误差", "source": "证明胎芯节点不可省略的判别余量"},
    {"key": "FLEET_COARSE_DT_S", "value": FLEET_COARSE_DT_S, "unit": "s", "group": "后台分档",
     "meaning": "背景车粗档热模型步长", "source": "粗档 1.0 s Euler 全圈实测偏差≤0.55°C，约为细档步数 1/20"},
    {"key": "FLEET_ENVELOPE_FLOOR_C", "value": FLEET_ENVELOPE_FLOOR_C, "unit": "°C", "group": "后台分档",
     "meaning": "无锚点借标时每段保守误差包络增量",
     "source": "覆盖 1 s Euler 在发夹/直道单段实测最大偏差（约 0.28°C）并留余量"},
    {"key": "FLEET_ANCHOR_COUNT", "value": FLEET_ANCHOR_COUNT, "unit": "轮/段", "group": "后台分档",
     "meaning": "每段保留高精度复算的锚点数（最热+最冷）",
     "source": "任务规定：对最热轮和最冷轮保留高精度复算以界定节省的开销"},
    {"key": "WEAR_TREAD_THRESHOLD_C", "value": WEAR_TREAD_THRESHOLD_C, "unit": "°C", "group": "永久磨耗",
     "meaning": "胎面越过该温度开始累计永久磨耗",
     "source": "与胎面抓地锚点 125°C 退化起点对齐，取温窗上界外第一条退化折点"},
    {"key": "WEAR_RATE_PER_K_S", "value": WEAR_RATE_PER_K_S, "unit": "-", "group": "永久磨耗",
     "meaning": "每开氏秒超阈值的磨耗累计率",
     "source": "标定使单次阈值跨越（约 8–10 K·s）产生可观测但不致命的磨耗量"},
    {"key": "WEAR_GRIP_PENALTY", "value": WEAR_GRIP_PENALTY, "unit": "-", "group": "永久磨耗",
     "meaning": "单位磨耗量的 μ 乘性惩罚",
     "source": "分档层独立叠加，不改动玩家主模型温窗锚点"},
    {"key": "FLEET_HIGH_SLIP", "value": FLEET_HIGH_SLIP, "unit": "-", "group": "后台分档",
     "meaning": "冷胎温窗跨越强制精算的高滑移段判定",
     "source": "高于常规连续弯滑移 0.05–0.10，取发夹级滑移 0.12"},
    {"key": "FLEET_FINE_BUDGET_STEPS", "value": FLEET_FINE_BUDGET_STEPS, "unit": "步", "group": "后台分档",
     "meaning": "车队单次分档运行的细算步数总预算",
     "source": "覆盖锚点精算与阈值/温窗跨越升级，按背景车队规模设定"},
    {"key": "FLEET_TIGHT_BUDGET_STEPS", "value": FLEET_TIGHT_BUDGET_STEPS, "unit": "步", "group": "后台分档",
     "meaning": "压低到无法确认阈值跨越的演示预算",
     "source": "只够锚点精算、不够磨耗升级，用于保留未决磨耗的演示"},
]

LEDGER_BY_KEY: dict[str, dict] = {item["key"]: item for item in PARAM_LEDGER}


def value(key: str):
    """按台账 key 取原值（引擎内部使用常量也可直接引用本模块常量）。"""
    return LEDGER_BY_KEY[key]["value"]
