"""断言阈值勘探：一次性打印 checks.py 需要的全部关键数值（非交付物）。"""
import copy
import sys

sys.path.insert(0, "/workspace")

from tirelab import params as P
from tirelab.track import build_main_lap, cold_double_hairpin_segments, heat_then_stop_segments, continuous_corner_segments
from tirelab.scenarios import get_scenario, build_history_advisor_docs
from tirelab.runner import Runner, execute_doc
from tirelab.reference import compute_expected
from tirelab.advisor import advise
from tirelab.mission import evaluate_mission
from tirelab.thermal import ThermalConfig, WheelThermal
from tirelab.tires import WHEEL_ORDER, segment_heat_w, grip_mu


def line(t=""):
    print(t)


def _make_snapshot(init):
    from tirelab.tires import Pack
    p = Pack.create("x", "x", init["t_t"], init["t_c"])
    return p.snapshot()


def adiabatic_replay(init, segs, first_only=False):
    # 零环境耦合时热矩阵存在零特征值（能量守恒模），精确段积分的平衡解公式会除零；
    # 改用 0.05 s 细步 Euler（dt 远小于热时间常数），等价于绝热数值上界。
    cfg = ThermalConfig(h_core=0.0)
    wheels = {w: WheelThermal(w, init["t_t"], init["t_c"], cfg=cfg) for w in WHEEL_ORDER}
    use = segs[:1] if first_only else segs
    for seg in use:
        for w in WHEEL_ORDER:
            qt, qc = segment_heat_w(w, seg)
            wheels[w].advance_fine_until(float(seg["duration_s"]), qt, qc, 0.0, dt=P.FINE_DT_S)
    return {w: (wheels[w].t_t, wheels[w].t_c) for w in WHEEL_ORDER}


# ---------- 1. 主圈 fine vs exact 预期 ----------
line("=" * 70)
line("1. MAIN LAP fine vs compute_expected(exact)")
doc = build_main_lap()
exp = compute_expected(doc)
res_fine = execute_doc(doc, controls={}, method="fine")
res_exact = execute_doc(doc, controls={}, method="exact")
exp_map = {(r["corner"], w): r["wheels"][w] for r in exp["readings"] for w in WHEEL_ORDER}
fine_map = {(r["corner"], w): r["wheels"][w] for r in res_fine["readings"] for w in WHEEL_ORDER}
exact_map = {(r["corner"], w): r["wheels"][w] for r in res_exact["readings"] for w in WHEEL_ORDER}
max_fine_exp = 0.0
max_fine_exact = 0.0
for k, ev in exp_map.items():
    fv = fine_map[k]
    max_fine_exp = max(max_fine_exp, abs(fv["t_t"] - ev["t_t"]), abs(fv["t_c"] - ev["t_c"]))
    xv = exact_map[k]
    max_fine_exact = max(max_fine_exact, abs(fv["t_t"] - xv["t_t"]), abs(fv["t_c"] - xv["t_c"]))
line(f"max|fine - frozen-expected| = {max_fine_exp:.4f} C ; max|fine - fresh-exact-runner| = {max_fine_exact:.4f} C")
line("corner  wheel  fine(tt/tc/mu)  expected(tt/tc)")
for r in res_fine["readings"]:
    er = next(e for e in exp["readings"] if e["corner"] == r["corner"])
    for w in WHEEL_ORDER:
        fv = r["wheels"][w]
        ev = er["wheels"][w]
        line(f"  {r['corner']:6s} {w}  {fv['t_t']:7.2f}/{fv['t_c']:7.2f}/mu{fv['mu']:.3f}   "
             f"exp {ev['t_t']:7.2f}/{ev['t_c']:7.2f}")
m_base = evaluate_mission(res_fine["readings"], 1.0, "done")
line(f"mission baseline(swap_cold): score={m_base['score']} grade={m_base['grade']} "
     f"progress={m_base['progress']} compliance={m_base['compliance']} hits={m_base['all_window_corners']}")
for e in m_base["explanations"]:
    line(f"   {e['corner']}: corner_score={e['corner_score']} all_in={e['all_in_window']}")

# ---------- 2. 冷双发夹能量 + 滞后 ----------
line("=" * 70)
line("2. COLD DOUBLE HAIRPINS")
cd = get_scenario("cold_hairpins").doc
r2 = execute_doc(cd)
resids = [abs(r2["runner"].pack.wheels[w].energy_residual_j()) for w in WHEEL_ORDER]
qins = [r2["runner"].pack.wheels[w].q_tread_in_j + r2["runner"].pack.wheels[w].q_core_in_j for w in WHEEL_ORDER]
line(f"max|energy residual| = {max(resids):.2e} J ; max Q_in = {max(qins)/1000:.1f} kJ ; rel = {max(resids)/max(qins):.2e}")
hist = r2["history"]
# 找 H2 结束时刻（H2 duration 7，时间轴：H1 6 + L12 4 = 10 时 H2 开始；H2 结束 t=17；POST 结束 t=35）
def mean_at(t):
    samp = min(hist, key=lambda s: abs(s["t"] - t))
    return samp["t"], samp["t_t_mean"], samp["t_c_mean"]
for t in (0, 6, 10, 17, 20, 26, 35):
    t0, tt, tc = mean_at(t)
    line(f"  t~{t0:5.1f}: Tt_mean={tt:6.2f} Tc_mean={tc:6.2f}")
# POST 内是否出现 tt 下降而 tc 上升
post = [s for s in hist if 17 <= s["t"] <= 35]
tt_post = [s["t_t_mean"] for s in post]
tc_post = [s["t_c_mean"] for s in post]
line(f"  POST: Tt {tt_post[0]:.2f} -> {tt_post[-1]:.2f} (min {min(tt_post):.2f}); "
     f"Tc {tc_post[0]:.2f} -> {tc_post[-1]:.2f} (max {max(tc_post):.2f})")

# ---------- 3. 加热停车冷却轨迹 ----------
line("=" * 70)
line("3. HEAT THEN STOP (900 s)")
hs = get_scenario("heat_stop").doc
r3 = execute_doc(hs)
h3 = r3["history"]
amb = P.AMBIENT_TEMP_C
band = P.COOL_SETTLE_BAND_C

def settle_time(series_key):
    # 从该序列峰值时刻之后，首次连续 3 个采样都在 band 内（避免把加热前的环境初值误判为归零）
    vals = [s[series_key] for s in h3]
    peak_i = max(range(len(vals)), key=lambda i: vals[i])
    for i in range(peak_i, len(h3)):
        if all(abs(h3[j][series_key] - amb) <= band for j in range(i, min(i + 3, len(h3)))):
            return h3[i]["t"], h3[i][series_key]
    return None, None

tt_set, tt_val = settle_time("t_t_mean")
tc_set, tc_val = settle_time("t_c_mean")
line(f"tread settle t={tt_set} (Tt={tt_val:.2f}); core settle t={tc_set} (Tc={tc_val:.2f}); lag={tc_set-tt_set:.0f}s")
s_at_tt = min(h3, key=lambda s: abs(s["t"] - tt_set))
line(f"at tread-settle: Tt={s_at_tt['t_t_mean']:.2f} Tc={s_at_tt['t_c_mean']:.2f} "
     f"core_residual={s_at_tt['t_c_mean']-amb:.2f}")
line(f"end record t={h3[-1]['t']}: Tt={h3[-1]['t_t_mean']:.2f} Tc={h3[-1]['t_c_mean']:.2f}")
# 每轮独立
for w in WHEEL_ORDER:
    wtt = [s["wheels"][w]["tt"] for s in h3]
    wtc = [s["wheels"][w]["tc"] for s in h3]
    def wsettle(arr):
        pk = max(range(len(arr)), key=lambda i: arr[i])
        for i in range(pk, len(arr)):
            if all(abs(arr[j]-amb) <= band for j in range(i, min(i+3, len(arr)))):
                return h3[i]["t"]
        return None
    line(f"  wheel {w}: tt_settle={wsettle(wtt)} tc_settle={wsettle(wtc)} "
         f"end tt={wtt[-1]:.1f} tc={wtc[-1]:.1f}")

# ---------- 4. 同表面异芯对照 + 绝热上界 ----------
line("=" * 70)
line("4. CORE COMPARE + ADIABATIC UPPER BOUND")
cc = get_scenario("core_compare")
up_segs = cc.doc["segments"]
pack_results = {}
for run in cc.runs:
    rr = execute_doc(cc.doc, initial=run["initial"])
    pack_results[run["pack_id"]] = (run, rr)
    rd_a = next(x for x in rr["readings"] if x["corner"] == "CC_A")
    rd_b = next(x for x in rr["readings"] if x["corner"] == "CC_B")
    line(f"{run['pack_id']} init={run['initial']}")
    line(f"  CC_A entry: tt_mean={sum(v['t_t'] for v in rd_a['wheels'].values())/4:.2f} "
         f"tc_mean={sum(v['t_c'] for v in rd_a['wheels'].values())/4:.2f} mu_min={rd_a['mu_min']:.3f}")
    line(f"  CC_B entry: tt_mean={sum(v['t_t'] for v in rd_b['wheels'].values())/4:.2f} "
         f"tc_mean={sum(v['t_c'] for v in rd_b['wheels'].values())/4:.2f} mu_min={rd_b['mu_min']:.3f} mu_mean={rd_b['mu_mean']:.3f}")
    snap0 = _make_snapshot(run["initial"])
    adv = advise(snap0, up_segs, cold_sets_left=1, history_label=run["pack_id"])
    line(f"  advisor@entry -> {adv['action']} (keep minMu={adv['forecast_keep']['mu_entry_min']}, "
         f"decay={adv['forecast_keep']['mu_decay']})")
    # 绝热重放：从注入初态沿同脚本
    ub = adiabatic_replay(run["initial"], up_segs)
    line(f"  adiabatic UB at CC_B end: " + " ".join(f"{w}:tt{ub[w][0]:.1f}/tc{ub[w][1]:.1f}" for w in WHEEL_ORDER))
    ub_a = adiabatic_replay(run["initial"], up_segs, first_only=True)
    line(f"  UB at CC_A end (=CC_B entry): " + " ".join(f"{w}:tt{ub_a[w][0]:.1f}/tc{ub_a[w][1]:.1f}" for w in WHEEL_ORDER))


# ---------- 5. 任务剖面分数 ----------
line("=" * 70)
line("5. MISSION PROFILES")
base_doc = build_main_lap()

def run_profile(name, controls=None, cool_extra=0.0):
    d = copy.deepcopy(base_doc)
    r = Runner(d, controls=controls or {})
    if cool_extra:
        r.add_cooling(cool_extra)
    r.run_to_end()
    m = evaluate_mission(r.readings, 1.0, "done")
    line(f"{name}: score={m['score']} grade={m['grade']} progress={m['progress']} "
         f"compliance={m['compliance']} hits={m['all_window_corners']} pit={r.pit_action_taken} cold_left={r.cold_sets_left}")
    for e in m["explanations"]:
        line(f"    {e['corner']}: {e['corner_score']}")
    return m

m0 = run_profile("baseline pace1 STAY", {"pit_action": "stay"})
m1 = run_profile("baseline swap_cold", {"pit_action": "swap_cold"})
m2 = run_profile("cooling+45 swap", {"pit_action": "swap_cold"}, cool_extra=45)
m3 = run_profile("hot pace1.18 stay", {"pace": 1.18, "pit_action": "stay"})
m4 = run_profile("cooling+45 stay", {"pit_action": "stay"}, cool_extra=45)
# 主圈 stay 路径的 OUT_H 四轮温度
r_stay = Runner(copy.deepcopy(base_doc), controls={"pit_action": "stay"}); r_stay.run_to_end()
oh = next(r for r in r_stay.readings if r["corner"] == "OUT_H")
line("main-lap STAY OUT_H: " + " ".join(f"{w}:tt{v['t_t']:.1f}/tc{v['t_c']:.1f}/mu{v['mu']:.3f}"
                                          for w, v in oh["wheels"].items()))
r_swap = Runner(copy.deepcopy(base_doc), controls={"pit_action": "swap_cold"}); r_swap.run_to_end()
oh2 = next(r for r in r_swap.readings if r["corner"] == "OUT_H")
line("main-lap SWAP OUT_H: " + " ".join(f"{w}:tt{v['t_t']:.1f}/tc{v['t_c']:.1f}/mu{v['mu']:.3f}"
                                          for w, v in oh2["wheels"].items()))

# ---------- 6. 打滑发热 -> 下一段摩擦 微实验 ----------
line("=" * 70)
line("6. SLIP HEAT -> NEXT GRIP")

def slip_experiment(init_tt, init_tc, heat_slip):
    heat = {"id": "HEAT_X", "name": "前置高滑段", "kind": "hairpin", "duration_s": 8.0,
            "speed": 12.0, "slip": heat_slip, "lat_g": 1.4, "dir": 1, "accel_g": 0.0}
    nxt = {"id": "NEXT_X", "name": "下一连续弯入弯", "kind": "continuous", "duration_s": 10.0,
           "speed": 24.0, "slip": 0.05, "lat_g": 1.25, "dir": -1, "corner_key": "X"}
    doc = {"title": "slip-x", "initial": {"t_t": init_tt, "t_c": init_tc},
           "measured_entries": ["NEXT_X"], "controls_default": {},
           "cold_sets_available": 0, "segments": [heat, nxt]}
    rr = execute_doc(doc)
    rd = rr["readings"][0]
    tt = sum(v["t_t"] for v in rd["wheels"].values()) / 4
    tc = sum(v["t_c"] for v in rd["wheels"].values()) / 4
    return rd["mu_mean"], rd["mu_min"], tt, tc

for label, it, ic in (("cold-start 28/28", 28.0, 28.0), ("warm-hot 95/90", 95.0, 90.0)):
    mu_s, mn_s, tt_s, tc_s = slip_experiment(it, ic, 0.22)
    mu_0, mn_0, tt_0, tc_0 = slip_experiment(it, ic, 0.0)
    line(f"{label}: slip-arm NEXT mu={mu_s:.4f} (tt={tt_s:.2f},tc={tc_s:.2f},min={mn_s:.3f})")
    line(f"{'':{len(label)}}  zero-slip NEXT mu={mu_0:.4f} (tt={tt_0:.2f},tc={tc_0:.2f},min={mn_0:.3f})")
    line(f"  -> dmu( slip - zero ) = {mu_s-mu_0:+.4f} ; dTt = {tt_s-tt_0:+.2f} C")

# ---------- 7. 二次换胎被拒 ----------
line("=" * 70)
line("7. SECOND SWAP DENIED")
d2 = copy.deepcopy(build_main_lap())
d2["segments"].append({"id": "PIT2", "name": "第二次停站", "kind": "pit", "duration_s": 8.0,
                       "speed": 0.0, "slip": 0.0, "lat_g": 0.0, "dir": 0, "accel_g": 0.0})
r7 = Runner(d2, controls={"pit_action": "swap_cold"})
r7.run_to_end()
line(f"cold_left={r7.cold_sets_left} action_taken={r7.pit_action_taken} pack_id={r7.pack.pack_id} cold_set={r7.pack.cold_set}")
for ev in r7.events:
    if "停站" in ev["text"] or "冷胎" in ev["text"]:
        line(f"  EVENT[{ev['level']}] {ev['text']}")
adv0 = advise(r7.pack.snapshot(), continuous_corner_segments(1), cold_sets_left=0)
line(f"advisor stock0 -> {adv0['action']}")

# ---------- 8. 历史翻转复核 ----------
line("=" * 70)
line("8. HISTORY FLIP")
docs = build_history_advisor_docs()
up = docs["upcoming_continuous"]
for key in ("cool_history", "hot_history"):
    rr = execute_doc(docs[key])
    adv = advise(rr["final_pack"], up, cold_sets_left=1)
    line(f"{key}: {adv['action']} cur tt/tc={adv['current']}")
