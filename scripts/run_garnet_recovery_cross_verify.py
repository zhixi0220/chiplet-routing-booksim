#!/usr/bin/env python3
"""
Native gem5 Garnet 3.0 Cross-Simulator Verification (Targeted 52-run Calibration)
Uses prebuilt external/gem5/build/Garnet_standalone/gem5.opt to directly quantify:
  1. 8x8 Mesh (Mesh_XY): router_lat = 1, 2, 3 across uniform_random & transpose
     (exact 1-cycle Garnet vs BookSim IQRouter pipeline latency & saturation shift).
  2. 4x(4x4) Chiplet Interposer (Chiplet_DFBM_Unif): MTR(10), DeFT(11), RC(12), DFBM(13)
     at router_lat = 1 (Steered Bubble Fig. 7 exact) across uniform_random.
  3. Link-Latency Scaling (link_lat = 1, 6, 12 cycles, bit_reverse, rate=0.05)
     (cross-verifying IPDR Fig. 16 latency scaling on native Garnet 3.0).
"""

import csv
import os
import re
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GEM5_DIR = ROOT / "external" / "gem5"
GEM5_BIN = GEM5_DIR / "build" / "Garnet_standalone" / "gem5.opt"
SYNTH_SCRIPT = GEM5_DIR / "configs" / "example" / "garnet_synth_traffic.py"
OUT_DIR = ROOT / "results" / "deadlock_recovery_calibration"
OUT_DIR.mkdir(parents=True, exist_ok=True)
WORKERS = min(8, os.cpu_count() or 4)


def run_garnet_job(job):
    meta, args = job
    out_tmp = tempfile.mkdtemp(prefix="garnet_l3_")
    cmd = [
        str(GEM5_BIN), "-d", out_tmp, str(SYNTH_SCRIPT),
        "--network=garnet",
        "--num-cpus=64", "--num-dirs=64",
        f"--topology={args['topology']}",
        f"--routing-algorithm={args['alg']}",
        f"--vcs-per-vnet={args['vcs']}",
        f"--router-latency={args['router_lat']}",
        f"--link-latency={args['link_lat']}",
        f"--buffers-per-data-vc={args.get('buf_data', 5)}",
        f"--buffers-per-ctrl-vc={args.get('buf_ctrl', 4)}",
        f"--synthetic={args['synthetic']}",
        f"--injectionrate={args['rate']:.4f}",
        f"--inj-vnet={args.get('inj_vnet', -1)}",
        f"--sim-cycles={args.get('sim_cycles', 4000)}",
        "--sys-clock=1THz", "--ruby-clock=1THz",
        "--garnet-deadlock-threshold=15000",
    ]
    if args.get("mesh_rows"):
        cmd.append(f"--mesh-rows={args['mesh_rows']}")
    if args.get("chiplet_topo"):
        cmd.append(f"--chiplet-topo={args['chiplet_topo']}")

    res = dict(meta)
    res.update({
        "ok": 0, "deadlock": 0,
        "avg_plat": None, "avg_net_lat": None, "avg_q_lat": None,
        "avg_hops": None, "pkts_inj": 0, "pkts_rec": 0, "delivery_ratio": 0.0,
    })
    try:
        p = subprocess.run(cmd, cwd=str(GEM5_DIR), capture_output=True, text=True, timeout=60)
        if "Deadlock" in p.stderr or "deadlock" in p.stderr:
            res["deadlock"] = 1
        stats_p = Path(out_tmp) / "stats.txt"
        if stats_p.exists():
            txt = stats_p.read_text()

            def sf(key):
                m = re.search(rf"system\.ruby\.network\.{re.escape(key)}\s+([0-9.eE+-]+)", txt)
                return float(m.group(1)) if m else None

            res["avg_plat"] = sf("average_packet_latency")
            res["avg_net_lat"] = sf("average_packet_network_latency")
            res["avg_q_lat"] = sf("average_packet_queueing_latency")
            res["avg_hops"] = sf("average_hops")
            inj = sf("packets_injected::total") or 0.0
            rec = sf("packets_received::total") or 0.0
            res["pkts_inj"] = int(inj)
            res["pkts_rec"] = int(rec)
            res["delivery_ratio"] = round(rec / inj, 4) if inj > 0 else 0.0
            if res["avg_plat"] is not None:
                res["ok"] = 1
    except subprocess.TimeoutExpired:
        res["deadlock"] = 1
    finally:
        shutil.rmtree(out_tmp, ignore_errors=True)
    return res


def run_suite(name, jobs, csv_path):
    t0 = time.time()
    print(f"\n>>> Garnet 3.0 [{name}]: {len(jobs)} runs on {WORKERS} workers...")
    rows = []
    with ProcessPoolExecutor(max_workers=WORKERS) as ex:
        for fut in as_completed([ex.submit(run_garnet_job, j) for j in jobs]):
            rows.append(fut.result())
    keys = list(jobs[0][0].keys())
    rows.sort(key=lambda r: tuple(str(r.get(k, "")) for k in keys))
    with open(csv_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"<<< Finished [{name}] in {time.time() - t0:.1f}s -> {csv_path.name}")


def build_mesh_pipeline_jobs():
    jobs = []
    for rlat in [1, 2, 3]:
        for tr in ["uniform_random", "transpose"]:
            for rate in [0.02, 0.06, 0.10, 0.14]:
                meta = {"exp": f"mesh_rlat{rlat}", "traffic": tr, "scheme": "XY", "rate": rate, "router_lat": rlat}
                args = {
                    "topology": "Mesh_XY", "mesh_rows": 8, "alg": 1,
                    "vcs": 4, "router_lat": rlat, "link_lat": 1,
                    "synthetic": tr, "rate": rate, "sim_cycles": 4000,
                }
                jobs.append((meta, args))
    return jobs


def build_chiplet_garnet_jobs():
    jobs = []
    # 1. 4x(4x4) Active Interposer at rlat=1 (Steered Bubble Fig. 7 exact)
    for sname, alg in [("MTR", 10), ("DeFT", 11), ("RC", 12), ("DFBM", 13)]:
        for rate in [0.02, 0.06, 0.10, 0.14]:
            meta = {"exp": "chiplet_rlat1", "traffic": "uniform_random", "scheme": sname, "rate": rate, "router_lat": 1}
            args = {
                "topology": "Chiplet_DFBM_Unif", "chiplet_topo": "unif",
                "alg": alg, "vcs": 2, "router_lat": 1, "link_lat": 1,
                "synthetic": "uniform_random", "rate": rate, "sim_cycles": 4000,
            }
            jobs.append((meta, args))

    # 2. Link-latency scaling (IPDR Fig. 16 cross-check on Garnet 3.0)
    for llat in [1, 6, 12]:
        for sname, alg in [("MTR", 10), ("DeFT", 11), ("RC", 12), ("DFBM", 13)]:
            meta = {"exp": f"chiplet_llat{llat}", "traffic": "bit_reverse", "scheme": sname, "rate": 0.05, "router_lat": 1}
            args = {
                "topology": "Chiplet_DFBM_Unif", "chiplet_topo": "unif",
                "alg": alg, "vcs": 4, "router_lat": 1, "link_lat": llat,
                "synthetic": "bit_reverse", "rate": 0.05, "sim_cycles": 4000,
            }
            jobs.append((meta, args))
    return jobs


if __name__ == "__main__":
    run_suite("garnet_mesh_pipeline", build_mesh_pipeline_jobs(), OUT_DIR / "garnet3_mesh_pipeline.csv")
    run_suite("garnet_chiplet_cross", build_chiplet_garnet_jobs(), OUT_DIR / "garnet3_chiplet_cross_verify.csv")
