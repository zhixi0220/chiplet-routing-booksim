#!/usr/bin/env python3
"""Tier 1 Native gem5 + Garnet 3.0 Reproduction Runner for DFBM (IEEE HPCA 2026).

Runs DFBM Figs. 10, 11, 15, 16 natively on gem5 Garnet 3.0 (1-cycle & 2-cycle router
pipeline + VCT 5-flit data / 1-flit ctrl packets) and saves CSVs under
results/tier1_garnet_dsent/ for direct side-by-side comparison against BookSim 2.0.
"""

import csv
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GEM5_DIR = os.path.join(ROOT, "external", "gem5")
GEM5_BIN = os.path.join(GEM5_DIR, "build", "Garnet_standalone", "gem5.opt")
SYNTH_SCRIPT = os.path.join(GEM5_DIR, "configs", "example", "garnet_synth_traffic.py")
OUT_DIR = os.path.join(ROOT, "results", "tier1_garnet_dsent")
os.makedirs(OUT_DIR, exist_ok=True)

MAX_WORKERS = min(14, os.cpu_count() or 8)

TECHS = [
    ("MTR",  10),
    ("DeFT", 11),
    ("RC",   12),
    ("DFBM", 13),
]


def _run_garnet_once(job):
    meta, args_dict = job
    out_tmp = tempfile.mkdtemp(prefix="garnet_run_")
    cmd = [
        GEM5_BIN,
        "-d", out_tmp,
        SYNTH_SCRIPT,
        "--network=garnet",
        "--num-cpus=64",
        "--num-dirs=64",
        f"--topology={args_dict['topology']}",
        f"--chiplet-topo={args_dict['chiplet_topo']}",
        f"--routing-algorithm={args_dict['alg']}",
        f"--vcs-per-vnet={args_dict['vcs']}",
        f"--router-latency={args_dict.get('router_lat', 2)}",
        f"--link-latency={args_dict.get('link_lat', 1)}",
        f"--buffers-per-data-vc={args_dict.get('buf_data', 5)}",
        f"--buffers-per-ctrl-vc={args_dict.get('buf_ctrl', 4)}",
        f"--dfbm-cvndb-cap={args_dict.get('cvndb_cap', 8)}",
        f"--synthetic={args_dict['synthetic']}",
        f"--injectionrate={args_dict['rate']:.4f}",
        f"--inj-vnet={args_dict.get('inj_vnet', -1)}",
        f"--sim-cycles={args_dict.get('sim_cycles', 15000)}",
        "--sys-clock=1THz",
        "--ruby-clock=1THz",
        "--garnet-deadlock-threshold=50000",
    ]
    if args_dict.get("dedicated", False):
        cmd.append("--dfbm-dedicated")

    res = {
        "ok": False,
        "deadlock": False,
        "avg_plat": float("nan"),
        "avg_net_lat": float("nan"),
        "avg_q_lat": float("nan"),
        "avg_hops": float("nan"),
        "pkts_inj": 0,
        "pkts_rec": 0,
        "flits_rec": 0,
        "rec_rate": 0.0,
        "bypass_pkts": 0,
        "buffered_pkts": 0,
    }
    try:
        p = subprocess.run(cmd, cwd=GEM5_DIR, capture_output=True, text=True, timeout=90)
        stats_path = os.path.join(out_tmp, "stats.txt")
        if "Deadlock" in p.stderr or "deadlock" in p.stderr:
            res["deadlock"] = True
        if os.path.exists(stats_path):
            with open(stats_path) as f:
                txt = f.read()

            def _sf(key, default=float("nan")):
                m = re.search(rf"system\.ruby\.network\.{re.escape(key)}\s+([0-9.eE+-]+)", txt)
                return float(m.group(1)) if m else default

            def _si(key, default=0):
                m = re.search(rf"system\.ruby\.network\.{re.escape(key)}\s+([0-9]+)", txt)
                return int(m.group(1)) if m else default

            res["avg_plat"] = _sf("average_packet_latency")
            res["avg_net_lat"] = _sf("average_packet_network_latency")
            res["avg_q_lat"] = _sf("average_packet_queueing_latency")
            res["avg_hops"] = _sf("average_hops")
            res["pkts_inj"] = _si("packets_injected::total")
            res["pkts_rec"] = _si("packets_received::total")
            res["flits_rec"] = _si("flits_received::total")
            res["bypass_pkts"] = _si("dfbm_bypass_pkts")
            res["buffered_pkts"] = _si("dfbm_buffered_pkts")
            sim_c = args_dict.get("sim_cycles", 15000)
            res["rec_rate"] = res["pkts_rec"] / (64.0 * sim_c)
            if not math.isnan(res["avg_plat"]) and res["pkts_rec"] > 100 and res["avg_plat"] < 400.0:
                res["ok"] = True
    except subprocess.TimeoutExpired:
        res["deadlock"] = True
    finally:
        shutil.rmtree(out_tmp, ignore_errors=True)
    return meta, res


def run_zll_pipeline_comparison():
    print("\n=== Garnet vs BookSim Zero-Load Latency Calibration (1-cycle vs 2-cycle Router) ===")
    jobs = []
    for rlat in [1, 2]:
        for topo_name, topo_cls, ctopo in [
            ("uniform", "Chiplet_DFBM_Unif", "unif"),
            ("nonuniform", "Chiplet_DFBM_NonUnif", "nonunif"),
        ]:
            for tech, alg in TECHS:
                jobs.append((
                    (rlat, topo_name, tech),
                    dict(topology=topo_cls, chiplet_topo=ctopo, alg=alg, vcs=2,
                         router_lat=rlat, link_lat=1, synthetic="uniform_random",
                         rate=0.01, sim_cycles=12000),
                ))
    rows = []
    with ProcessPoolExecutor(max_workers=MAX_WORKERS) as ex:
        for (rlat, topo_name, tech), r in ex.map(_run_garnet_once, jobs):
            print(f"  ZLL rlat={rlat} {topo_name:10s} {tech:4s}: plat={r['avg_plat']:6.2f} "
                  f"(net={r['avg_net_lat']:5.2f}, q={r['avg_q_lat']:4.2f}, hops={r['avg_hops']:.2f}, "
                  f"bypass={r['bypass_pkts']}, buf={r['buffered_pkts']})")
            rows.append({
                "router_latency": rlat,
                "topology": topo_name,
                "technique": tech,
                "avg_plat": r["avg_plat"],
                "avg_net_lat": r["avg_net_lat"],
                "avg_q_lat": r["avg_q_lat"],
                "avg_hops": r["avg_hops"],
                "bypass_pkts": r["bypass_pkts"],
                "buffered_pkts": r["buffered_pkts"],
            })
    out_csv = os.path.join(OUT_DIR, "garnet_zll_pipeline.csv")
    with open(out_csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


def run_figs10_11():
    print("\n=== Garnet 3.0 DFBM Figs. 10 (Uniform 16 VL) & 11 (Non-Uniform 12 VL) ===")
    # DFBM Table 2: 2-cycle router, 1-cycle link, 5-flit data VCT, 3 VNs mixed (--inj-vnet=-1, avg 2.333 flits/pkt)
    # 0.01..0.11 pkt/node/cycle corresponds to ~0.023..0.257 flits/node/cycle!
    rates_unif = [0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.075, 0.09, 0.11]
    rates_nonunif = [0.01, 0.02, 0.03, 0.04, 0.05, 0.06, 0.075, 0.09]

    for tag, topo_cls, ctopo, rates, csv_name in [
        ("Fig10_Unif", "Chiplet_DFBM_Unif", "unif", rates_unif, "garnet_dfbm_fig10_uniform.csv"),
        ("Fig11_NonUnif", "Chiplet_DFBM_NonUnif", "nonunif", rates_nonunif, "garnet_dfbm_fig11_nonuniform.csv"),
    ]:
        jobs = []
        for synth in ["uniform_random", "shuffle"]:
            for vcs in [2, 4]:
                for tech, alg in TECHS:
                    for rate in rates:
                        jobs.append((
                            (synth, vcs, tech, rate),
                            dict(topology=topo_cls, chiplet_topo=ctopo, alg=alg, vcs=vcs,
                                 router_lat=2, link_lat=1, synthetic=synth, rate=rate,
                                 sim_cycles=10000),
                        ))
        rows = []
        with ProcessPoolExecutor(max_workers=MAX_WORKERS) as ex:
            for (synth, vcs, tech, rate), r in ex.map(_run_garnet_once, jobs):
                rows.append({
                    "traffic": synth,
                    "vcs_per_vn": vcs,
                    "technique": tech,
                    "rate": rate,
                    "avg_plat": r["avg_plat"],
                    "avg_net_lat": r["avg_net_lat"],
                    "avg_hops": r["avg_hops"],
                    "rec_rate": r["rec_rate"],
                    "bypass_pkts": r["bypass_pkts"],
                    "buffered_pkts": r["buffered_pkts"],
                    "ok": int(r["ok"]),
                })
        # Print summary per (synth, vcs, tech)
        for synth in ["uniform_random", "shuffle"]:
            for vcs in [2, 4]:
                for tech, _ in TECHS:
                    sub = [x for x in rows if x["traffic"] == synth and x["vcs_per_vn"] == vcs and x["technique"] == tech]
                    zll = sub[0]["avg_plat"]
                    sat = max([x["rate"] for x in sub if x["ok"] and x["avg_plat"] < 150.0], default=0.0)
                    max_rec = max([x["rec_rate"] for x in sub], default=0.0)
                    print(f"  {tag:13s} {synth:14s} {vcs}VC {tech:4s}: ZLL={zll:6.2f}  SatInj={sat:.3f}  MaxRec={max_rec:.4f}")
        with open(os.path.join(OUT_DIR, csv_name), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)


def run_figs15_16():
    print("\n=== Garnet 3.0 DFBM Fig. 15 (CVN-DB Capacity) & Fig. 16 (Shared vs Dedicated) ===")
    # Fig. 15: CVN-DB capacity sweep (2, 4, 6, 8, 12, Inf) under uniform_random at 2VC & 4VC
    caps = [2, 4, 6, 8, 12, 0]
    rates15 = [0.02, 0.04, 0.06, 0.075, 0.09, 0.11]
    jobs15 = []
    for vcs in [2, 4]:
        for cap in caps:
            for rate in rates15:
                jobs15.append((
                    (vcs, cap, rate),
                    dict(topology="Chiplet_DFBM_Unif", chiplet_topo="unif", alg=13, vcs=vcs,
                         router_lat=2, link_lat=1, synthetic="uniform_random", rate=rate,
                         cvndb_cap=cap, sim_cycles=10000),
                ))
    rows15 = []
    with ProcessPoolExecutor(max_workers=MAX_WORKERS) as ex:
        for (vcs, cap, rate), r in ex.map(_run_garnet_once, jobs15):
            label = "Infinite" if cap == 0 else str(cap)
            rows15.append({
                "vcs_per_vn": vcs,
                "cvndb_cap": label,
                "rate": rate,
                "avg_plat": r["avg_plat"],
                "rec_rate": r["rec_rate"],
                "bypass_pkts": r["bypass_pkts"],
                "buffered_pkts": r["buffered_pkts"],
                "ok": int(r["ok"]),
            })
    for vcs in [2, 4]:
        for cap in caps:
            label = "Infinite" if cap == 0 else str(cap)
            sub = [x for x in rows15 if x["vcs_per_vn"] == vcs and x["cvndb_cap"] == label]
            lat_075 = [x["avg_plat"] for x in sub if abs(x["rate"] - 0.075) < 1e-4][0]
            max_rec = max([x["rec_rate"] for x in sub], default=0.0)
            tot_b = sum(x["buffered_pkts"] for x in sub)
            tot_p = sum(x["bypass_pkts"] + x["buffered_pkts"] for x in sub)
            buf_pct = 100.0 * tot_b / max(1, tot_p)
            print(f"  Fig15 {vcs}VC cap={label:8s}: Lat@0.075={lat_075:6.2f}  MaxRec={max_rec:.4f}  CVNDB_BufShare={buf_pct:.1f}%")
    with open(os.path.join(OUT_DIR, "garnet_dfbm_fig15_cvndb_cap.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows15[0].keys()))
        w.writeheader()
        w.writerows(rows15)

    # Fig. 16: Shared CVN-DB (cap=8) vs Dedicated per-VN (cap=8 -> ~2/VN)
    rates16 = [0.01, 0.03, 0.05, 0.07, 0.09, 0.11]
    jobs16 = []
    for vcs in [2, 4]:
        for mode, ded in [("Share", False), ("Dedicated", True)]:
            for rate in rates16:
                jobs16.append((
                    (f"{vcs}VCs-{mode}", vcs, mode, rate),
                    dict(topology="Chiplet_DFBM_Unif", chiplet_topo="unif", alg=13, vcs=vcs,
                         router_lat=2, link_lat=1, synthetic="uniform_random", rate=rate,
                         cvndb_cap=8, dedicated=ded, sim_cycles=10000),
                ))
    rows16 = []
    with ProcessPoolExecutor(max_workers=MAX_WORKERS) as ex:
        for (label, vcs, mode, rate), r in ex.map(_run_garnet_once, jobs16):
            rows16.append({
                "config": label,
                "vcs_per_vn": vcs,
                "mode": mode,
                "rate": rate,
                "avg_plat": r["avg_plat"],
                "rec_rate": r["rec_rate"],
                "bypass_pkts": r["bypass_pkts"],
                "buffered_pkts": r["buffered_pkts"],
                "ok": int(r["ok"]),
            })
    for label in ["2VCs-Share", "2VCs-Dedicated", "4VCs-Share", "4VCs-Dedicated"]:
        sub = [x for x in rows16 if x["config"] == label]
        zll = sub[0]["avg_plat"]
        max_rec = max([x["rec_rate"] for x in sub], default=0.0)
        print(f"  Fig16 {label:15s}: ZLL={zll:6.2f}  MaxRec={max_rec:.4f}")
    with open(os.path.join(OUT_DIR, "garnet_dfbm_fig16_shared_vs_ded.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows16[0].keys()))
        w.writeheader()
        w.writerows(rows16)


if __name__ == "__main__":
    t0 = time.time()
    run_zll_pipeline_comparison()
    run_figs10_11()
    run_figs15_16()
    print(f"\nALL GARNET 3.0 DFBM EXPERIMENTS COMPLETED in {time.time() - t0:.1f}s")
