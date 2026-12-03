import sys
sys.path.insert(0, "/workspace")
from tirelab import params as P
from tirelab.runner import Runner, execute_doc
from tirelab.tires import WHEEL_ORDER, tread_window_factor
from tirelab.track import seg, cold_double_hairpin_segments, continuous_corner_segments
from tirelab.advisor import advise

def run_seq(segments, initial=(30, 30), measured=()):
    doc = {"title": "tune", "segments": segments, "initial": {"t_t": initial[0], "t_c": initial[1]},
           "measured_entries": list(measured), "controls_default": {"pit_action": "stay"},
           "cold_sets_available": 1}
    r = Runner(doc, controls={"pit_action": "stay"})
    r.run_to_end()
    return r

def slip_gap(reading):
    mu2 = reading["mu_mean"]
    s2 = P.SLIP_CAL_REF * P.MU_REF / mu2
    mu_s = sum(P.MU_REF * tread_window_factor(v["t_t"]) for v in reading["wheels"].values()) / 4
    ss = P.SLIP_CAL_REF * P.MU_REF / mu_s
    return s2, ss

print("### PIT variants: seek mean Tt~90-100, Tc~105-120, slip gap>=0.015")
def pit_seq(cool_back_s, extra_c_passes, stop_s=12, c_slip=0.05):
    s = [
        seg("OUT", "out", "straight", 10, 18, slip=0.02, accel_g=0.5),
        seg("H1", "h1", "hairpin", 6, 9, slip=0.20, lat_g=1.6, direction=1),
        seg("L12", "link", "link", 4, 12, slip=0.06, lat_g=0.5, direction=1),
        seg("H2", "h2", "hairpin", 7, 8.5, slip=0.24, lat_g=1.8, direction=1),
        seg("CS", "short cool", "cooling", 8, 28, slip=0.01),
        seg("CA", "C in", "continuous", 14, 26, slip=c_slip, lat_g=1.25, direction=-1, corner_key="C"),
        seg("CB", "C mid", "continuous", 8, 24, slip=c_slip+0.005, lat_g=1.30, direction=-1, corner_key="C"),
    ]
    for k in range(extra_c_passes):
        s.append(seg(f"CX{k}A", "C extra in", "continuous", 14, 26, slip=c_slip, lat_g=1.25, direction=-1, corner_key="C"))
        s.append(seg(f"CX{k}B", "C extra mid", "continuous", 8, 24, slip=c_slip+0.005, lat_g=1.30, direction=-1, corner_key="C"))
    s.append(seg("CBACK", "cool back", "cooling", cool_back_s, 32, slip=0.01))
    s += [
        seg("PIT_IN", "pit in", "pit_lane", 8, 16, slip=0.02),
        seg("PIT", "stop", "pit", stop_s, 0.0),
        seg("OUT_S", "out straight", "straight", 8, 16, slip=0.02, accel_g=0.5),
        seg("OUT_H", "out hairpin", "hairpin", 6, 10, slip=0.18, lat_g=1.5, direction=1),
    ]
    return s

for cb in (0, 6, 12):
    for extra in (0, 1, 2):
        seq = pit_seq(cb, extra)
        r = run_seq(seq, measured=("OUT_H",))
        out = r.readings[-1]
        tt = [out["wheels"][w]["t_t"] for w in WHEEL_ORDER]
        tc = [out["wheels"][w]["t_c"] for w in WHEEL_ORDER]
        s2, ss = slip_gap(out)
        print(f"coolBack={cb:2d} extraC={extra} | Tt[{min(tt):.0f}-{max(tt):.0f}] mean{sum(tt)/4:.1f} "
              f"Tc[{min(tc):.0f}-{max(tc):.0f}] mean{sum(tc)/4:.1f} | slip2={s2:.4f} surf={ss:.4f} gap={abs(s2-ss):.4f}")

print("\n### LONG HOT HISTORY advisor flip candidates")
def long_hot(cycles):
    s = []
    for k in range(cycles):
        s += cold_double_hairpin_segments()  # ids H1,L12,H2,POST(18s cool-ish straight)
        s += [seg(f"CC{k}A", "C", "continuous", 14, 26, slip=0.05, lat_g=1.25, direction=-1, corner_key="C"),
              seg(f"CC{k}B", "C", "continuous", 8, 24, slip=0.055, lat_g=1.30, direction=-1, corner_key="C")]
    s.append(seg("FIN_COOL", "short cool", "cooling", 8, 28, slip=0.01))
    return s
upcoming = continuous_corner_segments(repeat=1)
for cyc in (1, 2, 3):
    r = run_seq(long_hot(cyc))
    snap = r.pack.snapshot()
    adv = advise(snap, upcoming, 1)
    print(f"cycles={cyc} ttMean={snap['t_t_mean']:.1f} tcMean={snap['t_c_mean']:.1f} muMean={snap['mu_mean']:.3f} -> {adv['action']} "
          f"decay={adv['forecast_keep']['mu_decay']} minMu={adv['forecast_keep']['mu_entry_min']}")

print("\n### COOL HISTORY baseline")
from tirelab.scenarios import build_history_advisor_docs
ha = build_history_advisor_docs()
r = execute_doc(ha["cool_history"])
snap = r["final_pack"]
adv = advise(snap, upcoming, 1)
print("cool", snap["t_t_mean"], snap["t_c_mean"], "->", adv["action"])

print("\n### HEAT STOP 900s settle")
hs_seq = [seg("HEAT", "heat", "hairpin", 20, 10, slip=0.22, lat_g=1.4, direction=1),
          seg("STOP", "stop", "pit", 900, 0.0)]
r = run_seq(hs_seq)
hist = r.history
post = [h for h in hist if h["t"] >= 20]
tts = next((h["t"] for h in post if abs(h["t_t_mean"]-25) <= 3), None)
tcs = next((h["t"] for h in post if abs(h["t_c_mean"]-25) <= 3), None)
print("settle tt/tc:", tts, tcs, "last:", hist[-1]["t_t_mean"], hist[-1]["t_c_mean"])
if tts:
    at = min(post, key=lambda h: abs(h["t"]-tts))
    print("at tt settle: tc resid", round(at["t_c_mean"]-25,2), "lag", (tcs-tts) if tcs else None)
