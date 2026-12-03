import sys

sys.path.insert(0, "/workspace")

from tirelab.reference import compute_expected, build_main_lap
from tirelab.runner import execute_doc
from tirelab.scenarios import (get_scenario, build_history_advisor_docs,
                               PIT_OUT_SLIP_OBSERVED)
from tirelab.tires import WHEEL_ORDER, grip_mu, tread_window_factor
from tirelab.advisor import advise
from tirelab.mission import evaluate_mission
from tirelab import params as P

print("HEAT_CAL", P.HEAT_INPUT_CAL, "residual baseline fix check")

doc = build_main_lap()
exp = compute_expected(doc)
res = execute_doc(doc, controls={}, method="fine")
print("MAIN energy residual max J:", res["energy_residual_max_j"])
fine_readings = {r["corner"]: r for r in res["readings"]}
for er in exp["readings"]:
    fr = fine_readings[er["corner"]]
    maxd = max(abs(fr["wheels"][w]["t_t"] - er["wheels"][w]["t_t"]) for w in WHEEL_ORDER)
    print(er["corner"], "maxd", round(maxd, 3),
          "tt", {w: round(fr["wheels"][w]["t_t"], 1) for w in WHEEL_ORDER},
          "tc", {w: round(fr["wheels"][w]["t_c"], 1) for w in WHEEL_ORDER},
          "mu_min", fr["mu_min"])
m = evaluate_mission(res["readings"], 1.0, "done")
print("MISSION default:", m["score"], m["grade"], "compliance", m["compliance"], "allwin", m["all_window_corners"])
for e in m["explanations"]:
    print("  ", e["corner"], e["corner_score"], e["all_in_window"],
          {w: (e["wheels"][w]["t_t"], e["wheels"][w]["t_c"], e["wheels"][w]["status"]) for w in WHEEL_ORDER})

print("\nCOLD HAIRPINS")
ch = get_scenario("cold_hairpins")
rch = execute_doc(ch.doc)
print("resid", rch["energy_residual_max_j"])
for rd in rch["readings"]:
    print(rd["corner"], {w: (round(rd["wheels"][w]["t_t"],1), round(rd["wheels"][w]["t_c"],1), rd["wheels"][w]["mu"]) for w in WHEEL_ORDER})
hist = rch["history"]
for h in hist[::4]:
    print(" t", h["t"], "tt", h["t_t_mean"], "tc", h["t_c_mean"])

print("\nCORE COMPARE (advisor at comparison start)")
cc = get_scenario("core_compare")
for run in cc.runs:
    states = {w: run["initial"] for w in WHEEL_ORDER}
    snap = {"wheels": {w: {"t_t": run["initial"]["t_t"], "t_c": run["initial"]["t_c"]} for w in WHEEL_ORDER},
            "t_t_mean": run["initial"]["t_t"], "t_c_mean": run["initial"]["t_c"]}
    adv = advise(snap, cc.doc["segments"], cold_sets_left=1, history_label=run["pack_id"])
    fk = adv["forecast_keep"]
    print(run["pack_id"], "->", adv["action"], "| keep mu_first/last/decay/min",
          fk["mu_first"], fk["mu_last"], fk["mu_decay"], fk["mu_entry_min"],
          "ttmax", fk["t_t_entry_max"], "tcmax", fk["t_c_entry_max"], "oow", fk["out_of_window_corners"])
    print("   reasons[0]:", adv["reasons"][0])

print("\nHEAT STOP")
hs = get_scenario("heat_stop")
rhs = execute_doc(hs.doc)
hist = rhs["history"]
heat_end = 20.0
post = [h for h in hist if h["t"] >= heat_end]
def settle(series_key, band=P.COOL_SETTLE_BAND_C):
    amb = P.AMBIENT_TEMP_C
    for h in post:
        if abs(h[series_key] - amb) <= band:
            return h["t"]
    return None
tts, tcs = settle("t_t_mean"), settle("t_c_mean")
print("heat-end tt/tc means:", [h for h in hist if abs(h["t"]-20)<0.6][0]["t_t_mean"],
      [h for h in hist if abs(h["t"]-20)<0.6][0]["t_c_mean"])
print("settle times tt/tc:", tts, tcs)
if tts:
    at = min(post, key=lambda h: abs(h["t"]-tts))
    print("at tt settle:", at["t"], "tt", at["t_t_mean"], "tc", at["t_c_mean"], "core resid", round(at["t_c_mean"]-25,2))
for tmark in (20, 40, 60, 120, 240, 360, 600):
    h = min(hist, key=lambda h: abs(h["t"] - tmark))
    print(f" t={h['t']:6.1f} tt={h['t_t_mean']:6.2f} tc={h['t_c_mean']:6.2f}")

print("\nPIT LAPS SLIP")
pl = get_scenario("pit_laps")
rpl = execute_doc(pl.doc, controls={"pit_action": "stay"})
print("resid", rpl["energy_residual_max_j"])
for rd in rpl["readings"]:
    print("reading", rd["corner"], {w: (round(rd["wheels"][w]["t_t"],1), round(rd["wheels"][w]["t_c"],1), rd["wheels"][w]["mu"]) for w in WHEEL_ORDER})
out = rpl["readings"][-1]
mu2 = out["mu_mean"]
slip2 = P.SLIP_CAL_REF * P.MU_REF / mu2
mu_s = sum(P.MU_REF * tread_window_factor(v["t_t"]) for v in out["wheels"].values()) / 4
slip_s = P.SLIP_CAL_REF * P.MU_REF / mu_s
print("frozen obs", PIT_OUT_SLIP_OBSERVED)
print("two-node mu", round(mu2,4), "slip", round(slip2,4), "err", round(abs(slip2-PIT_OUT_SLIP_OBSERVED),4))
print("surface  mu", round(mu_s,4), "slip", round(slip_s,4), "err", round(abs(slip_s-PIT_OUT_SLIP_OBSERVED),4))
# state at pit entry / stop
for ev in rpl["events"][-12:]:
    print("  ev", ev["time_s"], ev["text"][:110])

print("\nHISTORY ADVISOR FLIP")
ha = build_history_advisor_docs()
for key in ("cool_history", "hot_history"):
    d = ha[key]
    rr = execute_doc(d)
    snap = rr["final_pack"]
    adv = advise(snap, ha["upcoming_continuous"], cold_sets_left=1, history_label=key)
    print(key, "tt_mean", snap["t_t_mean"], "tc_mean", snap["t_c_mean"], "mu_mean", snap["mu_mean"], "->", adv["action"])
    print("   keep:", adv["forecast_keep"]["mu_entry_min"], adv["forecast_keep"]["mu_decay"], adv["forecast_keep"]["out_of_window_corners"])

print("\nMISSION PROFILES")
profiles = {
 "default": {},
 "cool30": {"cooling_extra_s": 30},
 "pace115_stay": {"pace": 1.15, "pit_action": "stay"},
 "pace90": {"pace": 0.9},
 "cool12_pace95": {"pace": 0.95, "cooling_extra_s": 12},
}
for label, ctrl in profiles.items():
    d = build_main_lap()
    if ctrl.get("cooling_extra_s"):
        for s in d["segments"]:
            if s["id"] == "COOL":
                s["duration_s"] += ctrl["cooling_extra_s"]
    c = {k: v for k, v in ctrl.items() if k != "cooling_extra_s"}
    rr = execute_doc(d, controls=c)
    mm = evaluate_mission(rr["readings"], 1.0, "done")
    print(f"{label:16s} score {mm['score']:5.1f} {mm['grade']:14s} comp {mm['compliance']:.3f} allwin {mm['all_window_corners']}")
