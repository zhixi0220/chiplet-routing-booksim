#!/usr/bin/env python3
"""
Real PARSEC 2.1 Netrace validation suite across BookSim 2.0 (trace-replay) and Native Noxim-3.5D (TRAFFIC_TABLE_BASED):
  Suite A: DeFT Fig. 6 & ReD Fig. 12/16 (BookSim chiplet_25d, 4 chiplets = 64 cores, real PARSEC traces)
  Suite B: Pitstop Figs. 11-13, 16-17 (BookSim pitstop_mesh, 8x8 = 64 cores, 6 real Netrace coherence classes)
  Suite C: Native Noxim-3.5D TRAFFIC_TABLE_BASED using exact empirical 64x64 PARSEC traffic matrices + Native Energy (uJ)
"""

import os
import re
import csv
import time
import tempfile
import subprocess
from concurrent.futures import ProcessPoolExecutor, as_completed

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOKSIM_BIN = os.path.join(REPO_ROOT, "src", "booksim")
NOXIM_BIN = os.path.join(REPO_ROOT, "external", "Noxim-3.5D", "bin", "noxim")
NOXIM_BIN_DIR = os.path.join(REPO_ROOT, "external", "Noxim-3.5D", "bin")
TRACE_DIR = os.path.join(REPO_ROOT, "external", "netrace_traces")
OUT_DIR = os.path.join(REPO_ROOT, "results", "netrace_parsec")
os.makedirs(OUT_DIR, exist_ok=True)

import sys
sys.path.insert(0, os.path.join(REPO_ROOT, "scripts"))
from run_noxim_deft_red import build_noxim_25d_yaml, run_noxim


def run_booksim_trace(cfg_text: str, timeout: int = 30) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".cfg", delete=False) as f:
        f.write(cfg_text)
        cpath = f.name
    try:
        proc = subprocess.run(
            [BOOKSIM_BIN, cpath],
            cwd=REPO_ROOT,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
        out = proc.stdout
    except subprocess.TimeoutExpired:
        return {"ok": False}
    finally:
        if os.path.exists(cpath):
            os.unlink(cpath)

    completed = "Trace replay completed cleanly:" in out
    m_cyc = re.search(r"Time taken is\s+(\d+)\s+cycles", out)
    def _floats(pattern, text):
        vals = []
        for s in re.findall(pattern, text):
            try:
                v = float(s)
                vals.append(v if (v == v and abs(v) < 1e15) else None)
            except ValueError:
                vals.append(None)
        return vals

    ov_idx = out.find("====== Overall Traffic Statistics ======")
    ov = out[ov_idx:] if ov_idx >= 0 else out
    plats = _floats(r"Packet latency average\s*=\s*([^\s(]+)", ov)
    nlats = _floats(r"Network latency average\s*=\s*([^\s(]+)", ov)
    hops = _floats(r"Hops average\s*=\s*([^\s(]+)", ov)
    p99s = _floats(r"Packet latency p99\s*=\s*([^\s(]+)", ov)
    pkts = _floats(r"Accepted packet rate average\s*=\s*([^\s(]+)", ov)
    m_energy = re.search(r"TOTAL_FLIT_TRAVERSALS\s*=\s*(\d+)", out)

    valid = [(p, n, h, a) for p, n, h, a in zip(
        plats,
        nlats if len(nlats) == len(plats) else plats,
        hops if len(hops) == len(plats) else [0.0] * len(plats),
        pkts if len(pkts) == len(plats) else [1.0] * len(plats),
    ) if p is not None and a is not None and a > 0.0]
    if not valid:
        return {"ok": False}

    wsum = sum(a for _, _, _, a in valid)
    plat = sum(p * a for p, _, _, a in valid) / wsum
    nlat = sum((n if n is not None else p) * a for p, n, _, a in valid) / wsum
    hop = sum((h if h is not None else 0.0) * a for _, _, h, a in valid) / wsum
    vp99 = [x for x in p99s if x is not None]
    p99 = max(vp99) if vp99 else ""
    return {
        "ok": completed,
        "plat": round(plat, 3),
        "nlat": round(nlat, 3),
        "p99": round(p99, 3) if p99 != "" else "",
        "hops": round(hop, 3),
        "cycles": int(m_cyc.group(1)) if m_cyc else 0,
        "energy_proxy": round(float(m_energy.group(1)), 2) if m_energy else "",
    }


def make_deft_trace_cfg(trace_path: str, scale: float, routing: str, num_vcs: int,
                        vl_faults: str = "") -> str:
    lines = [
        "topology = chiplet_25d;",
        "chiplet_cx = 2;",
        "chiplet_cy = 2;",
        "chiplet_m = 4;",
        "vl_layout = red;",
        "vl_latency = 1;",
        "hl_chiplet_latency = 1;",
        "hl_interposer_latency = 1;",
        f"routing_function = {routing};",
        f"num_vcs = {num_vcs};",
        "vc_buf_size = 4;",
        "wait_for_tail_credit = 0;",
        "routing_delay = 0;",
        "speculative = 1;",
        "traffic = uniform_noself;",
        "injection_rate = 0.001;",
        "packet_size = 8;",
        "classes = 1;",
        f"trace_file = {trace_path};",
        f"trace_scale = {scale:.4f};",
        "trace_warmup_packets = 1500;",
        "trace_max_cycles = 450000;",
        "report_tail_latency = 1;",
        "report_hop_energy = 1;",
        "seed = 2024;",
    ]
    if vl_faults:
        lines.append(f"vl_faults = {vl_faults};")
    return "\n".join(lines) + "\n"


def make_pitstop_trace_cfg(trace_path: str, scale: float, routing: str, scheme: str,
                           num_vcs: int, faults: int) -> str:
    fault_str = "{1_2,5_6,10_18,14_22,19_20,25_33,28_29,34_42,38_46,43_44,50_51,54_62}" if faults == 12 else ""
    nic_vcs = 24 if scheme == "pitstop" else 0
    lines = [
        "topology = pitstop_mesh;",
        "k = 8;",
        f"routing_function = {routing};",
        f"deadlock_scheme = {scheme};",
        "pitstop_msg_classes = 6;",
        f"num_vcs = {num_vcs};",
        "vc_buf_size = 5;",
        f"nic_total_vcs = {nic_vcs};",
        "wait_for_tail_credit = 0;",
        "vc_busy_when_full = 0;",
        "routing_delay = 0;",
        "speculative = 1;",
        "credit_delay = 0;",
        "drain_period = 800;",
        "spin_threshold = 128;",
        "swap_duty = 1;",
        "classes = 6;",
        "traffic = {uniform,uniform,uniform,uniform,uniform,uniform};",
        "injection_rate = {0.001,0.001,0.001,0.001,0.001,0.001};",
        "packet_size = {1,1,1,5,5,5};",
        f"trace_file = {trace_path};",
        f"trace_scale = {scale:.4f};",
        "trace_warmup_packets = 1500;",
        "trace_max_cycles = 450000;",
        "report_tail_latency = 1;",
        "seed = 2024;",
    ]
    if fault_str:
        lines.append(f"fault_links = {fault_str};")
    return "\n".join(lines) + "\n"


def run_job_booksim(job):
    meta, cfg = job
    return meta, run_booksim_trace(cfg)


def run_job_noxim(job):
    meta, base_tbl, pir, vl_mode, df, uf = job
    # Create temporary scaled traffic table (multiply unit weights by pir!)
    with tempfile.NamedTemporaryFile("w", suffix=".tbl", delete=False) as tf:
        with open(base_tbl) as fin:
            for line in fin:
                if line.startswith("%") or not line.strip():
                    continue
                parts = line.split()
                if len(parts) >= 3:
                    s, d, w = int(parts[0]), int(parts[1]), float(parts[2])
                    p = pir * w
                    if p > 1e-8:
                        tf.write(f"{s} {d} {p:.8f} {p:.8f}\n")
        tpath = tf.name
    try:
        y = build_noxim_25d_yaml(
            2, 2, pir, traffic="TRAFFIC_TABLE_BASED", routing="DEFT",
            vl_mode=vl_mode, down_faults=df, up_faults=uf, with_drams=True,
            sim_cycles=30000, warmup_cycles=3000
        ).replace('traffic_table_filename: ""', f'traffic_table_filename: "{tpath}"')
        res = run_noxim(y)
    finally:
        if os.path.exists(tpath):
            os.unlink(tpath)
    return meta, res


def main():
    t0 = time.time()
    bmarks = ["blackscholes_roi", "fluidanimate_roi", "fluidanimate_init", "dual_bs_fa"]

    # ---------------- Suite A: BookSim DeFT / ReD Real PARSEC Trace Replay ----------------
    jobs_a = []
    for bm in bmarks:
        tpath = os.path.join(TRACE_DIR, f"{bm}_deft.trace")
        for scale in [5.0, 10.0, 20.0]:
            for label, rout, nvcs in [
                ("ReD_Adaptive_2VC", "red_adapt", 2),
                ("DeFT_2VC",         "deft",      2),
                ("MTR_2VC",          "mtr",       2),
                ("MTR_1VC",          "mtr",       1),
                ("RC_2VC",           "rc",        2),
            ]:
                cfg = make_deft_trace_cfg(tpath, scale, rout, nvcs, vl_faults="")
                jobs_a.append((("deft_red_parsec", bm, scale, 0, label), cfg))

    # VL-Fault PARSEC validation (ReD Fig. 16: 4F & 8F on fluidanimate_roi & dual_bs_fa at 20x)
    vl4 = "{D_0_0,U_1_1,D_2_2,U_3_3}"
    vl8 = "{D_0_0,D_1_1,D_2_2,D_3_3,U_0_0,U_1_1,U_2_2,U_3_3}"
    for bm in ["fluidanimate_roi", "dual_bs_fa"]:
        tpath = os.path.join(TRACE_DIR, f"{bm}_deft.trace")
        for fcnt, fstr in [(4, vl4), (8, vl8)]:
            for rout, label in [("deft", "ReD_Opt"), ("deft_dis", "ReD_Dis"), ("deft_ran", "DeFT_Ran")]:
                cfg = make_deft_trace_cfg(tpath, 20.0, rout, 2, vl_faults=fstr)
                jobs_a.append((("deft_red_vlfault_parsec", bm, 20.0, fcnt, label), cfg))

    # ---------------- Suite B: BookSim Pitstop 6-Class Coherence PARSEC Trace Replay ----------------
    # Exact pitstop_mesh.cpp 6-class VC encoding:
    #   Escape_6_2: 6 VNs x 2 VCs = 12 VCs (rf=escape_vc, scheme=none)
    #   SWAP/SPIN/DRAIN_6_2: 6 VNs x 2 VCs + 6 recovery lanes = 18 VCs
    #   Pitstop_0_2 / 0_4: 0 VNs, 2 or 4 shared VCs + 6 NI bypass lanes = 8 or 10 BookSim VCs
    jobs_b = []
    for bm in bmarks:
        tpath = os.path.join(TRACE_DIR, f"{bm}_pitstop.trace")
        for faults in [0, 12]:
            for scale in [6.0, 14.0]:
                if faults == 12 and scale == 6.0:
                    continue
                for label, rout, scheme, nvcs in [
                    ("Escape_6VN_2VC",  "escape_vc", "none",    12),
                    ("SWAP_6VN_2VC",    "pitstop",   "swap",    18),
                    ("SPIN_6VN_2VC",    "pitstop",   "spin",    18),
                    ("DRAIN_6VN_2VC",   "pitstop",   "drain",   18),
                    ("Pitstop_0VN_2VC", "pitstop",   "pitstop",  8),
                    ("Pitstop_0VN_4VC", "pitstop",   "pitstop", 10),
                ]:
                    cfg = make_pitstop_trace_cfg(tpath, scale, rout, scheme, nvcs, faults)
                    jobs_b.append((("pitstop_parsec", bm, scale, faults, label), cfg))

    only_b = ("--only-b" in sys.argv)
    if not only_b:
        print(f"Running {len(jobs_a)} DeFT/ReD + {len(jobs_b)} Pitstop BookSim PARSEC trace replays across 8 cores...", flush=True)
    else:
        jobs_a = []
        print(f"Running {len(jobs_b)} Pitstop 6-class BookSim PARSEC trace replays across 8 cores...", flush=True)
    rows_a, rows_b = [], []
    with ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
        futs_a = [pool.submit(run_job_booksim, j) for j in jobs_a]
        futs_b = [pool.submit(run_job_booksim, j) for j in jobs_b]
        for fut in as_completed(futs_a):
            (suite, bm, scale, fcnt, label), res = fut.result()
            rows_a.append({
                "suite": suite, "benchmark": bm, "scale": scale, "faults": fcnt, "scheme": label,
                "ok": int(res.get("ok", False)),
                "plat_cyc": res.get("plat", ""), "nlat_cyc": res.get("nlat", ""),
                "p99_cyc": res.get("p99", ""), "hops": res.get("hops", ""),
                "cycles": res.get("cycles", ""), "energy_proxy": res.get("energy_proxy", ""),
            })
        for fut in as_completed(futs_b):
            (suite, bm, scale, fcnt, label), res = fut.result()
            rows_b.append({
                "suite": suite, "benchmark": bm, "scale": scale, "faults": fcnt, "scheme": label,
                "ok": int(res.get("ok", False)),
                "plat_cyc": res.get("plat", ""), "nlat_cyc": res.get("nlat", ""),
                "p99_cyc": res.get("p99", ""), "hops": res.get("hops", ""),
                "cycles": res.get("cycles", ""),
            })

    if rows_a:
        rows_a.sort(key=lambda r: (r["suite"], r["benchmark"], r["scale"], r["faults"], r["scheme"]))
        csv_a = os.path.join(OUT_DIR, "booksim_deft_red_parsec.csv")
        with open(csv_a, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows_a[0].keys()))
            w.writeheader()
            w.writerows(rows_a)

    rows_b.sort(key=lambda r: (r["faults"], r["benchmark"], r["scale"], r["scheme"]))
    csv_b = os.path.join(OUT_DIR, "booksim_pitstop_parsec.csv")
    with open(csv_b, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_b[0].keys()))
        w.writeheader()
        w.writerows(rows_b)

    print(f"BookSim PARSEC suites finished in {time.time() - t0:.1f}s! ({len(rows_a)} + {len(rows_b)} runs)", flush=True)
    if only_b:
        return

    # ---------------- Suite C: Native Noxim-3.5D Empirical PARSEC Traffic Table ----------------
    t1 = time.time()
    jobs_c = []
    vl8_d, vl8_u = {0: [0], 1: [1], 2: [2], 3: [3]}, {0: [0], 1: [1], 2: [2], 3: [3]}
    for bm in bmarks:
        tbl = os.path.join(TRACE_DIR, f"{bm}.noxim.tbl")
        for pir in [0.002, 0.004, 0.006, 0.008, 0.010]:
            jobs_c.append((("noxim_parsec_0f", bm, 0, "DEFT_0f", pir), tbl, pir, "opt", None, None))
        for vl_mode, label in [("opt", "ReD_Opt_8f"), ("dis", "ReD_Dis_8f"), ("ran", "DeFT_Ran_8f")]:
            for pir in [0.004, 0.006, 0.008]:
                jobs_c.append((("noxim_parsec_8f", bm, 8, label, pir), tbl, pir, vl_mode, vl8_d, vl8_u))

    print(f"Running {len(jobs_c)} Native Noxim-3.5D PARSEC TRAFFIC_TABLE_BASED runs...", flush=True)
    rows_c = []
    with ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
        for fut in as_completed([pool.submit(run_job_noxim, j) for j in jobs_c]):
            (suite, bm, fcnt, label, pir), res = fut.result()
            rows_c.append({
                "suite": suite, "benchmark": bm, "faults": fcnt, "scheme": label, "pir": pir,
                "ok": int(res["ok"]),
                "delay_cyc": round(res["delay"], 3) if res["ok"] else "",
                "tp_flits_cyc": round(res["tp"], 4) if res["ok"] else "",
                "e_total_uj": round(res["e_tot"] * 1e6, 4) if (res["ok"] and res["e_tot"] is not None) else "",
                "e_dyn_uj": round(res["e_dyn"] * 1e6, 4) if (res["ok"] and res["e_dyn"] is not None) else "",
                "e_stat_uj": round(res["e_stat"] * 1e6, 4) if (res["ok"] and res["e_stat"] is not None) else "",
                "rx_pkts": res["rx_pkts"],
            })

    rows_c.sort(key=lambda r: (r["suite"], r["benchmark"], r["faults"], r["scheme"], r["pir"]))
    csv_c = os.path.join(OUT_DIR, "noxim_parsec_table.csv")
    with open(csv_c, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_c[0].keys()))
        w.writeheader()
        w.writerows(rows_c)
    print(f"Native Noxim PARSEC table finished in {time.time() - t1:.1f}s ({len(rows_c)} runs)! Total={time.time()-t0:.1f}s")


if __name__ == "__main__":
    main()
