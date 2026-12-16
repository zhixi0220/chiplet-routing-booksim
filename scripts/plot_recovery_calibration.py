#!/usr/bin/env python3
"""
Unified Plotting Script for Deadlock Recovery Calibration & Cross-Simulator Verification:
  - BookSim 2.0 Precision Calibration & PARSEC Netrace Empirical Workloads
  - Native MIT DSENT 11nm/22nm/45nm Physical Area & Static Power Calibration
  - Native gem5 Garnet 3.0 Cross-Simulator Verification
"""

import csv
from collections import defaultdict
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
RES = ROOT / "results" / "deadlock_recovery_calibration"

plt.rcParams.update({
    "font.size": 9,
    "axes.titlesize": 10,
    "axes.labelsize": 9,
    "legend.fontsize": 7.5,
    "lines.linewidth": 1.6,
    "lines.markersize": 4.5,
    "figure.dpi": 150,
})

COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b"]
MARKERS = ["o", "s", "^", "D", "v", "P"]


def load_csv(name):
    p = RES / name
    if not p.exists():
        return []
    with open(p) as f:
        return list(csv.DictReader(f))


def tf(v):
    if v is None or v == "" or v == "None":
        return None
    try:
        x = float(v)
        return x if x == x else None
    except Exception:
        return None


def plot_booksim_precision_and_parsec():
    # 1a. SWAP Fig. 7 Delivery Ratio (%) & DISHA Flit-Normalized Load-Rate
    fig, axes = plt.subplots(2, 3, figsize=(14, 8))

    swap_rows = load_csv("swap_fig7_delivery_ratio.csv")
    for col, tr in enumerate(["uniform", "bitcomp"]):
        ax = axes[0, col]
        for idx, s in enumerate(["NoSWAP_1VC", "SWAP1_1VC", "NoSWAP_4VC", "SWAP1_4VC"]):
            pts = sorted([
                (tf(r["rate"]), min(100.0, (tf(r["delivery_ratio"]) or 0.0) * 100.0))
                for r in swap_rows if r["traffic"] == tr and r["scheme"] == s and tf(r["rate"]) is not None
            ])
            if pts:
                xs, ys = zip(*pts)
                ls = "--" if "NoSWAP" in s else "-"
                ax.plot(xs, ys, marker=MARKERS[idx], color=COLORS[idx], linestyle=ls, label=s)
        ax.set_title(f"SWAP Fig.7 Delivery Ratio ({tr})")
        ax.set_xlabel("Injection Rate (pkts/cycle/node)")
        ax.set_ylabel("Packets Received (%)")
        ax.set_ylim(-5, 108)
        ax.grid(True, linestyle="--", alpha=0.35)
        ax.legend()

    disha_rows = load_csv("disha_flit_normalized.csv")
    ax = axes[0, 2]
    for idx, s in enumerate(["DOR", "Duato", "DISHA_M0", "DISHA_M3"]):
        pts = sorted([
            (tf(r["rate"]), tf(r["avg_plat"]))
            for r in disha_rows if r["traffic"] == "uniform" and r["scheme"] == s
            and tf(r["avg_plat"]) is not None and tf(r["avg_plat"]) < 1400
        ])
        if pts:
            xs, ys = zip(*pts)
            ax.plot(xs, ys, marker=MARKERS[idx], color=COLORS[idx], label=s)
    ax.set_title("DISHA Flit-Normalized Load (Uniform)")
    ax.set_xlabel("Flit Injection Rate (flits/cycle/node)")
    ax.set_ylabel("Avg Packet Latency (cycles)")
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend()

    # 1b. Real PARSEC Netrace Empirical Matrix (blackscholes & fluidanimate)
    parsec = load_csv("parsec_netrace_evaluation.csv")
    panels = [
        (axes[1, 0], "parsec_mesh_f4", "blackscholes", ["EscapeVC", "SPIN", "SWAP_1", "DRAIN"],
         "PARSEC blackscholes: 8x8 Mesh (4 Faults)"),
        (axes[1, 1], "parsec_sb_f4", "fluidanimate", ["MTR", "DeFT", "RC", "UPP", "SteeredBubble"],
         "PARSEC fluidanimate: 4x(4x4) Interposer (4 VL Faults)"),
        (axes[1, 2], "parsec_ipdr_f4", "blackscholes", ["RC", "Composable", "DeFT", "VDA", "IPDR"],
         "PARSEC blackscholes: 4-Chiplet Passive (4 D2D Faults)"),
    ]
    for ax, exp_name, app, order, title in panels:
        sub = [r for r in parsec if r["exp"] == exp_name and r["traffic"] == app]
        for idx, s in enumerate(order):
            pts = sorted([
                (tf(r["rate"]), tf(r["avg_plat"]))
                for r in sub if r["scheme"] == s and tf(r["avg_plat"]) is not None and tf(r["avg_plat"]) < 900
            ])
            if pts:
                xs, ys = zip(*pts)
                ax.plot(xs, ys, marker=MARKERS[idx], color=COLORS[idx], label=s)
        ax.set_title(title)
        ax.set_xlabel("Injection Rate (pkts/cycle/node)")
        ax.set_ylabel("Avg Packet Latency (cycles)")
        ax.grid(True, linestyle="--", alpha=0.35)
        ax.legend()

    fig.suptitle("BookSim 2.0 Precision Calibration & Real PARSEC Netrace Empirical Workloads", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(RES / "booksim_precision_and_parsec.png")
    fig.savefig(RES / "booksim_precision_and_parsec.svg")
    plt.close(fig)


def plot_dsent_calibration():
    rows = load_csv("dsent_area_power_calibration.csv")
    if not rows:
        return
    fig, axes = plt.subplots(2, 2, figsize=(13, 8))
    groups = [
        (axes[0, 0], "DRAIN_Fig9", "DRAIN Fig.9 — MIT DSENT TG11LVT (11nm)"),
        (axes[0, 1], "SPIN_SWAP_Area", "SPIN Fig.10 & SWAP Fig.15 — DSENT Bulk22LVT (22nm)"),
        (axes[1, 0], "IPDR_Fig17", "IPDR Fig.17 — DSENT Bulk45LVT (45nm, 6-port Boundary)"),
        (axes[1, 1], "SteeredBubble_Fig10", "Steered Bubble Fig.10 — DSENT Bulk45LVT (45nm, 3-VN)"),
    ]
    for ax, paper, title in groups:
        sub = [r for r in rows if r["paper"] == paper]
        labels = [r["scheme"] for r in sub]
        areas = [tf(r["norm_area"]) or 0.0 for r in sub]
        pwrs = [tf(r["norm_static_power"]) or 0.0 for r in sub]
        x = np.arange(len(labels))
        w = 0.36
        ax.bar(x - w / 2, areas, w, label="Normalized Area", color="#1f77b4")
        ax.bar(x + w / 2, pwrs, w, label="Normalized Static Power", color="#ff7f0e")
        ax.axhline(1.0, color="gray", linestyle="--", linewidth=0.9)
        ax.set_xticks(x)
        ax.set_xticklabels(labels, rotation=18, ha="right", fontsize=8)
        ax.set_ylabel("Normalized to Baseline (=1.0)")
        ax.set_title(title)
        ax.grid(True, axis="y", linestyle="--", alpha=0.35)
        ax.legend()

    fig.suptitle("Native MIT DSENT Physical Area & Static Power Calibration (11nm / 22nm / 45nm)", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(RES / "dsent_area_power_calibration.png")
    fig.savefig(RES / "dsent_area_power_calibration.svg")
    plt.close(fig)


def plot_garnet_cross_verify():
    mesh = load_csv("garnet3_mesh_pipeline.csv")
    chip = load_csv("garnet3_chiplet_cross_verify.csv")
    fig, axes = plt.subplots(2, 2, figsize=(13, 8))

    # 3a. 8x8 Mesh: Garnet 1-cyc vs 2-cyc vs 3-cyc (XY, uniform & transpose)
    for col, tr, title in [
        (0, "uniform_random", "Garnet 3.0 Pipeline Shift (8x8 Mesh, Uniform)"),
        (1, "transpose", "Garnet 3.0 Pipeline Shift (8x8 Mesh, Transpose)"),
    ]:
        ax = axes[0, col]
        for idx, (rlat, sch) in enumerate([(1, "XY"), (2, "XY"), (3, "XY"), (1, "Random")]):
            pts = sorted([
                (tf(r["rate"]), tf(r["avg_plat"]))
                for r in mesh if r["traffic"] == tr and r["scheme"] == sch
                and int(r["router_lat"]) == rlat and tf(r["avg_plat"]) is not None and tf(r["avg_plat"]) < 300
            ])
            if pts:
                xs, ys = zip(*pts)
                ax.plot(xs, ys, marker=MARKERS[idx], color=COLORS[idx], label=f"{sch} (rlat={rlat})")
        ax.set_title(title)
        ax.set_xlabel("Injection Rate (pkts/cycle/node)")
        ax.set_ylabel("Avg Packet Latency (cycles)")
        ax.grid(True, linestyle="--", alpha=0.35)
        ax.legend()

    # 3b. 4x(4x4) Chiplet Interposer on Native Garnet 3.0 (rlat=1, Steered Bubble Fig.7 exact)
    ax = axes[1, 0]
    for idx, s in enumerate(["MTR", "DeFT", "RC", "DFBM"]):
        pts = sorted([
            (tf(r["rate"]), tf(r["avg_plat"]))
            for r in chip if r["exp"] == "chiplet_rlat1" and r["traffic"] == "uniform_random"
            and r["scheme"] == s and tf(r["avg_plat"]) is not None and tf(r["avg_plat"]) < 400
        ])
        if pts:
            xs, ys = zip(*pts)
            ax.plot(xs, ys, marker=MARKERS[idx], color=COLORS[idx], label=s)
    ax.set_title("Garnet 3.0 4x(4x4) Interposer (rlat=1, Uniform, 2VC)")
    ax.set_xlabel("Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("Avg Packet Latency (cycles)")
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend()

    # 3c. Garnet 3.0 Link-Latency Scaling (1, 6, 12 cyc — cross-checking IPDR Fig. 16)
    ax = axes[1, 1]
    llats = [1, 6, 12]
    for idx, s in enumerate(["MTR", "DeFT", "RC", "DFBM"]):
        ys = []
        for ll in llats:
            m = [r for r in chip if r["exp"] == f"chiplet_llat{ll}" and r["scheme"] == s and abs((tf(r["rate"]) or 0) - 0.05) < 1e-4]
            ys.append(tf(m[0]["avg_plat"]) if m and tf(m[0]["avg_plat"]) is not None else np.nan)
        ax.plot(llats, ys, marker=MARKERS[idx], color=COLORS[idx], label=s)
    ax.set_title("Garnet 3.0 Link-Latency Scaling (Bit-Rev, rate=0.05)")
    ax.set_xlabel("Link Latency (cycles)")
    ax.set_ylabel("Avg Packet Latency (cycles)")
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend()

    fig.suptitle("Native gem5 Garnet 3.0 Cross-Simulator Verification (1-Cycle vs Multi-Cycle Pipeline)", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(RES / "garnet3_cross_verify.png")
    fig.savefig(RES / "garnet3_cross_verify.svg")
    plt.close(fig)


if __name__ == "__main__":
    plot_booksim_precision_and_parsec()
    plot_dsent_calibration()
    plot_garnet_cross_verify()
    print("Generated all calibration & cross-verification figures in", RES)
