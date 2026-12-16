#!/usr/bin/env python3
"""
Deadlock Recovery & Resolution Full Reproduction Runner (BookSim 2.0)
Reproduces synthetic/network experiments across 6 deadlock recovery papers:
  1. DISHA (ISCA 1995)           - Figs. 3, 4, 5, 6, 7
  2. SPIN (ISCA 2018)            - Figs. 6, 7, 8b, 9
  3. SWAP (MICRO 2019)           - Figs. 7, 8, 9, 10, 12, 13
  4. DRAIN (HPCA 2020)           - Figs. 10, 11, 14
  5. Steered Bubble (TACO 2025)  - Figs. 7, 8, 11, 13, 14
  6. IPDR (IEEE TVLSI 2025)      - Figs. 10, 11, 12, 13, 14, 15, 16
"""

import csv
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKSIM = ROOT / "src" / "booksim"
OUT_DIR = ROOT / "results" / "deadlock_recovery"
OUT_DIR.mkdir(parents=True, exist_ok=True)

WORKERS = min(8, os.cpu_count() or 4)


def run_booksim_job(job):
    """Run a single BookSim simulation and parse all latency, throughput, and recovery stats."""
    meta, cfg_text = job
    with tempfile.NamedTemporaryFile("w", suffix=".cfg", delete=False) as tf:
        tf.write(cfg_text)
        cfg_path = tf.name

    out = dict(meta)
    out.update({
        "status": "ok",
        "avg_plat": None,
        "max_plat": None,
        "avg_nlat": None,
        "avg_flat": None,
        "inj_rate_actual": None,
        "acc_rate_actual": None,
        "hops": None,
        "deadlock_warn": 0,
        "rec_stats": "",
    })
    try:
        res = subprocess.run(
            [str(BOOKSIM), cfg_path],
            capture_output=True,
            text=True,
            timeout=25,
        )
        txt = res.stdout + "\n" + res.stderr
        if "WARNING: Possible network deadlock" in txt:
            out["deadlock_warn"] = 1
        if "Simulation unstable" in txt or "exceeded" in txt or "deadlock" in txt.lower():
            out["status"] = "saturated"

        def grab_last(pattern):
            m = re.findall(pattern, txt)
            return float(m[-1]) if m else None

        out["avg_plat"] = grab_last(r"Packet latency average\s*=\s*([0-9.eE+-]+)")
        out["max_plat"] = grab_last(r"Packet latency average\s*=[^\n]*\n\s*minimum\s*=[^\n]*\n\s*maximum\s*=\s*([0-9.eE+-]+)")
        out["avg_nlat"] = grab_last(r"Network latency average\s*=\s*([0-9.eE+-]+)")
        out["avg_flat"] = grab_last(r"Flit latency average\s*=\s*([0-9.eE+-]+)")
        out["inj_rate_actual"] = grab_last(r"Injected flit rate average\s*=\s*([0-9.eE+-]+)")
        out["acc_rate_actual"] = grab_last(r"Accepted flit rate average\s*=\s*([0-9.eE+-]+)")
        out["hops"] = grab_last(r"Hops average\s*=\s*([0-9.eE+-]+)")

        # Parse custom recovery stats
        rec = {}
        for line in txt.splitlines():
            for prefix in ("DISHA_", "SPIN_", "SWAP_", "DRAIN_", "SB_", "IPDR_"):
                if line.startswith(prefix) and "=" in line:
                    k, v = line.split("=", 1)
                    rec[k.strip()] = v.strip()
        if rec:
            out["rec_stats"] = ";".join(f"{k}={v}" for k, v in rec.items())

        if out["avg_plat"] is None or (out["avg_plat"] is not None and out["avg_plat"] > 500.0):
            out["status"] = "saturated"
    except subprocess.TimeoutExpired:
        out["status"] = "timeout"
        out["deadlock_warn"] = 1
    except Exception as e:
        out["status"] = f"err:{e}"
    finally:
        if os.path.exists(cfg_path):
            os.unlink(cfg_path)
    return out


def run_suite(suite_name, jobs, csv_path):
    t0 = time.time()
    print(f"\n>>> Running suite [{suite_name}]: {len(jobs)} simulations on {WORKERS} workers...")
    results = []
    with ProcessPoolExecutor(max_workers=WORKERS) as ex:
        futs = [ex.submit(run_booksim_job, j) for j in jobs]
        for fut in as_completed(futs):
            results.append(fut.result())
    # Sort deterministically
    sort_keys = [k for k in jobs[0][0].keys()]
    results.sort(key=lambda r: tuple(str(r.get(k, "")) for k in sort_keys))

    fieldnames = list(results[0].keys())
    with open(csv_path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(results)
    print(f"<<< Finished [{suite_name}] in {time.time() - t0:.1f}s -> {csv_path.name}")
    return results


# =============================================================================
# 1. DISHA (ISCA 1995)
# =============================================================================
def build_disha_jobs():
    jobs = []
    base = """
topology = torus; k = 16; n = 2;
vc_buf_size = 2; wait_for_tail_credit = 1;
packet_size = 32;
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1000; warmup_periods = 1; max_samples = 2;
latency_thres = 1500.0; deadlock_warn_timeout = 1500;
"""
    # Fig 3a & 3b: Timeout sweep (T_out = 4 vs 64), DISHA M=3, uniform
    for tout in [4, 8, 64]:
        for rate in [0.004, 0.008, 0.012, 0.016, 0.020, 0.024]:
            cfg = base + f"""
routing_function = disha; recovery_scheme = disha; recovery_timeout = {tout}; disha_max_misroutes = 3;
num_vcs = 5; traffic = uniform; injection_rate = {rate};
"""
            jobs.append(({"exp": "fig3", "traffic": "uniform", "scheme": f"DISHA_M3_T{tout}", "rate": rate}, cfg))

    # Figs 4-7: Uniform, BitRev, Transpose, HotSpot(5% to node 0)
    schemes = [
        ("DOR", "dim_order", "none", 4, 0),
        ("Turn", "turn", "none", 4, 0),
        ("Duato", "duato", "none", 4, 0),
        ("DISHA_M0", "disha", "disha", 5, 0),
        ("DISHA_M3", "disha", "disha", 5, 3),
    ]
    traffic_rates = {
        "uniform":   [0.004, 0.008, 0.012, 0.016, 0.020, 0.024],
        "bitrev":    [0.003, 0.006, 0.009, 0.012, 0.015, 0.018],
        "transpose": [0.003, 0.006, 0.009, 0.012, 0.015, 0.018],
        "hotspot(0,5)": [0.002, 0.004, 0.006, 0.008, 0.010, 0.012],
    }
    for tr, rates in traffic_rates.items():
        tr_label = "hotspot" if tr.startswith("hotspot") else tr
        for sname, rf, rs, nvcs, misr in schemes:
            for rate in rates:
                cfg = base + f"""
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 8; disha_max_misroutes = {misr};
num_vcs = {nvcs}; traffic = {tr}; injection_rate = {rate};
"""
                jobs.append(({"exp": f"fig4_7_{tr_label}", "traffic": tr_label, "scheme": sname, "rate": rate}, cfg))
    return jobs


# =============================================================================
# 2. SPIN (ISCA 2018)
# =============================================================================
def build_spin_jobs():
    jobs = []
    mesh_base = """
topology = mesh; k = 8; n = 2;
vc_buf_size = 6; wait_for_tail_credit = 1; vc_busy_when_full = 1;
packet_size = {1,5}; packet_size_rate = {1,1};
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1500; warmup_periods = 1; max_samples = 2;
latency_thres = 600.0; deadlock_warn_timeout = 1000;
"""
    # Fig 7: 8x8 Mesh (Transpose, Tornado, BitRot, Uniform)
    mesh_schemes = [
        ("WF_1VC", "westfirst", "none", 1),
        ("WF_3VC", "westfirst", "none", 3),
        ("EscapeVC_2VC", "escape_vc", "none", 2),
        ("EscapeVC_3VC", "escape_vc", "none", 3),
        ("FAvORS_1VC_SPIN", "favors_min", "spin", 1),
        ("FAvORS_3VC_SPIN", "favors_min", "spin", 3),
    ]
    mesh_tr = {
        "transpose": [0.02, 0.04, 0.06, 0.08, 0.10, 0.12],
        "tornado":   [0.02, 0.04, 0.06, 0.08, 0.10, 0.12],
        "bitrot":    [0.02, 0.04, 0.06, 0.08, 0.10, 0.12],
        "uniform":   [0.02, 0.05, 0.08, 0.11, 0.14, 0.17],
    }
    for tr, rates in mesh_tr.items():
        for sname, rf, rs, nvcs in mesh_schemes:
            for rate in rates:
                cfg = mesh_base + f"""
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 128;
num_vcs = {nvcs}; traffic = {tr}; injection_rate = {rate};
"""
                jobs.append(({"exp": "fig7_mesh", "traffic": tr, "scheme": sname, "rate": rate}, cfg))

    # Fig 8b & Fig 9: SPIN probes, spins, false positives vs injection rate (1VC vs 3VC, uniform)
    for nvcs in [1, 3]:
        for rate in [0.02, 0.06, 0.10, 0.14, 0.18, 0.22, 0.28]:
            cfg = mesh_base + f"""
routing_function = favors_min; recovery_scheme = spin; recovery_timeout = 128;
num_vcs = {nvcs}; traffic = uniform; injection_rate = {rate};
"""
            jobs.append(({"exp": "fig8b_9_spin_stats", "traffic": "uniform", "scheme": f"SPIN_{nvcs}VC", "rate": rate}, cfg))

    # Fig 6: Dragonfly (BookSim dragonflynew k=4 => 72 routers, 288 nodes, 1-cyc local / 3-cyc global)
    df_base = """
topology = dragonflynew; k = 4; n = 1;
vc_buf_size = 6; wait_for_tail_credit = 1; vc_busy_when_full = 1;
packet_size = {1,5}; packet_size_rate = {1,1};
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1200; warmup_periods = 1; max_samples = 2;
latency_thres = 600.0; deadlock_warn_timeout = 1000;
"""
    df_schemes = [
        ("UGAL_3VC_Dally", "ugal", "none", 3),
        ("UGAL_3VC_SPIN", "ugal_spin", "spin", 3),
        ("Minimal_1VC_SPIN", "min", "spin", 1),
        ("FAvORS_NMin_1VC_SPIN", "favors_nmin", "spin", 1),
    ]
    for tr in ["bitcomp", "uniform"]:
        for sname, rf, rs, nvcs in df_schemes:
            for rate in [0.02, 0.05, 0.08, 0.11, 0.14, 0.17]:
                cfg = df_base + f"""
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 128;
num_vcs = {nvcs}; traffic = {tr}; injection_rate = {rate};
"""
                jobs.append(({"exp": "fig6_dragonfly", "traffic": tr, "scheme": sname, "rate": rate}, cfg))
    return jobs


# =============================================================================
# 3. SWAP (MICRO 2019)
# =============================================================================
def build_swap_jobs():
    jobs = []
    base = """
topology = mesh; n = 2;
vc_buf_size = 6; wait_for_tail_credit = 1; vc_busy_when_full = 1;
packet_size = {1,5}; packet_size_rate = {1,1};
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1500; warmup_periods = 1; max_samples = 2;
latency_thres = 600.0; deadlock_warn_timeout = 1000;
"""
    # Fig 7: Correctness (No-SWAP vs SWAP-1 at VC=1 & VC=4)
    for nvcs in [1, 4]:
        for tr in ["uniform", "bitcomp"]:
            for rs, sname in [("none", f"NoSWAP_{nvcs}VC"), ("swap", f"SWAP1_{nvcs}VC")]:
                for rate in [0.02, 0.06, 0.10, 0.14, 0.18]:
                    cfg = base + f"""
k = 8; routing_function = rand_min; recovery_scheme = {rs}; swap_duty_cycle = 1; swap_max_pkt_size = 5;
num_vcs = {nvcs}; traffic = {tr}; injection_rate = {rate};
"""
                    jobs.append(({"exp": "fig7_correctness", "traffic": tr, "scheme": sname, "rate": rate}, cfg))

    # Fig 8: 8x8 Mesh Performance (VC=4)
    f8_schemes = [
        ("XY", "dor", "none", 1),
        ("WestFirst", "westfirst", "none", 1),
        ("EscapeVC", "escape_vc", "none", 1),
        ("SPIN", "favors_min", "spin", 1),
        ("SWAP_1", "rand_min", "swap", 1),
        ("SWAP_16K", "rand_min", "swap", 16384),
    ]
    for tr in ["transpose", "shuffle", "bitrot", "uniform"]:
        rates = [0.02, 0.05, 0.08, 0.11, 0.14, 0.17] if tr == "uniform" else [0.02, 0.04, 0.06, 0.08, 0.10, 0.12]
        for sname, rf, rs, kduty in f8_schemes:
            for rate in rates:
                cfg = base + f"""
k = 8; routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 128; swap_duty_cycle = {kduty}; swap_max_pkt_size = 5;
num_vcs = 4; traffic = {tr}; injection_rate = {rate};
"""
                jobs.append(({"exp": "fig8_mesh", "traffic": tr, "scheme": sname, "rate": rate}, cfg))

    # Fig 9: Irregular 8x8 Mesh (1 fault & 4 faults, uniform, VC=4)
    for nf in [1, 4]:
        for sname, rf, rs in [("UpDown", "up_down", "none"), ("EscapeVC", "escape_vc", "none"),
                              ("SPIN", "rand_min", "spin"), ("SWAP_1", "rand_min", "swap")]:
            for rate in [0.02, 0.05, 0.08, 0.11, 0.14]:
                cfg = base + f"""
k = 8; link_faults = {nf}; fault_seed = 7;
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 128; swap_duty_cycle = 1; swap_max_pkt_size = 5;
num_vcs = 4; traffic = uniform; injection_rate = {rate};
"""
                jobs.append(({"exp": f"fig9_fault{nf}", "traffic": "uniform", "scheme": sname, "rate": rate}, cfg))

    # Fig 10: Scalability (4x4, 8x8, 16x16 Mesh, transpose, VC=4)
    for ksz in [4, 8, 16]:
        for sname, rf, rs in [("WestFirst", "westfirst", "none"), ("EscapeVC", "escape_vc", "none"),
                              ("SPIN", "favors_min", "spin"), ("SWAP_1", "rand_min", "swap")]:
            for rate in [0.02, 0.04, 0.06, 0.08, 0.10, 0.14]:
                cfg = base + f"""
k = {ksz}; routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 128; swap_duty_cycle = 1; swap_max_pkt_size = 5;
num_vcs = 4; traffic = transpose; injection_rate = {rate};
"""
                jobs.append(({"exp": f"fig10_k{ksz}", "traffic": "transpose", "scheme": sname, "rate": rate}, cfg))

    # Fig 12 & Fig 13: Overlay (WF+SWAP at VC=1) & SwapDutyCycle K sensitivity
    for kduty in [1, 4, 16, 64, 256, 1024]:
        for rate in [0.02, 0.10, 0.18]:
            cfg = base + f"""
k = 8; routing_function = rand_min; recovery_scheme = swap; swap_duty_cycle = {kduty}; swap_max_pkt_size = 5;
num_vcs = 1; traffic = uniform; injection_rate = {rate};
"""
            jobs.append(({"exp": "fig13_duty_cycle", "traffic": "uniform", "scheme": f"K_{kduty}", "rate": rate}, cfg))
    return jobs


# =============================================================================
# 4. DRAIN (HPCA 2020)
# =============================================================================
def build_drain_jobs():
    jobs = []
    base = """
topology = mesh; k = 8; n = 2;
vc_buf_size = 6; wait_for_tail_credit = 1; vc_busy_when_full = 1;
packet_size = {1,5}; packet_size_rate = {1,1};
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1500; warmup_periods = 1; max_samples = 2;
latency_thres = 600.0; deadlock_warn_timeout = 1200;
"""
    # Figs 10 & 11: 0, 1, 4, 8, 12 random link faults (uniform & transpose)
    for nf in [0, 1, 4, 8, 12]:
        for tr in ["uniform", "transpose"]:
            rates = [0.01, 0.04, 0.07, 0.10, 0.13, 0.16] if tr == "uniform" else [0.01, 0.03, 0.05, 0.07, 0.09, 0.11]
            for sname, rf, rs, nvcs, extra in [
                ("EscapeVC", "escape_vc", "none", 2, ""),
                ("SPIN", "rand_min", "spin", 2, "recovery_timeout = 1024;"),
                ("DRAIN", "drain_escape", "drain", 2, "drain_epoch = 64000; drain_predrain_window = 5;"),
            ]:
                for rate in rates:
                    cfg = base + f"""
link_faults = {nf}; fault_seed = 42;
routing_function = {rf}; recovery_scheme = {rs}; {extra}
num_vcs = {nvcs}; traffic = {tr}; injection_rate = {rate};
"""
                    jobs.append(({"exp": f"fig10_11_f{nf}", "traffic": tr, "scheme": sname, "rate": rate}, cfg))

    # Fig 14: Epoch sensitivity sweep (16, 64, 128, 1K, 4K, 16K, 64K) at 0, 4, 8 faults
    for nf in [0, 4, 8]:
        for ep in [16, 64, 128, 1024, 4096, 16384, 64000]:
            for rate in [0.01, 0.06, 0.10, 0.14]:
                cfg = base + f"""
link_faults = {nf}; fault_seed = 42;
routing_function = drain_escape; recovery_scheme = drain; drain_epoch = {ep}; drain_predrain_window = 5;
num_vcs = 2; traffic = uniform; injection_rate = {rate};
"""
                jobs.append(({"exp": f"fig14_epoch_f{nf}", "traffic": "uniform", "scheme": f"ep_{ep}", "rate": rate}, cfg))
    return jobs


# =============================================================================
# 5. Steered Bubble (ACM TACO 2025)
# =============================================================================
def build_sb_jobs():
    jobs = []
    base = """
topology = chiplet_recovery; chiplet_topo = active_interposer_4x4; nop_latency = 1;
vc_buf_size = 6; wait_for_tail_credit = 1; vc_busy_when_full = 1;
packet_size = {1,5}; packet_size_rate = {1,1};
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1500; warmup_periods = 1; max_samples = 2;
latency_thres = 600.0; deadlock_warn_timeout = 1000;
"""
    schemes = [
        ("MTR", "mtr", "none"),
        ("DeFT", "deft", "none"),
        ("RC", "rc", "none"),
        ("UPP", "xy", "upp"),
        ("SteeredBubble", "xy", "steered_bubble"),
    ]
    # Fig 7: Synthetic (bitrot, uniform), 2 VCs & 4 VCs, 0 faults
    for nvcs in [2, 4]:
        for tr in ["bitrot", "uniform"]:
            for sname, rf, rs in schemes:
                for rate in [0.01, 0.03, 0.05, 0.07, 0.09, 0.12]:
                    cfg = base + f"""
link_faults = 0; routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 50; sb_time_slice = 16;
num_vcs = {nvcs}; traffic = {tr}; injection_rate = {rate};
"""
                    jobs.append(({"exp": f"fig7_vc{nvcs}", "traffic": tr, "scheme": sname, "rate": rate}, cfg))

    # Fig 8: Fault tolerance (1 & 4 vertical link faults, 2 VCs)
    for nf in [1, 4]:
        for tr in ["bitrot", "uniform"]:
            for sname, rf, rs in schemes:
                for rate in [0.01, 0.025, 0.04, 0.055, 0.07, 0.09]:
                    cfg = base + f"""
link_faults = {nf}; fault_seed = 1; routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 50; sb_time_slice = 16;
num_vcs = 2; traffic = {tr}; injection_rate = {rate};
"""
                    jobs.append(({"exp": f"fig8_fault{nf}", "traffic": tr, "scheme": sname, "rate": rate}, cfg))

    # Fig 11 & Fig 13: Detection accuracy (Tout vs ICT vs Up-Down) & 4x4 spatial map at Th=10, 50
    for th in [10, 50]:
        for rate in [0.02, 0.04, 0.06, 0.08, 0.10, 0.12]:
            cfg = base + f"""
link_faults = 0; routing_function = xy; recovery_scheme = steered_bubble; recovery_timeout = {th}; sb_time_slice = 16;
num_vcs = 2; traffic = uniform; injection_rate = {rate};
"""
            jobs.append(({"exp": "fig11_13_detect", "traffic": "uniform", "scheme": f"Th_{th}", "rate": rate}, cfg))

    # Fig 14: Threshold (10, 50, 100, 1000) & VC (1, 2, 4) sensitivity
    for nvcs in [1, 2, 4]:
        for th in [10, 50, 100, 1000]:
            for rate in [0.02, 0.05, 0.08, 0.11]:
                cfg = base + f"""
link_faults = 0; routing_function = xy; recovery_scheme = steered_bubble; recovery_timeout = {th}; sb_time_slice = 16;
num_vcs = {nvcs}; traffic = uniform; injection_rate = {rate};
"""
                jobs.append(({"exp": f"fig14_vc{nvcs}", "traffic": "uniform", "scheme": f"Th_{th}", "rate": rate}, cfg))
    return jobs


# =============================================================================
# 6. IPDR (IEEE TVLSI 2025)
# =============================================================================
def build_ipdr_jobs():
    jobs = []
    base = """
topology = chiplet_recovery;
vc_buf_size = 6; wait_for_tail_credit = 1; vc_busy_when_full = 1;
packet_size = {1,5}; packet_size_rate = {1,1};
routing_delay = 1; vc_alloc_delay = 1; sw_alloc_delay = 1; speculative = 1; credit_delay = 1;
sample_period = 1500; warmup_periods = 1; max_samples = 2;
latency_thres = 600.0; deadlock_warn_timeout = 1000;
"""
    schemes_4vc = [
        ("RC", "rc", "none", 4),
        ("Composable", "mtr", "none", 4),
        ("DeFT", "deft", "none", 4),
        ("VDA", "vda", "none", 4),
        ("SteeredBubble", "xy", "steered_bubble", 4),
        ("IPDR", "xy", "ipdr", 5),  # 4 normal VCs + 1 reserved IPDR buffer
    ]
    # Fig 10: 3 topologies x 4 synthetic patterns, 4 VCs
    for topo in ["ipdr_2c_mesh_ring", "ipdr_4c_mesh_mesh", "ipdr_4c_ring_mesh"]:
        for tr in ["bitrot", "transpose", "bitrev", "shuffle"]:
            rates = [0.01, 0.02, 0.03, 0.04, 0.05, 0.06]
            for sname, rf, rs, nvcs in schemes_4vc:
                for rate in rates:
                    cfg = base + f"""
chiplet_topo = {topo}; nop_latency = 6; nop_bw_scale = 1; link_faults = 0; ipdr_packet_packing = 0;
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 128;
num_vcs = {nvcs}; traffic = {tr}; injection_rate = {rate};
"""
                    jobs.append(({"exp": f"fig10_{topo}", "traffic": tr, "scheme": sname, "rate": rate}, cfg))

    # Fig 11: 2 VCs on 2-chiplet mesh+ring
    schemes_2vc = [
        ("RC", "rc", "none", 2),
        ("Composable", "mtr", "none", 2),
        ("DeFT", "deft", "none", 2),
        ("VDA", "vda", "none", 2),
        ("SteeredBubble", "xy", "steered_bubble", 2),
        ("IPDR", "xy", "ipdr", 3),
    ]
    for tr in ["bitrot", "transpose", "bitrev", "shuffle"]:
        for sname, rf, rs, nvcs in schemes_2vc:
            for rate in [0.005, 0.015, 0.025, 0.035, 0.045]:
                cfg = base + f"""
chiplet_topo = ipdr_2c_mesh_ring; nop_latency = 6; nop_bw_scale = 1; link_faults = 0;
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 128;
num_vcs = {nvcs}; traffic = {tr}; injection_rate = {rate};
"""
                jobs.append(({"exp": "fig11_2vc", "traffic": tr, "scheme": sname, "rate": rate}, cfg))

    # Fig 13: NoP Bandwidth scaling (x1, x2, x4) on bitrev
    for bw in [1, 2, 4]:
        for sname, rf, rs, nvcs in [("VDA", "vda", "none", 4), ("DeFT", "deft", "none", 4), ("IPDR", "xy", "ipdr", 5)]:
            for rate in [0.01, 0.02, 0.03, 0.04, 0.05, 0.06]:
                cfg = base + f"""
chiplet_topo = ipdr_4c_mesh_mesh; nop_latency = 6; nop_bw_scale = {bw}; link_faults = 0;
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 128;
num_vcs = {nvcs}; traffic = bitrev; injection_rate = {rate};
"""
                jobs.append(({"exp": f"fig13_bw{bw}", "traffic": "bitrev", "scheme": sname, "rate": rate}, cfg))

    # Fig 14: Fine-Grained Packet Packing ablation (With vs Without Packing)
    for pack in [0, 1]:
        for tr in ["bitrot", "transpose", "bitrev", "shuffle"]:
            for rate in [0.01, 0.02, 0.03, 0.04, 0.05, 0.06]:
                cfg = base + f"""
chiplet_topo = ipdr_4c_mesh_mesh; nop_latency = 6; nop_bw_scale = 1; ipdr_packet_packing = {pack};
routing_function = xy; recovery_scheme = ipdr; recovery_timeout = 128;
num_vcs = 5; traffic = {tr}; injection_rate = {rate};
"""
                jobs.append(({"exp": "fig14_packing", "traffic": tr, "scheme": "WithPack" if pack else "NoPack", "rate": rate}, cfg))

    # Fig 15: NoP Link Fault Tolerance (0, 2, 4 faults) on bitrev
    for nf in [0, 2, 4]:
        for sname, rf, rs, nvcs in [("VDA", "vda", "none", 4), ("DeFT", "deft", "none", 4), ("IPDR", "xy", "ipdr", 5)]:
            for rate in [0.01, 0.02, 0.03, 0.04, 0.05]:
                cfg = base + f"""
chiplet_topo = ipdr_4c_mesh_mesh; nop_latency = 6; link_faults = {nf};
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 128;
num_vcs = {nvcs}; traffic = bitrev; injection_rate = {rate};
"""
                jobs.append(({"exp": f"fig15_fault{nf}", "traffic": "bitrev", "scheme": sname, "rate": rate}, cfg))

    # Fig 16: NoP Latency scaling (3, 6, 9, 12 cycles = x0.5, x1, x1.5, x2) on bitrev
    for lat in [3, 6, 9, 12]:
        for sname, rf, rs, nvcs in [("VDA", "vda", "none", 4), ("DeFT", "deft", "none", 4), ("IPDR", "xy", "ipdr", 5)]:
            for rate in [0.01, 0.02, 0.03, 0.04, 0.05]:
                cfg = base + f"""
chiplet_topo = ipdr_4c_mesh_mesh; nop_latency = {lat}; link_faults = 0;
routing_function = {rf}; recovery_scheme = {rs}; recovery_timeout = 128;
num_vcs = {nvcs}; traffic = bitrev; injection_rate = {rate};
"""
                jobs.append(({"exp": f"fig16_lat{lat}", "traffic": "bitrev", "scheme": sname, "rate": rate}, cfg))
    return jobs


def main():
    selected = set(sys.argv[1:]) if len(sys.argv) > 1 else {"disha", "spin", "swap", "drain", "sb", "ipdr"}
    suites = [
        ("disha", build_disha_jobs, OUT_DIR / "disha_results.csv"),
        ("spin",  build_spin_jobs,  OUT_DIR / "spin_results.csv"),
        ("swap",  build_swap_jobs,  OUT_DIR / "swap_results.csv"),
        ("drain", build_drain_jobs, OUT_DIR / "drain_results.csv"),
        ("sb",    build_sb_jobs,    OUT_DIR / "steered_bubble_results.csv"),
        ("ipdr",  build_ipdr_jobs,  OUT_DIR / "ipdr_results.csv"),
    ]
    for name, builder, out_csv in suites:
        if name in selected:
            jobs = builder()
            run_suite(name, jobs, out_csv)


if __name__ == "__main__":
    main()
