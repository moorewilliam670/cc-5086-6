import sys
sys.path.insert(0, "/workspace")
from tirelab import params as P
from tirelab.runner import execute_doc
from tirelab.scenarios import get_scenario, build_history_advisor_docs
from tirelab.advisor import advise
from tirelab.tires import WHEEL_ORDER, tread_window_factor
from tirelab.track import build_main_lap
from tirelab.mission import evaluate_mission

def slip_models(reading):
    mu2 = reading["mu_mean"]
    s2 = P.SLIP_CAL_REF * P.MU_REF / mu2
    mu_s = sum(P.MU_REF * tread_window_factor(v["t_t"]) for v in reading["wheels"].values()) / 4
    ss = P.SLIP_CAL_REF * P.MU_REF / mu_s
    return s2, ss, mu2, mu_s

print("### MAIN arc")
doc = build_main_lap()
res = execute_doc(doc)
fr = {r["corner"]: r for r in res["readings"]}
for c in ("H1", "H2", "C1", "C2", "OUT_H"):
    r = fr[c]
    print(c, "tt", {w: round(r["wheels"][w]["t_t"],1) for w in WHEEL_ORDER},
          "tc", {w: round(r["wheels"][w]["t_c"],1) for w in WHEEL_ORDER}, "muMin", r["mu_min"])
m = evaluate_mission(res["readings"], 1.0, "done")
print("mission default", m["score"], m["grade"], m["compliance"], "allwin", m["all_window_corners"])

print("\n### CORE COMPARE")
cc = get_scenario("core_compare")
for run in cc.runs:
    snap = {"wheels": {w: {"t_t": run["initial"]["t_t"], "t_c": run["initial"]["t_c"]} for w in WHEEL_ORDER},
            "t_t_mean": 82.0, "t_c_mean": run["initial"]["t_c"]}
    adv = advise(snap, cc.doc["segments"], 1)
    fk = adv["forecast_keep"]
    print(run["pack_id"], "->", adv["action"], "decay", fk["mu_decay"], "minMu", fk["mu_entry_min"],
          "readings:", [(r["corner"], r["mu_min"], {w: round(r["wheels"][w]["t_t"],0) for w in WHEEL_ORDER}) for r in fk["readings"]])

print("\n### HISTORY FLIP")
ha = build_history_advisor_docs()
for key in ("cool_history", "hot_history"):
    rr = execute_doc(ha[key])
    s = rr["final_pack"]
    adv = advise(s, ha["upcoming_continuous"], 1, history_label=key)
    print(key, "tt", s["t_t_mean"], "tc", s["t_c_mean"], "->", adv["action"],
          "decay", adv["forecast_keep"]["mu_decay"], "minMu", adv["forecast_keep"]["mu_entry_min"])

print("\n### PIT SLIP (current script)")
pl = get_scenario("pit_laps")
rpl = execute_doc(pl.doc, controls={"pit_action": "stay"})
out = rpl["readings"][-1]
print("OUT_H", {w: (round(out["wheels"][w]["t_t"],1), round(out["wheels"][w]["t_c"],1), out["wheels"][w]["mu"]) for w in WHEEL_ORDER})
s2, ss, mu2, mus = slip_models(out)
print(f"mean: slip2={s2:.4f} slipSurf={ss:.4f} gap={abs(s2-ss):.4f} mu2={mu2:.3f} muSurf={mus:.3f}")
for w in WHEEL_ORDER:
    v = out["wheels"][w]
    sw = P.SLIP_CAL_REF*P.MU_REF/v["mu"]
    f = tread_window_factor(v["t_t"])
    sws = P.SLIP_CAL_REF/(f)  # = SLIP_CAL_REF*MU_REF/(MU_REF*f)
    print(f"  {w}: tt={v['t_t']:.1f} tc={v['t_c']:.1f} mu2={v['mu']:.3f} f_t={f:.3f} slip2={sw:.4f} slipSurf={sws:.4f} gap={abs(sw-sws):.4f}")

print("\n### HEAT STOP")
hs = get_scenario("heat_stop")
rhs = execute_doc(hs.doc)
hist = rhs["history"]
he = [h for h in hist if abs(h["t"]-20) < 0.6][0]
post = [h for h in hist if h["t"] >= 20]
tts = next((h["t"] for h in post if abs(h["t_t_mean"]-25) <= 3), None)
tcs = next((h["t"] for h in post if abs(h["t_c_mean"]-25) <= 3), None)
print("heatEnd", round(he["t_t_mean"],1), round(he["t_c_mean"],1), "settle", tts, tcs,
      "end", hist[-1]["t_t_mean"], hist[-1]["t_c_mean"])
if tts:
    at = min(post, key=lambda h: abs(h["t"]-tts))
    print("at tt settle tc resid", round(at["t_c_mean"]-25,2), "dt", (tcs or 0)-tts if tcs else None)

print("\n### MISSION PROFILES (softened)")
profiles = {
 "default_swap": {},
 "stay_hot": {"pit_action": "stay"},
 "pace0.85": {"pace": 0.85},
 "pace1.15_stay": {"pace": 1.15, "pit_action": "stay"},
 "cool15": {"cooling_extra_s": 15},
 "skill": {"pace": 0.9, "cooling_extra_s": 10},
}
for label, ctrl in profiles.items():
    d = build_main_lap()
    extra = ctrl.pop("cooling_extra_s", 0)
    if extra:
        for s in d["segments"]:
            if s["id"] == "COOL":
                s["duration_s"] += extra
    rr = execute_doc(d, controls=ctrl)
    mm = evaluate_mission(rr["readings"], 1.0, "done")
    print(f"{label:16s} score {mm['score']:5.1f} {mm['grade']:14s} comp {mm['compliance']:.3f} allwin {mm['all_window_corners']}")
