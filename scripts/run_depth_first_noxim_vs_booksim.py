#!/usr/bin/env python3
"""Priority-2 Cross-Simulator Verification:
Official SystemC `CEA-LIST/Noxim-3.5D` vs BookSim 2.0 (`chiplet_mesh` / `chiplet_35d`)
on Depth-First (Million et al., IEEE JETCAS Dec 2025) Figs. 11(a,b), 12, and 15!

Runs official `external/Noxim-3.5D/bin/noxim` with the paper's exact YAML topologies:
  - Fig. 11(a,b): 2D5MultiMeshBaselineI1VC.yaml (Depth-First 1-VC interp) vs
                  2D5MultiMeshBaseline.yaml (DeFT, VDA 2-VC interp)
  - Fig. 12:      3D5MultiMeshBaseline.yaml (Uniform, 25%, 50%, 75% local_chiplet)
  - Fig. 15:      other/depth_first_5/3D5Baseline.yaml (Nearest VL) vs
                  other/depth_first_5/3D5BaselineWithVLMapping.yaml (Optimized VL)

Overlays Noxim-3.5D directly against BookSim 2.0 (4-stage buf=4 & 2-stage buf=8 ablation)!
Outputs:
  - results/depth_first/depth_first_noxim_vs_booksim.csv
  - results/depth_first/depth_first_noxim_vs_booksim.svg
"""

from __future__ import annotations

import csv
import os
import re
import statistics
import subprocess
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib_cache")

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
NOXIM_DIR = ROOT / "external" / "Noxim-3.5D"
NOXIM_BIN = NOXIM_DIR / "bin" / "noxim"
POWER_YAML = NOXIM_DIR / "bin" / "power.yaml"
OUT_DIR = ROOT / "results" / "depth_first"

SEEDS = [42, 137, 256]


def run_noxim_point(task: tuple):
    group, series, cfg_rel, routing, traffic_args, pir, seed = task
    sim_cyc = "15000" if group == "Fig12_35D_Local" else "30000"
    cmd = [
        str(NOXIM_BIN),
        "-config", str(NOXIM_DIR / cfg_rel),
        "-power", str(POWER_YAML),
        "-routing", routing,
        "-traffic", *traffic_args,
        "-pir", f"{pir:.4f}", "poisson",
        "-sim", sim_cyc,
        "-warmup", "2000",
        "-buffer", "4",
        "-seed", str(seed),
    ]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=180)
        out = proc.stdout
    except subprocess.TimeoutExpired:
        return (group, series, pir, seed, "TIMEOUT", None, None, None)

    def grab(pat):
        m = re.findall(pat, out)
        return float(m[-1]) if m else None

    delay = grab(r"Global average delay \(cycles\):\s*([0-9.eE+-]+)")
    tp_ip = grab(r"Average IP throughput \(flits/cycle/IP\):\s*([0-9.eE+-]+)")
    ratio = grab(r"Received/Ideal flits Ratio:\s*([0-9.eE+-]+)")
    if delay is None:
        status = "ERR"
    elif delay > 300.0 or (ratio is not None and ratio < 0.85):
        status = "SAT"
    else:
        status = "OK"
    return (group, series, pir, seed, status, delay, tp_ip, ratio)


def agg_series(rows, group, series):
    by_pir = {}
    for r in rows:
        if r["group"] == group and r["series"] == series and r["delay"] is not None:
            by_pir.setdefault(r["pir"], []).append((r["delay"], r["tp_ip"], r["status"]))
    pts = []
    for pir in sorted(by_pir):
        vals = by_pir[pir]
        avg_d = statistics.mean(v[0] for v in vals)
        avg_tp = statistics.mean(v[1] for v in vals if v[1] is not None)
        pts.append((pir, avg_d, avg_tp))
    return pts


def sat_pir(pts, thresh=150.0):
    ok = [p for p, d, _ in pts if d <= thresh]
    return ok[-1] if ok else 0.0


def main():
    tasks = []

    # 1. Fig. 11(a): 2.5D Uniform (Depth-First 1-VC interp vs DeFT 2-VC vs VDA 2-VC)
    pirs_11a = [round(0.001 + 0.001 * i, 4) for i in range(11)]  # 0.001 .. 0.011
    for s in SEEDS:
        for p in pirs_11a:
            tasks.append(("Fig11a_Uniform", "Depth-First (Noxim)", "config_examples/2D5MultiMeshBaselineI1VC.yaml", "DEPTH_FIRST", ["random"], p, s))
            tasks.append(("Fig11a_Uniform", "DeFT (Noxim)",        "config_examples/2D5MultiMeshBaseline.yaml",     "DEFT",        ["random"], p, s))
            tasks.append(("Fig11a_Uniform", "VDA (Noxim)",         "config_examples/2D5MultiMeshBaseline.yaml",     "VDA",         ["random"], p, s))

    # 2. Fig. 11(b): 2.5D 50% Local Chiplet
    pirs_11b = [round(0.001 + 0.001 * i, 4) for i in range(14)]  # 0.001 .. 0.014
    for s in SEEDS:
        for p in pirs_11b:
            tasks.append(("Fig11b_Local50", "Depth-First (Noxim)", "config_examples/2D5MultiMeshBaselineI1VC.yaml", "DEPTH_FIRST", ["local_chiplet", "0.5"], p, s))
            tasks.append(("Fig11b_Local50", "DeFT (Noxim)",        "config_examples/2D5MultiMeshBaseline.yaml",     "DEFT",        ["local_chiplet", "0.5"], p, s))
            tasks.append(("Fig11b_Local50", "VDA (Noxim)",         "config_examples/2D5MultiMeshBaseline.yaml",     "VDA",         ["local_chiplet", "0.5"], p, s))

    # 3. Fig. 12: 3.5D Baseline (Uniform, 25%, 50%, 75% Local)
    pirs_12 = [round(0.001 + 0.002 * i, 4) for i in range(8)]  # 0.001 .. 0.015
    for s in SEEDS:
        for p in pirs_12:
            tasks.append(("Fig12_35D_Local", "Uniform",   "config_examples/3D5MultiMeshBaseline.yaml", "DEPTH_FIRST", ["random"], p, s))
            tasks.append(("Fig12_35D_Local", "25% Local", "config_examples/3D5MultiMeshBaseline.yaml", "DEPTH_FIRST", ["local_chiplet", "0.25"], p, s))
            tasks.append(("Fig12_35D_Local", "50% Local", "config_examples/3D5MultiMeshBaseline.yaml", "DEPTH_FIRST", ["local_chiplet", "0.50"], p, s))
            tasks.append(("Fig12_35D_Local", "75% Local", "config_examples/3D5MultiMeshBaseline.yaml", "DEPTH_FIRST", ["local_chiplet", "0.75"], p, s))

    # 4. Fig. 15: 3.5D VL Selection (Nearest vs Optimized, Uniform & 50% Local)
    pirs_15 = [round(0.001 + 0.001 * i, 4) for i in range(11)]  # 0.001 .. 0.011
    for s in SEEDS:
        for p in pirs_15:
            tasks.append(("Fig15_VLSelect", "Nearest (Uniform)",   "other/depth_first_5/3D5Baseline.yaml",              "DEPTH_FIRST", ["random"], p, s))
            tasks.append(("Fig15_VLSelect", "Optimized (Uniform)", "other/depth_first_5/3D5BaselineWithVLMapping.yaml", "DEPTH_FIRST", ["random"], p, s))
            tasks.append(("Fig15_VLSelect", "Nearest (50% Loc)",   "other/depth_first_5/3D5Baseline.yaml",              "DEPTH_FIRST", ["local_chiplet", "0.50"], p, s))
            tasks.append(("Fig15_VLSelect", "Optimized (50% Loc)", "other/depth_first_5/3D5BaselineWithVLMapping.yaml", "DEPTH_FIRST", ["local_chiplet", "0.50"], p, s))

    print(f"Running {len(tasks)} official SystemC Noxim-3.5D simulations across 16 CPU cores...", flush=True)
    rows = []
    done = 0
    with ProcessPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(run_noxim_point, t) for t in tasks]
        for fut in as_completed(futs):
            g, ser, pir, seed, st, delay, tp_ip, ratio = fut.result()
            rows.append({
                "group": g, "series": ser, "pir": pir, "seed": seed,
                "status": st, "delay": delay, "tp_ip": tp_ip, "rx_ideal_ratio": ratio,
            })
            done += 1
            if done % 100 == 0 or done == len(tasks):
                print(f"  Progress: {done}/{len(tasks)} Noxim runs complete", flush=True)

    rows.sort(key=lambda r: (r["group"], r["series"], r["pir"], r["seed"]))
    csv_path = OUT_DIR / "depth_first_noxim_vs_booksim.csv"
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["group", "series", "pir", "seed", "status", "delay", "tp_ip", "rx_ideal_ratio"])
        w.writeheader()
        w.writerows(rows)
    print(f"\nSaved Noxim-3.5D CSV: {csv_path}")

    # Print summary table
    for g in ["Fig11a_Uniform", "Fig11b_Local50", "Fig12_35D_Local", "Fig15_VLSelect"]:
        print(f"\n=== Official Noxim-3.5D: {g} ===")
        sers = list(dict.fromkeys(r["series"] for r in rows if r["group"] == g))
        for ser in sers:
            pts = agg_series(rows, g, ser)
            zll = pts[0][1] if pts else float("nan")
            sp = sat_pir(pts, thresh=150.0)
            max_tp = max((tp for _, _, tp in pts), default=0.0)
            print(f"  {ser:22s} | ZLL={zll:5.1f} cyc | sat_PIR(<=150cyc)={sp:.4f} | max_IP_tp={max_tp:.4f}")

    # Load BookSim 2.0 Fig. 11 microarch ablation for direct overlay!
    bs_ab = {}
    ab_csv = OUT_DIR / "fig11_microarch_ablation.csv"
    if ab_csv.exists():
        with ab_csv.open() as f:
            for r in csv.DictReader(f):
                if r["pkt_latency"]:
                    bs_ab.setdefault((r["config"], r["algo"]), []).append((float(r["pir"]), float(r["pkt_latency"])))

    # Render crisp 4-panel matplotlib comparison SVG!
    fig, axes = plt.subplots(2, 2, figsize=(12.6, 8.6), dpi=150)

    # Panel (a): Fig. 11(a) Uniform — Official Noxim-3.5D vs BookSim 2.0 (4-stage buf=4 & 2-stage buf=8)
    ax = axes[0, 0]
    styles_11 = [
        ("Depth-First (Noxim)", "#111111", "o-",  2.4),
        ("DeFT (Noxim)",        "#d62728", "s-",  2.0),
        ("VDA (Noxim)",         "#2ca02c", "^-",  2.0),
    ]
    for ser, col, fmt, lw in styles_11:
        pts = agg_series(rows, "Fig11a_Uniform", ser)
        xs = [p for p, d, _ in pts if d <= 220]
        ys = [d for p, d, _ in pts if d <= 220]
        ax.plot(xs, ys, fmt, color=col, linewidth=lw, markersize=4.8, label=ser)
    # Overlay BookSim 4-stage buf=4 & 2-stage buf=8 for Depth-First & DeFT
    for cfg_name, algo, lbl, col, ls in [
        ("4-Stage, buf=4 (BookSim Default)", "Depth-First (2VC/1VC)", "Depth-First (BookSim 4-stg, b=4)", "#1f77b4", "--"),
        ("4-Stage, buf=4 (BookSim Default)", "DeFT (2VC/2VC)",        "DeFT (BookSim 4-stg, b=4)",        "#ff7f0e", "--"),
        ("2-Stage, buf=8 (Shallow+FullBuf)", "Depth-First (2VC/1VC)", "Depth-First (BookSim 2-stg, b=8)", "#1f77b4", ":"),
        ("2-Stage, buf=8 (Shallow+FullBuf)", "DeFT (2VC/2VC)",        "DeFT (BookSim 2-stg, b=8)",        "#ff7f0e", ":"),
    ]:
        pts = sorted(bs_ab.get((cfg_name, algo), []))
        xs = [p for p, d in pts if d <= 220]
        ys = [d for p, d in pts if d <= 220]
        if xs:
            ax.plot(xs, ys, ls, color=col, linewidth=1.8, label=lbl)
    ax.set_title("(a) Fig. 11(a) 2.5D Uniform: Official Noxim-3.5D vs BookSim 2.0")
    ax.set_xlabel("Packet Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("Average Packet Latency (cycles)")
    ax.set_ylim(0, 220)
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend(fontsize=7.2, loc="upper right")

    # Panel (b): Fig. 11(b) 50% Local — Official Noxim-3.5D
    ax = axes[0, 1]
    for ser, col, fmt, lw in styles_11:
        pts = agg_series(rows, "Fig11b_Local50", ser)
        xs = [p for p, d, _ in pts if d <= 220]
        ys = [d for p, d, _ in pts if d <= 220]
        ax.plot(xs, ys, fmt, color=col, linewidth=lw, markersize=4.8, label=ser)
    ax.set_title("(b) Fig. 11(b) 2.5D 50% Local: Official Noxim-3.5D (3 Seeds)")
    ax.set_xlabel("Packet Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("Average Packet Latency (cycles)")
    ax.set_ylim(0, 220)
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend(fontsize=8.2)

    # Panel (c): Fig. 12 3.5D Local Ratio — Official Noxim-3.5D
    ax = axes[1, 0]
    for ser, col, fmt in [
        ("Uniform",   "#d62728", "o-"),
        ("25% Local", "#ff7f0e", "s-"),
        ("50% Local", "#2ca02c", "^-"),
        ("75% Local", "#1f77b4", "D-"),
    ]:
        pts = agg_series(rows, "Fig12_35D_Local", ser)
        xs = [p for p, d, _ in pts if d <= 220]
        ys = [d for p, d, _ in pts if d <= 220]
        ax.plot(xs, ys, fmt, color=col, linewidth=2.1, markersize=5, label=ser)
    ax.set_title("(c) Fig. 12 3.5D Local Traffic Ratio: Official Noxim-3.5D")
    ax.set_xlabel("Packet Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("Average Packet Latency (cycles)")
    ax.set_ylim(0, 220)
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend(fontsize=8.2)

    # Panel (d): Fig. 15 3.5D Nearest vs Optimized VL Selection — Official Noxim-3.5D
    ax = axes[1, 1]
    for ser, col, fmt in [
        ("Nearest (Uniform)",   "#d62728", "o--"),
        ("Optimized (Uniform)", "#d62728", "o-"),
        ("Nearest (50% Loc)",   "#1f77b4", "s--"),
        ("Optimized (50% Loc)", "#1f77b4", "s-"),
    ]:
        pts = agg_series(rows, "Fig15_VLSelect", ser)
        xs = [p for p, d, _ in pts if d <= 220]
        ys = [d for p, d, _ in pts if d <= 220]
        ax.plot(xs, ys, fmt, color=col, linewidth=2.1, markersize=4.8, label=ser)
    ax.set_title("(d) Fig. 15 3.5D VL Selection (Nearest vs Optimized): Official Noxim-3.5D")
    ax.set_xlabel("Packet Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("Average Packet Latency (cycles)")
    ax.set_ylim(0, 220)
    ax.grid(True, linestyle="--", alpha=0.4)
    ax.legend(fontsize=8.2)

    fig.suptitle("Depth-First (JETCAS 2025) Priority-2 Cross-Simulator Validation: Official SystemC Noxim-3.5D vs BookSim 2.0",
                 fontsize=13, fontweight="bold")
    fig.tight_layout()
    svg_path = OUT_DIR / "depth_first_noxim_vs_booksim.svg"
    fig.savefig(svg_path, format="svg")
    print(f"\nSaved Cross-Simulator SVG: {svg_path}")


if __name__ == "__main__":
    main()
