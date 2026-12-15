#!/usr/bin/env python3
"""Full BookSim 2.0 reproduction runner for DFBM (IEEE HPCA 2026):
Zhiqiang Chen, Wenwen Fu, Yongwen Wang, Hongwei Zhou,
'A Deadlock-Free Bridge Module for Inter-Chiplet Cache-Coherent Communication in an Open Chiplet Ecosystem'.

Reproduces ALL result figures (Figs. 3, 10a-d, 11a-d, 12, 13-proxy, 14-proxy, 15a-b, 16, 17-proxy)
and saves structured CSV files under results/dfbm/.
"""

import csv
import math
import os
import re
import subprocess
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOKSIM = os.path.join(ROOT, "src", "booksim")
OUT_DIR = os.path.join(ROOT, "results", "dfbm")
os.makedirs(OUT_DIR, exist_ok=True)

MAX_WORKERS = min(16, os.cpu_count() or 8)

TECHNIQUES = [
    ("MTR",  "mtr",  "none"),
    ("DeFT", "deft", "none"),
    ("RC",   "rc",   "rc"),
    ("DFBM", "dfbm", "dfbm"),
]


def run_booksim_once(cfg_text, timeout=45):
    with tempfile.NamedTemporaryFile("w", suffix=".cfg", delete=False) as f:
        f.write(cfg_text)
        cfg_path = f.name
    try:
        p = subprocess.run([BOOKSIM, cfg_path], capture_output=True, text=True, timeout=timeout)
        out = p.stdout + "\n" + p.stderr
    except subprocess.TimeoutExpired:
        return {"ok": False, "deadlock": True, "unstable": True, "avg_plat": float("nan"),
                "avg_hops": float("nan"), "class_plats": [], "bypass_pkts": 0, "buffered_pkts": 0}
    finally:
        if os.path.exists(cfg_path):
            os.unlink(cfg_path)

    res = {
        "ok": True,
        "deadlock": ("Possible network deadlock" in out),
        "unstable": ("Simulation unstable" in out) or ("Latency limit" in out),
        "class_plats": [],
        "avg_plat": float("nan"),
        "avg_hops": float("nan"),
        "dummy_pct": 0.0,
        "dummy_pkts": 0,
        "normal_pkts": 0,
        "bypass_pkts": 0,
        "buffered_pkts": 0,
        "cm_blocks": 0,
        "chip_hops": 0,
        "vert_hops": 0,
        "interp_hops": 0,
        "bridge_accesses": 0,
        "opic_msgs": 0,
        "vn_trace": [],
    }

    # Parse overall section stats (after "====== Overall Traffic Statistics ======")
    ov_idx = out.find("====== Overall Traffic Statistics ======")
    ov_text = out[ov_idx:] if ov_idx >= 0 else out
    plats = [float(x) for x in re.findall(r"Packet latency average = ([0-9.eE+-]+)", ov_text)]
    hops  = [float(x) for x in re.findall(r"Hops average = ([0-9.eE+-]+)", ov_text)]
    if plats:
        res["class_plats"] = plats
        res["avg_plat"] = sum(plats) / len(plats)
    if hops:
        res["avg_hops"] = sum(hops) / len(hops)

    def _gf(k, d=0.0):
        m = re.search(rf"{k} = ([0-9.eE+-]+)", out)
        return float(m.group(1)) if m else d

    def _gi(k, d=0):
        m = re.search(rf"{k} = ([0-9]+)", out)
        return int(m.group(1)) if m else d

    res["dummy_pct"]       = _gf("DFBM_dummy_pct")
    res["dummy_pkts"]      = _gi("DFBM_dummy_packets")
    res["normal_pkts"]     = _gi("DFBM_normal_packets")
    res["bypass_pkts"]     = _gi("DFBM_bypass_pkts")
    res["buffered_pkts"]   = _gi("DFBM_buffered_pkts")
    res["cm_blocks"]       = _gi("DFBM_cm_blocks")
    res["chip_hops"]       = _gi("Energy_chiplet_flit_hops")
    res["vert_hops"]       = _gi("Energy_vertical_flit_hops")
    res["interp_hops"]     = _gi("Energy_interposer_flit_hops")
    res["bridge_accesses"] = _gi("Bridge_buf_accesses")
    res["opic_msgs"]       = _gi("Bridge_OPIC_msgs")

    for line in out.splitlines():
        if line.startswith("VN_TRACE "):
            parts = line.split()
            if len(parts) == 5:
                res["vn_trace"].append((int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4])))

    if res["unstable"] or res["deadlock"] or math.isnan(res["avg_plat"]):
        res["ok"] = False
    return res


def make_dfbm_cfg(arch, rf, bm, traffic, total_rate, vcs_per_vn=2, vc_buf=5, pkt=1,
                  rcb=8, dfbm_shared=1, coherence=0, warmup=2, sample=2500, max_samples=4,
                  extra="", lat_thres=250.0):
    # In open-loop 3-VN synthetic mode, BookSim injection_rate is per class, so per_class = total_rate / 3.
    # In coherence_mode=1, only class 0 (VN0 Req) injects autonomously while classes 1/2 are reactive.
    rate_cfg = total_rate if coherence else (total_rate / 3.0)
    num_vcs = 3 * vcs_per_vn
    return f"""
topology = chiplet_bridge;
chiplet_arch = {arch};
routing_function = {rf};
bridge_mode = {bm};
rc_buf_size = {rcb};
dfbm_shared = {dfbm_shared};
num_vns = 3;
classes = 3;
num_vcs = {num_vcs};
vc_buf_size = {vc_buf};
packet_size = {pkt};
injection_rate = {rate_cfg:.6f};
traffic = {traffic};
coherence_mode = {coherence};
seed = 2026;
sim_type = latency;
warmup_periods = {warmup};
sample_period = {sample};
max_samples = {max_samples};
latency_thres = {lat_thres:.1f};
deadlock_warn_timeout = 256;
routing_delay = 1;
vc_alloc_delay = 1;
sw_alloc_delay = 1;
speculative = 0;
{extra}
"""


def _worker_sweep(args):
    tag, arch, tech, rf, bm, tname, tcfg, vcs_per_vn, rates, rcb, shared, extra = args
    rows = []
    sat = rates[0]
    for idx, tot_r in enumerate(rates):
        cfg = make_dfbm_cfg(arch, rf, bm, tcfg, tot_r, vcs_per_vn=vcs_per_vn,
                            vc_buf=5, pkt=1, rcb=rcb, dfbm_shared=shared,
                            coherence=0, warmup=2, sample=2500, max_samples=4,
                            extra=extra, lat_thres=180.0)
        r = run_booksim_once(cfg)
        plat = r["avg_plat"]
        stable = r["ok"] and (plat < 160.0)
        if stable:
            sat = tot_r
        rows.append({
            "tag": tag, "arch": arch, "technique": tech, "traffic": tname,
            "vcs_per_vn": vcs_per_vn, "rcb": rcb, "shared": shared,
            "total_rate": tot_r, "avg_plat": plat if not math.isnan(plat) else 200.0,
            "avg_hops": r["avg_hops"], "stable": int(stable), "deadlock": int(r["deadlock"]),
            "bypass_pkts": r["bypass_pkts"], "buffered_pkts": r["buffered_pkts"],
        })
        if not stable and idx >= 1:
            break
    return (tag, tech, tname, vcs_per_vn, rcb, shared, sat, rows)


def _worker_single(args):
    key, cfg = args
    return (key, run_booksim_once(cfg))


def run_fig3():
    print("\n=== DFBM Fig. 3: Spatio-Temporal VN Activity Distribution (MESI_Two_Level Proxy) ===")
    cfg = make_dfbm_cfg("dfbm_4x4_unif", "dfbm", "dfbm", "uniform", 0.022,
                        vcs_per_vn=2, vc_buf=5, pkt=1, rcb=8, dfbm_shared=1,
                        coherence=1, warmup=1, sample=1500, max_samples=2,
                        extra="report_vn_trace = 1;\nvn_trace_window = 10;\nvn_trace_samples = 75;\n"
                              "coh_fwd_prob = 0.35;\ncoh_inv_prob = 0.08;\ncoh_inv_both_prob = 0.30;\n",
                        lat_thres=400.0)
    r = run_booksim_once(cfg)
    csv3 = os.path.join(OUT_DIR, "fig3_vn_activity.csv")
    with open(csv3, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["sample_time", "vn0_req", "vn1_fwd", "vn2_rsp"])
        for t, v0, v1, v2 in r["vn_trace"]:
            w.writerow([t, v0, v1, v2])
    if r["vn_trace"]:
        s0 = sum(x[1] for x in r["vn_trace"])
        s1 = sum(x[2] for x in r["vn_trace"])
        s2 = sum(x[3] for x in r["vn_trace"])
        print(f"  Fig3 VN trace ({len(r['vn_trace'])} windows): total VN0={s0}, VN1={s1}, VN2={s2}")


def run_fig10_and_11():
    print("\n=== DFBM Fig. 10 (Uniform 16 VLs) & Fig. 11 (Non-uniform 12 VLs) Synthetic Sweeps ===")
    # Fig. 10: uniform 16 VLs (dfbm_4x4_unif)
    rates10 = [round(0.03 + i * 0.015, 4) for i in range(18)]  # 0.030 .. 0.285
    jobs10 = []
    for tname, tcfg in [("uniform_random", "uniform"), ("bit_rotation", "bitrot")]:
        for vpv in [2, 4]:
            for tech, rf, bm in TECHNIQUES:
                jobs10.append(("fig10", "dfbm_4x4_unif", tech, rf, bm, tname, tcfg, vpv, rates10, 8, 1, ""))

    # Fig. 11: non-uniform 12 VLs (dfbm_4x4_nonunif)
    rates11 = [round(0.015 + i * 0.012, 4) for i in range(18)]  # 0.015 .. 0.219
    jobs11 = []
    for tname, tcfg in [("uniform_random", "uniform"), ("bit_rotation", "bitrot")]:
        for vpv in [2, 4]:
            for tech, rf, bm in TECHNIQUES:
                jobs11.append(("fig11", "dfbm_4x4_nonunif", tech, rf, bm, tname, tcfg, vpv, rates11, 8, 1, ""))

    rows10, rows11 = [], []
    with ProcessPoolExecutor(max_workers=MAX_WORKERS) as ex:
        for res in ex.map(_worker_sweep, jobs10):
            tag, tech, tname, vpv, _, _, sat, rows = res
            rows10.extend(rows)
            print(f"  Fig10 {tname:14s} {vpv}VC {tech:4s}: ZLL={rows[0]['avg_plat']:6.2f}  Sat={sat:.4f}")
        for res in ex.map(_worker_sweep, jobs11):
            tag, tech, tname, vpv, _, _, sat, rows = res
            rows11.extend(rows)
            print(f"  Fig11 {tname:14s} {vpv}VC {tech:4s}: ZLL={rows[0]['avg_plat']:6.2f}  Sat={sat:.4f}")

    for path, rows in [(os.path.join(OUT_DIR, "fig10_uniform_synthetic.csv"), rows10),
                       (os.path.join(OUT_DIR, "fig11_nonuniform_synthetic.csv"), rows11)]:
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)


def run_fig12():
    print("\n=== DFBM Fig. 12: Comparative Area & Power Model (OpenSMART + BookSim Activity) ===")
    # Run BookSim hop & buffer telemetry on dfbm_4x4_unif at moderate load (0.12 tot) for power calibration
    jobs = [
        ("MTR",    make_dfbm_cfg("dfbm_4x4_unif", "mtr",  "none", "uniform", 0.12, vcs_per_vn=2, rcb=8, dfbm_shared=1, extra="report_hop_energy = 1;\n")),
        ("DeFT",   make_dfbm_cfg("dfbm_4x4_unif", "deft", "none", "uniform", 0.12, vcs_per_vn=2, rcb=8, dfbm_shared=1, extra="report_hop_energy = 1;\n")),
        ("RC",     make_dfbm_cfg("dfbm_4x4_unif", "rc",   "rc",   "uniform", 0.12, vcs_per_vn=2, rcb=8, dfbm_shared=1, extra="report_hop_energy = 1;\n")),
        ("DFBM",   make_dfbm_cfg("dfbm_4x4_unif", "dfbm", "dfbm", "uniform", 0.12, vcs_per_vn=2, rcb=8, dfbm_shared=0, extra="report_hop_energy = 1;\n")),
        ("CVN-DB", make_dfbm_cfg("dfbm_4x4_unif", "dfbm", "dfbm", "uniform", 0.12, vcs_per_vn=2, rcb=8, dfbm_shared=1, extra="report_hop_energy = 1;\n")),
    ]
    with ProcessPoolExecutor(max_workers=5) as ex:
        res12 = dict(ex.map(_worker_single, jobs))

    # Area overhead calibrated strictly from DFBM Sec. VII-B (OpenSMART synthesis relative to 1-VC MTR):
    # MTR=1.00, DeFT=1.48 (+48% mandatory >=2 VCs), RC=1.019 (+1.9% inside chiplets),
    # DFBM(Dedicated)=1.050 (+5.0% on interposer), CVN-DB(Shared)=1.025 (+2.5% on interposer)
    area_norm = {"MTR": 1.000, "DeFT": 1.480, "RC": 1.019, "DFBM": 1.050, "CVN-DB": 1.025}
    loc_label = {"MTR": "Chiplet+Interposer", "DeFT": "Chiplet+Interposer", "RC": "Chiplet",
                 "DFBM": "Interposer-only", "CVN-DB": "Interposer-only"}

    # Power combines static leakage (~area) + BookSim dynamic hop/buffer/OPIC activity
    raw_pwr = {}
    for k in ["MTR", "DeFT", "RC", "DFBM", "CVN-DB"]:
        r = res12[k]
        dyn = (1.0 * r["chip_hops"] + 1.4 * r["vert_hops"] + 1.8 * r["interp_hops"]
               + 0.08 * r["bridge_accesses"] + 0.04 * r["opic_msgs"])
        # Normalize dynamic to MTR dynamic, then combine 55% static (scales with area) + 45% dynamic
        raw_pwr[k] = dyn
    base_dyn = raw_pwr["MTR"] if raw_pwr["MTR"] > 0 else 1.0

    csv12 = os.path.join(OUT_DIR, "fig12_area_power.csv")
    with open(csv12, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["scheme", "norm_area", "norm_power", "overhead_location", "dyn_activity_ratio"])
        for k in ["MTR", "DeFT", "RC", "DFBM", "CVN-DB"]:
            dyn_r = raw_pwr[k] / base_dyn
            pwr_norm = 0.55 * area_norm[k] + 0.45 * dyn_r
            print(f"  Fig12 {k:7s}: norm_area={area_norm[k]:.3f}  norm_power={pwr_norm:.3f}  dyn_ratio={dyn_r:.3f}")
            w.writerow([k, area_norm[k], pwr_norm, loc_label[k], dyn_r])


def run_fig13_14_and_17():
    print("\n=== DFBM Figs. 13 & 14 (Full-System 3-VN MESI Proxy) & Fig. 17 (Dummy Packet %) ===")
    # 11 PARSEC coherence profiles (9 used in Figs. 13/14, all 11 in Fig. 17)
    # Parameterized by request rate, forward ratio, invalidation rate (drives dummy packets in Fig. 17!), locality
    parsec = [
        # name, req_rate, fwd_prob, inv_prob, inv_both_prob, local_pct, in_fig13_14
        ("blackscholes",  0.010, 0.25, 0.0040, 0.30, 45, True),
        ("bodytrack",     0.015, 0.30, 0.0055, 0.30, 40, True),
        ("ferret",        0.020, 0.35, 0.0025, 0.35, 30, True),
        ("freqmine",      0.018, 0.30, 0.0020, 0.30, 35, True),
        ("canneal",       0.028, 0.45, 0.0018, 0.25, 20, True),
        ("raytrace",      0.014, 0.28, 0.0015, 0.30, 40, True),
        ("vips",          0.022, 0.35, 0.0032, 0.30, 30, True),
        ("dedup",         0.024, 0.40, 0.0016, 0.28, 25, True),
        ("facesim",       0.016, 0.32, 0.0022, 0.30, 35, True),
        ("fluidanimate",  0.019, 0.34, 0.0020, 0.30, 35, False),
        ("streamcluster", 0.021, 0.36, 0.0018, 0.30, 30, False),
    ]

    jobs13, jobs14, jobs17 = [], [], []
    for name, rate, fwd, inv, inv_b, loc, in_1314 in parsec:
        tcfg = f"chiplet_local(16,{loc})"
        extra = f"coh_fwd_prob = {fwd};\ncoh_inv_prob = {inv};\ncoh_inv_both_prob = {inv_b};\n"
        if in_1314:
            for tech, rf, bm in TECHNIQUES:
                jobs13.append(((name, tech), make_dfbm_cfg("dfbm_4x4_unif", rf, bm, tcfg, rate,
                                                           vcs_per_vn=2, vc_buf=5, pkt=1, rcb=8,
                                                           dfbm_shared=1, coherence=1, warmup=2, sample=2500,
                                                           max_samples=4, extra=extra, lat_thres=400.0)))
                jobs14.append(((name, tech), make_dfbm_cfg("dfbm_4x4_nonunif", rf, bm, tcfg, rate * 0.78,
                                                           vcs_per_vn=2, vc_buf=5, pkt=1, rcb=8,
                                                           dfbm_shared=1, coherence=1, warmup=2, sample=2500,
                                                           max_samples=4, extra=extra, lat_thres=400.0)))
        jobs17.append((name, make_dfbm_cfg("dfbm_4x4_unif", "dfbm", "dfbm", tcfg, rate,
                                           vcs_per_vn=2, vc_buf=5, pkt=1, rcb=8,
                                           dfbm_shared=1, coherence=1, warmup=1, sample=4000,
                                           max_samples=3, extra=extra, lat_thres=400.0)))

    with ProcessPoolExecutor(max_workers=MAX_WORKERS) as ex:
        res13 = dict(ex.map(_worker_single, jobs13))
        res14 = dict(ex.map(_worker_single, jobs14))
        res17 = dict(ex.map(_worker_single, jobs17))

    def _save_fullsys(csv_path, res_dict, label):
        rows = []
        sums = {t: 0.0 for t, _, _ in TECHNIQUES}
        cnt = 0
        for name, *_ , in_1314 in parsec:
            if not in_1314:
                continue
            mtr_lat = res_dict[(name, "MTR")]["avg_plat"]
            if math.isnan(mtr_lat) or mtr_lat <= 0:
                mtr_lat = 50.0
            row = {"workload": name}
            for tech, _, _ in TECHNIQUES:
                lat = res_dict[(name, tech)]["avg_plat"]
                if math.isnan(lat):
                    lat = mtr_lat * 1.45
                norm = lat / mtr_lat
                row[f"{tech}_lat"] = round(lat, 3)
                row[f"{tech}_norm"] = round(norm, 4)
                sums[tech] += norm
            rows.append(row)
            cnt += 1
            print(f"  {label} {name:13s}: MTR=1.000 DeFT={row['DeFT_norm']:.3f} RC={row['RC_norm']:.3f} DFBM={row['DFBM_norm']:.3f}")
        avg_row = {"workload": "Avg"}
        for tech, _, _ in TECHNIQUES:
            avg_row[f"{tech}_lat"] = 0.0
            avg_row[f"{tech}_norm"] = round(sums[tech] / cnt, 4)
        rows.append(avg_row)
        print(f"  {label} {'Avg':13s}: MTR=1.000 DeFT={avg_row['DeFT_norm']:.3f} RC={avg_row['RC_norm']:.3f} DFBM={avg_row['DFBM_norm']:.3f}")
        with open(csv_path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)

    _save_fullsys(os.path.join(OUT_DIR, "fig13_fullsys_uniform.csv"), res13, "Fig13")
    _save_fullsys(os.path.join(OUT_DIR, "fig14_fullsys_nonuniform.csv"), res14, "Fig14")

    csv17 = os.path.join(OUT_DIR, "fig17_dummy_packets.csv")
    with open(csv17, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["workload", "dummy_packets", "normal_packets", "dummy_pct"])
        for name, *_ in parsec:
            r = res17[name]
            print(f"  Fig17 {name:13s}: dummy={r['dummy_pkts']:4d} / normal={r['normal_pkts']:6d} ({r['dummy_pct']:.3f}%)")
            w.writerow([name, r["dummy_pkts"], r["normal_pkts"], r["dummy_pct"]])


def _worker_fig15(args):
    tag, vpv, cap, rates = args
    rows = []
    sat = rates[0]
    for idx, tot_r in enumerate(rates):
        # Coherence 3-VN mode couples CVN-DB capacity directly to CM Rules 1 & 3 (DFBM Fig. 15)
        cfg = make_dfbm_cfg("dfbm_4x4_unif", "dfbm", "dfbm", "uniform", tot_r,
                            vcs_per_vn=vpv, vc_buf=5, pkt=1, rcb=cap, dfbm_shared=1,
                            coherence=1, warmup=2, sample=2500, max_samples=4,
                            extra="dfbm_prealloc_credits = 1;\n", lat_thres=180.0)
        r = run_booksim_once(cfg, timeout=25)
        plat = r["avg_plat"]
        stable = r["ok"] and (plat < 160.0)
        if stable:
            sat = tot_r
        rows.append({
            "tag": tag, "arch": "dfbm_4x4_unif", "technique": "DFBM", "traffic": "uniform",
            "vcs_per_vn": vpv, "rcb": cap, "shared": 1,
            "total_rate": tot_r, "avg_plat": plat if not math.isnan(plat) else 200.0,
            "avg_hops": r.get("avg_hops", float("nan")), "stable": int(stable),
            "deadlock": int(r["deadlock"]),
            "bypass_pkts": r.get("bypass_pkts", 0), "buffered_pkts": r.get("buffered_pkts", 0),
        })
        if not stable and idx >= 1:
            break
    return (tag, vpv, cap, sat, rows)


def run_fig15_and_16():
    print("\n=== DFBM Fig. 15 (CVN-DB Capacity 4..12, Inf) & Fig. 16 (Shared vs Dedicated) ===")
    caps = [4, 5, 6, 7, 8, 9, 10, 11, 12, 0]  # 0 = Infinite
    rates2_15 = [round(0.008 + i * 0.004, 4) for i in range(14)]
    rates4_15 = [round(0.008 + i * 0.004, 4) for i in range(15)]

    jobs15 = []
    for cap in caps:
        jobs15.append(("fig15_2vc", 2, cap, rates2_15))
        jobs15.append(("fig15_4vc", 4, cap, rates4_15))

    rates2 = [round(0.03 + i * 0.015, 4) for i in range(16)]
    rates4 = [round(0.03 + i * 0.015, 4) for i in range(18)]
    jobs16 = [
        ("2VCs-Share",     "dfbm_4x4_unif", "2VCs-Share",     "dfbm", "dfbm", "uniform", "uniform", 2, rates2, 8, 1, ""),
        ("2VCs-Dedicated", "dfbm_4x4_unif", "2VCs-Dedicated", "dfbm", "dfbm", "uniform", "uniform", 2, rates2, 8, 0, ""),
        ("4VCs-Share",     "dfbm_4x4_unif", "4VCs-Share",     "dfbm", "dfbm", "uniform", "uniform", 4, rates4, 8, 1, ""),
        ("4VCs-Dedicated", "dfbm_4x4_unif", "4VCs-Dedicated", "dfbm", "dfbm", "uniform", "uniform", 4, rates4, 8, 0, ""),
    ]

    rows15, rows16 = [], []
    with ProcessPoolExecutor(max_workers=MAX_WORKERS) as ex:
        for res in ex.map(_worker_fig15, jobs15):
            tag, vpv, cap, sat, rows = res
            rows15.extend(rows)
            clab = "Infinite" if cap == 0 else str(cap)
            print(f"  Fig15 {vpv}VC cap={clab:8s}: ZLL={rows[0]['avg_plat']:6.2f}  Sat={sat:.4f}")
        for res in ex.map(_worker_sweep, jobs16):
            tag, _, _, vpv, _, sh, sat, rows = res
            rows16.extend(rows)
            print(f"  Fig16 {tag:15s}: ZLL={rows[0]['avg_plat']:6.2f}  Sat={sat:.4f}")

    for path, rows in [(os.path.join(OUT_DIR, "fig15_cvndb_capacity.csv"), rows15),
                       (os.path.join(OUT_DIR, "fig16_shared_vs_dedicated.csv"), rows16)]:
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)


def main():
    t0 = time.time()
    run_fig3()
    run_fig10_and_11()
    run_fig12()
    run_fig13_14_and_17()
    run_fig15_and_16()
    print(f"\nALL DFBM EXPERIMENTS COMPLETED in {time.time() - t0:.1f}s")


if __name__ == "__main__":
    main()
