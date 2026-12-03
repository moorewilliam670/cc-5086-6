import sys

sys.path.insert(0, "/workspace")
from tirelab import params as P
from tirelab.runner import execute_doc
from tirelab.scenarios import get_scenario, build_history_advisor_docs
from tirelab.advisor import advise
from tirelab.tires import WHEEL_ORDER, tread_window_factor, grip_mu
from tirelab.track import build_main_lap

for cal in (0.35, 0.45, 0.55, 0.70):
    P.HEAT_INPUT_CAL = cal
    print("=" * 80)
    print("CAL =", cal)
    doc = build_main_lap()
    res = execute_doc(doc)
    fr = {r["corner"]: r for r in res["readings"]}
    line = []
    for c in ("H1", "H2", "C1", "C2", "OUT_H"):
        r = fr[c]
        tt = [r["wheels"][w]["t_t"] for w in WHEEL_ORDER]
        tc = [r["wheels"][w]["t_c"] for w in WHEEL_ORDER]
        line.append(f"{c}: tt[{min(tt):.0f}-{max(tt):.0f}] tc[{min(tc):.0f}-{max(tc):.0f}] muMin={r['mu_min']:.2f}")
    print(" MAIN", " | ".join(line))

    cc = get_scenario("core_compare")
    for run in cc.runs:
        snap = {"wheels": {w: {"t_t": run["initial"]["t_t"], "t_c": run["initial"]["t_c"]} for w in WHEEL_ORDER},
                "t_t_mean": 82.0, "t_c_mean": run["initial"]["t_c"]}
        adv = advise(snap, cc.doc["segments"], 1)
        fk = adv["forecast_keep"]
        print(f" CORE {run['pack_id']:9s} -> {adv['action']:18s} decay={fk['mu_decay']:+.3f} minMu={fk['mu_entry_min']} ttMax={fk['t_t_entry_max']} tcMax={fk['t_c_entry_max']}")

    ha = build_history_advisor_docs()
    for key in ("cool_history", "hot_history"):
        rr = execute_doc(ha[key])
        s = rr["final_pack"]
        adv = advise(s, ha["upcoming_continuous"], 1, history_label=key)
        print(f" HIST {key:13s} tt={s['t_t_mean']:.1f} tc={s['t_c_mean']:.1f} -> {adv['action']:18s} decay={adv['forecast_keep']['mu_decay']:+.3f} minMu={adv['forecast_keep']['mu_entry_min']}")

    pl = get_scenario("pit_laps")
    rpl = execute_doc(pl.doc, controls={"pit_action": "stay"})
    out = rpl["readings"][-1]
    mu2 = out["mu_mean"]
    slip2 = P.SLIP_CAL_REF * P.MU_REF / mu2
    mu_s = sum(P.MU_REF * tread_window_factor(v["t_t"]) for v in out["wheels"].values()) / 4
    slip_s = P.SLIP_CAL_REF * P.MU_REF / mu_s
    print(" PIT OUT_H tt", {w: round(out["wheels"][w]["t_t"],1) for w in WHEEL_ORDER},
          "tc", {w: round(out["wheels"][w]["t_c"],1) for w in WHEEL_ORDER})
    print(f" slip2={slip2:.4f} slipSurf={slip_s:.4f} gap={abs(slip2-slip_s):.4f} mu2={mu2:.3f} muSurf={mu_s:.3f}")

    hs = get_scenario("heat_stop")
    rhs = execute_doc(hs.doc)
    hist = rhs["history"]
    he = [h for h in hist if abs(h["t"]-20) < 0.6][0]
    post = [h for h in hist if h["t"] >= 20]
    tts = next((h["t"] for h in post if abs(h["t_t_mean"]-25) <= 3), None)
    tcs = next((h["t"] for h in post if abs(h["t_c_mean"]-25) <= 3), None)
    last = hist[-1]
    print(f" HEATSTOP heatEnd tt={he['t_t_mean']:.1f} tc={he['t_c_mean']:.1f} settleTT={tts} settleTC={tcs} end600 tt={last['t_t_mean']:.1f} tc={last['t_c_mean']:.1f}")
