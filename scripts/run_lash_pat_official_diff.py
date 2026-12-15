#!/usr/bin/env python3
"""Priority-1 Verification 1C:
Causal Decomposition of the LASH-PAT vs SCB Discrepancy (+14.85% vs Paper +31.9%)
& Official Orion 3.0 Router Power Calibration across ALL 10 ICI topologies (5 seeds):

  Stage 0 (Baseline — Our BookSim 2.0 `table_sf_mode=1`):
    Joint multi-port x 4-VC `IQRouter::_VCAllocEvaluate`, `islip`, `credit_delay=1`, `3x ZLL` sat
  Stage 1 (+ Official `spcl/LASH-PAT` Single-Choice SF `table_sf_mode=2`):
    Exact mirror of `external/LASH-PAT/booksim2/src/networks/adaptive_selection.cpp`
    (greedy min used credit -> returns ONE SINGLE `(out_port, vc, vc)`!)
  Stage 2 (+ Official `external/LASH-PAT/config.py` BookSim Microarch):
    `table_sf_mode=2` + `vc_allocator=separable_input_first` + `sw_allocator=separable_input_first`
    + `credit_delay=0` + `2x ZLL` saturation factor
  Orion 3.0 Calibration:
    Runs official `external/LASH-PAT/orion3/orion_router` (45nm -> 7nm DeepScaleTool x0.2473)
    for every distinct router radix across all 10 topologies and compares against our analytical model!

Outputs:
  - results/lash_pat/lash_pat_official_vs_custom_diff.csv
  - results/lash_pat/lash_pat_official_vs_custom_diff.svg
"""

from __future__ import annotations

import csv
import math
import os
import re
import statistics
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib_cache")

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
BOOKSIM = ROOT / "src" / "booksim"
BUILDER = ROOT / "scripts" / "lash_pat_builder"
OFFICIAL_DIR = ROOT / "external" / "LASH-PAT"
OUT_DIR = ROOT / "results" / "lash_pat"
TMP_DIR = OUT_DIR / "tmp_p1"
BASE_CFG = TMP_DIR / "anynet_base.cfg"

sys.path.insert(0, str(OFFICIAL_DIR))

TOPOS = ["M", "T", "FT", "HM", "FHT", "HC", "DBF", "BD", "KS", "KL"]
TOPO_OFFICIAL = [
    ("M", "mesh", 64), ("T", "torus", 64), ("FT", "folded_torus", 64),
    ("HM", "hexamesh", 61), ("FHT", "foldedhexatorus", 61), ("HC", "hypercube", 64),
    ("DBF", "double_butterfly", 64), ("BD", "butterdonut", 64),
    ("KS", "kite_small", 64), ("KL", "kite_large", 64),
]
SEEDS = [42, 137, 256, 512, 1024]
PKT_SIZE = 4


def harmonic_mean(vals):
    pos = [v for v in vals if v is not None and v > 0]
    return len(pos) / sum(1.0 / v for v in pos) if pos else 0.0


def geom_mean(vals):
    pos = [v for v in vals if v is not None and v > 0]
    return math.exp(sum(math.log(v) for v in pos) / len(pos)) if pos else 1.0


def run_bs(net_f: str, rt_f: str, traffic: str, flit_rate: float, seed: int,
           sf_mode: int, alloc: str, credit_delay: int):
    cmd = [
        str(BOOKSIM), str(BASE_CFG),
        "topology=anynet",
        f"network_file={net_f}",
        f"routing_table_file={rt_f}",
        "routing_function=table_adapt",
        "anynet_quiet=1",
        f"table_sf_mode={sf_mode}",
        "num_vcs=4",
        "vc_buf_size=8",
        f"packet_size={PKT_SIZE}",
        "routing_delay=1",
        "vc_alloc_delay=1",
        "sw_alloc_delay=1",
        f"credit_delay={credit_delay}",
        "speculative=0",
        f"vc_allocator={alloc}",
        f"sw_allocator={alloc}",
        "alloc_iters=1",
        "wait_for_tail_credit=0",
        f"traffic={traffic}",
        f"injection_rate={flit_rate / PKT_SIZE:.6f}",
        "sim_type=latency",
        "sample_period=500",
        "warmup_periods=2",
        "max_samples=5",
        "latency_thres=350.0",
        "deadlock_warn_timeout=200",
        f"seed={seed}",
    ]
    try:
        out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=15).stdout
    except subprocess.TimeoutExpired:
        return "TIMEOUT", None, None

    if "Possible network deadlock" in out:
        return "DEADLOCK", None, None
    unstable = "Simulation unstable" in out or "exceeded 350 cycles" in out or "exceeded 500 cycles" in out
    ml = re.findall(r"Packet latency average\s*=\s*([0-9.eE+-]+)", out)
    ma = re.findall(r"Accepted flit rate average\s*=\s*([0-9.eE+-]+)", out)
    lat = float(ml[-1]) if ml else None
    acc = float(ma[-1]) if ma else None
    if unstable or lat is None or lat > 350.0:
        return "SAT", lat, acc
    return "OK", lat, acc


def eval_stage_bundle(args):
    topo, rf, seed = args
    nl = 4
    ap = 3 if rf == "LASH_PAT" else 0
    prefix = str(TMP_DIR / f"p1_{topo}_{rf}_s{seed}")
    subprocess.run(
        [str(BUILDER), topo, rf, "4", str(nl), str(ap), "All", str(seed), prefix],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, check=True,
    )
    net_f, rt_f = prefix + ".anynet", prefix + ".rt"

    # Evaluate Stage 1 (Official single-choice SF, islip, cd=1, 3x ZLL) &
    # Stage 2 (Official single-choice SF, separable_input_first, cd=0, 2x ZLL)
    # on BOTH uniform & randperm!
    out_rows = []
    configs = [
        ("Stage1_OfficialSF",      2, "islip",                 1, 3.0),
        ("Stage2_OfficialFullCfg", 2, "separable_input_first", 0, 2.0),
    ]
    for stg_name, sf_mode, alloc, cd, sat_fac in configs:
        for tr in ("uniform", "randperm"):
            st_z, zll, _ = run_bs(net_f, rt_f, tr, 0.004, seed, sf_mode, alloc, cd)
            z_ref = zll if (zll and zll > 10.0) else 80.0
            lo, hi = 0.008, 0.64
            best = 0.008
            probe = 0.08
            while probe <= 0.64:
                st, lat, acc = run_bs(net_f, rt_f, tr, probe, seed, sf_mode, alloc, cd)
                ok = (st == "OK" and lat is not None and lat <= sat_fac * z_ref and acc is not None and acc >= 0.88 * probe)
                if ok:
                    lo = probe
                    best = max(best, acc)
                    probe *= 2.0
                else:
                    hi = probe
                    break
            if probe > 0.64:
                hi = 0.72
            for _ in range(4):
                mid = 0.5 * (lo + hi)
                st, lat, acc = run_bs(net_f, rt_f, tr, mid, seed, sf_mode, alloc, cd)
                ok = (st == "OK" and lat is not None and lat <= sat_fac * z_ref and acc is not None and acc >= 0.88 * mid)
                if ok:
                    lo = mid
                    best = max(best, acc)
                else:
                    hi = mid
            out_rows.append((stg_name, topo, rf, tr, seed, round(best, 4), round(zll, 2) if zll else None))

    for p in (net_f, rt_f):
        try:
            os.remove(p)
        except OSError:
            pass
    return out_rows


def measure_official_orion3():
    import config as cfg
    import generate_network as gn
    import insert_parameters as ip
    import run_orion as ro

    old_cwd = os.getcwd()
    os.chdir(str(OFFICIAL_DIR))
    adj_by_code = {}
    all_radices = set()
    for code, topo_name, n_r in TOPO_OFFICIAL:
        exp = {}
        ip.insert_technology_dependent_parameters(exp, topo_name)
        nw = gn.generate_network(
            n_r, topo_name, 1, exp["link_latency_function"], exp["node_link_latency"], exp["width"], exp["height"]
        )
        adj_by_code[code] = nw["adj_list"]
        for nbrs in nw["adj_list"]:
            all_radices.add(len(nbrs) + 1)

    rad_power = {}
    for rad in sorted(all_radices):
        ro.export_router_to_orion(rad, int(1e9), 64, 4, 8)
        subprocess.run(["make", "-B"], cwd=str(OFFICIAL_DIR / "orion3"),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True)
        out = subprocess.run(["./orion_router"], cwd=str(OFFICIAL_DIR / "orion3"),
                             capture_output=True, text=True, check=True).stdout
        p45 = 0.0
        for line in out.splitlines():
            m = re.match(r"^\s*(P[A-Za-z0-9_]+):\s*([0-9.eE+-]+)\s*$", line)
            if m and not m.group(1).endswith("total"):
                p45 += float(m.group(2))
        p7 = p45 * cfg.power_scaling_factor_45nm_to_7nm
        rad_power[rad] = (p45, p7)
    os.chdir(old_cwd)
    return adj_by_code, rad_power


def main():
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    BASE_CFG.write_text("topology = anynet;\n")

    # 1. Load Stage 0 (Our Baseline: table_sf_mode=1, islip, cd=1, 3x ZLL) from 5-seed CSV
    data = {}  # (stage, topo, rf, tr) -> list[sat_tp]
    with (OUT_DIR / "lash_pat_all_results.csv").open() as f:
        for r in csv.DictReader(f):
            if r["tag"] == "main" and r["rf"] in ("LASH_PAT", "SCB") and r["traffic"] in ("uniform", "randperm") and r["sat_tp"]:
                data.setdefault(("Stage0_Joint4VC", r["topo"], r["rf"], r["traffic"]), []).append(float(r["sat_tp"]))

    # 2. Run Stage 1 & Stage 2 across ALL 10 topologies x {LASH_PAT, SCB} x 5 seeds = 100 bundles (~60-90s!)
    jobs = [(t, rf, s) for t in TOPOS for rf in ("LASH_PAT", "SCB") for s in SEEDS]
    print(f"Running {len(jobs)} causal-decomposition bundles (Stage 1 + Stage 2, 10 topos x 5 seeds)...", flush=True)
    done = 0
    with ProcessPoolExecutor(max_workers=16) as ex:
        for fut in as_completed([ex.submit(eval_stage_bundle, j) for j in jobs]):
            for stg, topo, rf, tr, seed, tp, zll in fut.result():
                data.setdefault((stg, topo, rf, tr), []).append(tp)
            done += 1
            if done % 25 == 0 or done == len(jobs):
                print(f"  Progress: {done}/{len(jobs)} bundles complete", flush=True)

    # 3. Official Orion 3.0 Power Calibration
    print("\nRunning Official Orion 3.0 (45nm -> 7nm DeepScaleTool x0.2473)...", flush=True)
    adj_by_code, rad_power = measure_official_orion3()
    for rad, (p45, p7) in sorted(rad_power.items()):
        our_mw = 18.0 + 3.5 * (rad - 1) * 4
        print(f"  Radix {rad}: Official Orion3 45nm={p45:6.2f} mW -> 7nm={p7:5.2f} mW | Our analytical={our_mw:5.2f} mW")

    # 4. Compute & display exact 20-pair (10 topos x U, RP) geometric mean LASH-PAT vs SCB for all 3 stages!
    stages = ["Stage0_Joint4VC", "Stage1_OfficialSF", "Stage2_OfficialFullCfg"]
    stage_gm = {}
    print("\n=== Causal Decomposition of LASH-PAT vs SCB Gain (5 Seeds, 20 Topo-Traffic Pairs) ===")
    for stg in stages:
        ratios = []
        wins = 0
        for t in TOPOS:
            for tr in ("uniform", "randperm"):
                lp = harmonic_mean(data[(stg, t, "LASH_PAT", tr)])
                scb = harmonic_mean(data[(stg, t, "SCB", tr)])
                ratios.append(lp / scb)
                if lp >= scb:
                    wins += 1
        gm_pct = (geom_mean(ratios) - 1.0) * 100.0
        stage_gm[stg] = gm_pct
        print(f"  {stg:24s} | GeoMean LASH-PAT vs SCB = {gm_pct:+6.2f}% | LASH-PAT beats SCB in {wins}/20 pairs")

    # Save detailed per-topology CSV
    rows = []
    for code, topo_name, n_r in TOPO_OFFICIAL:
        orion_w = sum(rad_power[len(nbrs) + 1][1] for nbrs in adj_by_code[code]) * 1e-3
        avg_deg = statistics.mean(len(nbrs) for nbrs in adj_by_code[code])
        analyt_w = n_r * (18.0 + 3.5 * avg_deg * 4) * 1e-3
        for tr in ("uniform", "randperm"):
            row = {"topo": code, "traffic": tr, "orion3_7nm_total_W": round(orion_w, 3), "analytical_total_W": round(analyt_w, 3)}
            for stg in stages:
                lp = harmonic_mean(data[(stg, code, "LASH_PAT", tr)])
                scb = harmonic_mean(data[(stg, code, "SCB", tr)])
                row[f"{stg}_lp"] = round(lp, 4)
                row[f"{stg}_scb"] = round(scb, 4)
                row[f"{stg}_gain_pct"] = round((lp / scb - 1.0) * 100.0, 2)
            rows.append(row)

    csv_path = OUT_DIR / "lash_pat_official_vs_custom_diff.csv"
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"\nSaved CSV: {csv_path}")

    # Plot 2-panel publication matplotlib SVG
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.6, 4.7), dpi=150)

    # Panel (a): Causal Decomposition Waterfall / Bar across the 3 stages + Paper Reference (+31.9%)
    s_labels = [
        "Stage 0\nJoint 4-VC SF\n(islip, 3×ZLL)",
        "Stage 1\n+ Official Single-VC\nSF (adaptive_sel)",
        "Stage 2\n+ Official Alloc/CD\n(sep_in, cd=0, 2×ZLL)",
        "Paper Table III\n(spcl/LASH-PAT\nReference)",
    ]
    s_vals = [
        stage_gm["Stage0_Joint4VC"],
        stage_gm["Stage1_OfficialSF"],
        stage_gm["Stage2_OfficialFullCfg"],
        31.90,
    ]
    s_cols = ["#1f77b4", "#ff7f0e", "#2ca02c", "#111111"]
    bars = ax1.bar(np.arange(4), s_vals, width=0.55, color=s_cols, edgecolor="#333", linewidth=0.8)
    for b, v in zip(bars, s_vals):
        ax1.text(b.get_x() + b.get_width() / 2, v + 0.8, f"+{v:.2f}%", ha="center", va="bottom", fontsize=9.5, fontweight="bold")
    ax1.set_xticks(np.arange(4))
    ax1.set_xticklabels(s_labels, fontsize=8.5)
    ax1.set_ylabel("LASH-PAT vs SCB Saturation Throughput Gain (%)")
    ax1.set_ylim(0, max(s_vals) * 1.18)
    ax1.set_title("(a) Causal Decomposition of LASH-PAT vs SCB Gain (20 Pairs)")
    ax1.grid(axis="y", linestyle="--", alpha=0.4)

    # Panel (b): Official Orion 3.0 7nm Total Router Power vs Analytical Model across all 10 topologies
    x = np.arange(len(TOPOS))
    orion_ws = [sum(rad_power[len(nbrs) + 1][1] for nbrs in adj_by_code[c]) * 1e-3 for c in TOPOS]
    analyt_ws = [
        n_r * (18.0 + 3.5 * statistics.mean(len(nbrs) for nbrs in adj_by_code[c]) * 4) * 1e-3
        for c, _, n_r in TOPO_OFFICIAL
    ]
    w2 = 0.36
    ax2.bar(x - w2 / 2, orion_ws, w2, label="Official Orion 3.0 (45nm→7nm ×0.2473)", color="#2ca02c")
    ax2.bar(x + w2 / 2, analyt_ws, w2, label="Our Analytical Router Power Model", color="#17becf")
    ax2.set_xticks(x)
    ax2.set_xticklabels(TOPOS, fontsize=9)
    ax2.set_ylabel("Total Network Router Power (W @ 1 GHz)")
    ax2.set_title("(b) Official Orion 3.0 (7nm) vs Our Analytical Model")
    ax2.grid(axis="y", linestyle="--", alpha=0.4)
    ax2.legend(fontsize=8.3)

    fig.suptitle("LASH-PAT Priority-1 Verification: Selection Function Ablation & Orion 3.0 Calibration", fontsize=12.5, fontweight="bold")
    fig.tight_layout()
    svg_path = OUT_DIR / "lash_pat_official_vs_custom_diff.svg"
    fig.savefig(svg_path, format="svg")
    print(f"Saved SVG: {svg_path}")

    # Cleanup temp dir
    try:
        for f in TMP_DIR.iterdir():
            f.unlink()
        TMP_DIR.rmdir()
    except OSError:
        pass


if __name__ == "__main__":
    main()
