#!/usr/bin/env python3
"""
BookSim 2.0 Precision Calibration & Real PARSEC Netrace Traffic Evaluation:
  1. SWAP Fig. 7: Exact Packet Delivery Ratio (%) with allow_deadlock_continue=1
  2. DISHA Figs. 4-6: Flit-rate normalized Load-Rate (injection_rate_uses_flits=1)
  3. PARSEC Netrace empirical 64x64 traffic matrices (blackscholes_roi & fluidanimate_roi)
     evaluated across:
       - 8x8 Mesh (0 & 4 link faults): WestFirst, EscapeVC, SPIN, SWAP-1, DRAIN
       - 4x(4x4) Active Interposer (0 & 4 VL faults): MTR, DeFT, RC, UPP, SteeredBubble
       - 4-Chiplet Passive Mesh+Mesh (0 & 4 D2D faults): RC, Composable, DeFT, VDA, IPDR
"""

import csv
import os
import re
import subprocess
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKSIM = ROOT / "src" / "booksim"
TRACES = ROOT / "external" / "netrace_traces"
OUT_DIR = ROOT / "results" / "deadlock_recovery_calibration"
OUT_DIR.mkdir(parents=True, exist_ok=True)
WORKERS = min(8, os.cpu_count() or 4)


def run_job(job):
    meta, cfg_text = job
    with tempfile.NamedTemporaryFile("w", suffix=".cfg", delete=False) as tf:
        tf.write(cfg_text)
        cfg_path = tf.name
    out = dict(meta)
    out.update({
        "status": "ok",
        "avg_plat": None,
        "acc_rate": None,
        "delivery_ratio": None,
        "deadlock_warn": 0,
        "rec_stats": "",
    })
    try:
        res = subprocess.run([str(BOOKSIM), cfg_path], capture_output=True, text=True, timeout=30)
        txt = res.stdout + "\n" + res.stderr
        if "WARNING: Possible network deadlock" in txt:
            out["deadlock_warn"] = 1
        if "Simulation unstable" in txt:
            out["status"] = "unstable"

        def grab_last(pat):
            m = re.findall(pat, txt)
            if not m:
                return None
            try:
                v = float(m[-1])
                return v if v == v else None
            except ValueError:
                return None

        out["avg_plat"] = grab_last(r"Packet latency average\s*=\s*([0-9.eE+-]+)")
        out["acc_rate"] = grab_last(r"Accepted flit rate average\s*=\s*([0-9.eE+-]+)")
        out["delivery_ratio"] = grab_last(r"DELIVERY_RATIO\s*=\s*([0-9.eE+-]+)")
        rec = {}
        for line in txt.splitlines():
            for pfx in ("DISHA_", "SPIN_", "SWAP_", "DRAIN_", "SB_", "IPDR_"):
                if line.startswith(pfx) and "=" in line:
                    k, v = line.split("=", 1)
                    rec[k.strip()] = v.strip()
        if rec:
            out["rec_stats"] = ";".join(f"{k}={v}" for k, v in rec.items())
    except subprocess.TimeoutExpired:
        out["status"] = "timeout"
        out["deadlock_warn"] = 1
        out["delivery_ratio"] = 0.0
    finally:
        if os.path.exists(cfg_path):
            os.unlink(cfg_path)
    return out


def run_suite(name, jobs, csv_path):
    t0 = time.time()
    print(f"\n>>> BookSim Calibration [{name}]: {len(jobs)} runs on {WORKERS} workers...")
    rows = []
    with ProcessPoolExecutor(max_workers=WORKERS) as ex:
        for fut in as_completed([ex.submit(run_job, j) for j in jobs]):
            rows.append(fut.result())
    keys = list(jobs[0][0].keys())
    rows.sort(key=lambda r: tuple(str(r.get(k, "")) for k in keys))
    with open(csv_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"<<< Finished [{name}] in {time.time() - t0:.1f}s -> {csv_path.name}")


def build_swap_fig7_delivery():
    jobs = []
    base = """
topology = mesh; k = 8; n = 2;
vc_buf_size = 6; wait_for_tail_credit = 1; vc_busy_when_full = 1;
packet_size = {1,5}; packet_size_rate = {1,1};
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1500; warmup_periods = 1; max_samples = 2;
latency_thres = 2000.0; deadlock_warn_timeout = 1000; allow_deadlock_continue = 1;
"""
    for nvcs in [1, 4]:
        for tr in ["uniform", "bitcomp"]:
            for rs, sname in [("none", f"NoSWAP_{nvcs}VC"), ("swap", f"SWAP1_{nvcs}VC")]:
                for rate in [0.02, 0.06, 0.10, 0.14, 0.18, 0.22]:
                    cfg = base + f"""
routing_function = rand_min; recovery_scheme = {rs}; swap_duty_cycle = 1; swap_max_pkt_size = 5;
num_vcs = {nvcs}; traffic = {tr}; injection_rate = {rate};
"""
                    jobs.append(({"exp": "swap_fig7", "traffic": tr, "scheme": sname, "rate": rate}, cfg))
    return jobs


def build_disha_flit_normalized():
    jobs = []
    base = """
topology = torus; k = 16; n = 2;
vc_buf_size = 2; wait_for_tail_credit = 1;
packet_size = 32; injection_rate_uses_flits = 1;
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1000; warmup_periods = 1; max_samples = 2;
latency_thres = 1500.0; deadlock_warn_timeout = 1500; allow_deadlock_continue = 1;
"""
    schemes = [
        ("DOR", "dim_order", "none", 4, 0),
        ("Duato", "duato", "none", 4, 0),
        ("DISHA_M0", "disha", "disha", 5, 0),
        ("DISHA_M3", "disha", "disha", 5, 3),
    ]
    for tr in ["uniform", "bitrev", "transpose"]:
        for sname, rf, rs, nvcs, misr in schemes:
            for flit_rate in [0.05, 0.10, 0.15, 0.20, 0.25, 0.30]:
                cfg = base + f"""
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 8; disha_max_misroutes = {misr};
num_vcs = {nvcs}; traffic = {tr}; injection_rate = {flit_rate};
"""
                jobs.append(({"exp": "disha_flit_norm", "traffic": tr, "scheme": sname, "rate": flit_rate}, cfg))
    return jobs


def build_parsec_netrace_jobs():
    jobs = []
    bs_tbl = str(TRACES / "blackscholes_roi.noxim.tbl")
    fa_tbl = str(TRACES / "fluidanimate_roi.noxim.tbl")
    apps = [("blackscholes", bs_tbl), ("fluidanimate", fa_tbl)]

    # 1. 8x8 Mesh (0 & 4 faults): WF, EscapeVC, SPIN, SWAP-1, DRAIN
    mesh_base = """
topology = mesh; k = 8; n = 2;
vc_buf_size = 6; wait_for_tail_credit = 1; vc_busy_when_full = 1;
packet_size = {1,5}; packet_size_rate = {1,1};
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1500; warmup_periods = 1; max_samples = 2;
latency_thres = 1000.0; deadlock_warn_timeout = 1000; allow_deadlock_continue = 1;
"""
    for app_name, tbl in apps:
        for nf in [0, 4]:
            for sname, rf, rs, extra in [
                ("EscapeVC", "escape_vc", "none", ""),
                ("SPIN", "favors_min", "spin", "recovery_timeout = 128;"),
                ("SWAP_1", "rand_min", "swap", "swap_duty_cycle = 1; swap_max_pkt_size = 5;"),
                ("DRAIN", "drain_escape", "drain", "drain_epoch = 64000; drain_predrain_window = 5;"),
            ]:
                for rate in [0.02, 0.06, 0.10]:
                    cfg = mesh_base + f"""
link_faults = {nf}; fault_seed = 7; num_vcs = 3;
routing_function = {rf}; recovery_scheme = {rs}; {extra}
traffic = matrix({tbl}); injection_rate = {rate};
"""
                    jobs.append(({"exp": f"parsec_mesh_f{nf}", "traffic": app_name, "scheme": sname, "rate": rate}, cfg))

    # 2. 4x(4x4) Active Interposer (0 & 4 VL faults): MTR, DeFT, RC, UPP, SteeredBubble
    sb_base = """
topology = chiplet_recovery; chiplet_topo = active_interposer_4x4; nop_latency = 1;
vc_buf_size = 6; wait_for_tail_credit = 1; vc_busy_when_full = 1;
packet_size = {1,5}; packet_size_rate = {1,1};
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1500; warmup_periods = 1; max_samples = 2;
latency_thres = 1000.0; deadlock_warn_timeout = 1000; allow_deadlock_continue = 1;
"""
    for app_name, tbl in apps:
        for nf in [0, 4]:
            for sname, rf, rs in [("MTR", "mtr", "none"), ("DeFT", "deft", "none"),
                                  ("RC", "rc", "none"), ("UPP", "xy", "upp"),
                                  ("SteeredBubble", "xy", "steered_bubble")]:
                for rate in [0.01, 0.03, 0.05]:
                    cfg = sb_base + f"""
link_faults = {nf}; fault_seed = 1; num_vcs = 2;
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 50; sb_time_slice = 16;
traffic = matrix({tbl}); injection_rate = {rate};
"""
                    jobs.append(({"exp": f"parsec_sb_f{nf}", "traffic": app_name, "scheme": sname, "rate": rate}, cfg))

    # 3. 4-Chiplet Passive Mesh+Mesh (0 & 4 D2D faults): RC, Composable, DeFT, VDA, IPDR
    ipdr_base = """
topology = chiplet_recovery; chiplet_topo = ipdr_4c_mesh_mesh; nop_latency = 6;
vc_buf_size = 6; wait_for_tail_credit = 1; vc_busy_when_full = 1;
packet_size = {1,5}; packet_size_rate = {1,1};
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1500; warmup_periods = 1; max_samples = 2;
latency_thres = 1000.0; deadlock_warn_timeout = 1000; allow_deadlock_continue = 1;
"""
    for app_name, tbl in apps:
        for nf in [0, 4]:
            for sname, rf, rs, nvcs in [("RC", "rc", "none", 4), ("Composable", "mtr", "none", 4),
                                        ("DeFT", "deft", "none", 4), ("VDA", "vda", "none", 4),
                                        ("IPDR", "xy", "ipdr", 5)]:
                for rate in [0.01, 0.025, 0.04]:
                    cfg = ipdr_base + f"""
link_faults = {nf}; num_vcs = {nvcs};
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 128;
traffic = matrix({tbl}); injection_rate = {rate};
"""
                    jobs.append(({"exp": f"parsec_ipdr_f{nf}", "traffic": app_name, "scheme": sname, "rate": rate}, cfg))
    return jobs


if __name__ == "__main__":
    run_suite("swap_fig7_delivery", build_swap_fig7_delivery(), OUT_DIR / "swap_fig7_delivery_ratio.csv")
    run_suite("disha_flit_norm", build_disha_flit_normalized(), OUT_DIR / "disha_flit_normalized.csv")
    run_suite("parsec_netrace", build_parsec_netrace_jobs(), OUT_DIR / "parsec_netrace_evaluation.csv")
