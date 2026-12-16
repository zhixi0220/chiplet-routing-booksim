#!/usr/bin/env python3
"""
Generate Priority 1 cross-simulator & real-trace validation SVGs:
  1. results/noxim_validation/noxim_vs_booksim_deft_red.svg
  2. results/orion3/orion3_area_power_validation.svg
  3. results/netrace_parsec/netrace_parsec_validation.svg
"""

import os
import csv
from collections import defaultdict
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
plt.rcParams.update({
    "font.family": "DejaVu Sans",
    "font.size": 9,
    "axes.titlesize": 10.5,
    "axes.titleweight": "bold",
    "axes.labelsize": 9.5,
    "legend.fontsize": 7.8,
    "axes.grid": True,
    "grid.alpha": 0.28,
    "grid.linestyle": "--",
    "savefig.bbox": "tight",
})

PALETTE = {
    "red": "#d62728",
    "blue": "#1f77b4",
    "green": "#2ca02c",
    "orange": "#ff7f0e",
    "purple": "#9467bd",
    "teal": "#17becf",
    "brown": "#8c564b",
    "gray": "#555555",
}


def read_csv(rel_path):
    with open(os.path.join(REPO_ROOT, rel_path)) as f:
        return list(csv.DictReader(f))


def plot_noxim_vs_booksim():
    nox = read_csv("results/noxim_validation/noxim_deft_red_results.csv")
    bs_syn = read_csv("results/red/synthetic_sweeps.csv")
    nox_p = read_csv("results/netrace_parsec/noxim_parsec_table.csv")

    fig, axes = plt.subplots(2, 2, figsize=(12.2, 8.6))
    fig.suptitle(
        "Priority 1 Validation: Native Noxim-3.5D vs. BookSim 2.0 (DeFT DATE'22 & ReD TCAD'24)",
        fontsize=12.5, fontweight="bold", y=0.99,
    )

    # (a) Native Noxim vs BookSim 4-Chiplet Uniform
    ax = axes[0, 0]
    for sch, lbl, col, mk in [
        ("DEFT_4DRAM", "Noxim-3.5D DEFT/ReD (2VC)", PALETTE["red"], "o"),
        ("DepthFirst", "Noxim-3.5D DepthFirst (2VC)", PALETTE["orange"], "s"),
        ("DF_Adapt",   "Noxim-3.5D DF-Adaptive (2VC)", PALETTE["brown"], "^"),
    ]:
        pts = [(float(r["pir"]), float(r["delay_cyc"])) for r in nox
               if r["suite"] == "4chip" and r["traffic"] == "uniform" and r["scheme"] == sch and r["ok"] == "1"]
        pts.sort()
        if pts:
            ax.plot([p[0] for p in pts], [min(p[1], 320) for p in pts],
                    marker=mk, lw=2.0, ms=5, color=col, label=lbl)

    # BookSim 2.0 DeFT/ReD & MTR on Uniform
    for sch, lbl, col, ls in [
        ("ReD_Adapt", "BookSim 2.0 ReD (2VC)", PALETTE["blue"], "--"),
        ("DeFT",      "BookSim 2.0 DeFT (2VC)", PALETTE["teal"], "-."),
        ("MTR_1VC",   "BookSim 2.0 MTR (1VC)", PALETTE["purple"], ":"),
    ]:
        pts = [(float(r["pir"]), float(r["lat"])) for r in bs_syn
               if r["traffic"] == "uniform" and r["scheme"] == sch and r["ok"] == "1" and r["lat"]]
        pts.sort()
        if pts:
            ax.plot([p[0] for p in pts], [min(p[1], 320) for p in pts],
                    lw=1.9, ls=ls, color=col, label=lbl)

    ax.axvline(0.008, color=PALETTE["red"], ls=":", lw=1.2, alpha=0.7)
    ax.annotate("Paper/Noxim Knee\n~0.0080 (exact match!)", xy=(0.008, 90), xytext=(0.0098, 170),
                fontsize=7.8, color=PALETTE["red"],
                arrowprops=dict(arrowstyle="->", color=PALETTE["red"], lw=1.0))
    ax.set_title("(a) 4-Chiplet Uniform: Native Noxim vs. BookSim 2.0")
    ax.set_xlabel("Packet Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("Average Latency (cycles, capped 320)")
    ax.set_xlim(0.0, 0.022)
    ax.set_ylim(0, 330)
    ax.legend(loc="upper right")

    # (b) Native Noxim Traffic Patterns & Scalability (4/6/8/12 Chiplets)
    ax = axes[0, 1]
    curves_b = [
        (("4chip", "localized", "DEFT_4DRAM", "4"), "4-Chiplet Localized (40%)", PALETTE["green"], "o", "-"),
        (("4chip", "uniform",   "DEFT_4DRAM", "4"), "4-Chiplet Uniform (64c)",   PALETTE["red"],   "o", "-"),
        (("4chip", "hotspot",   "DEFT_4DRAM", "4"), "4-Chiplet Hotspot (3x10%)", PALETTE["orange"],"s", "-"),
        (("scale", "uniform",   "DEFT_ReD",   "6"), "6-Chiplet Uniform (96c)",   PALETTE["blue"],  "^", "--"),
        (("scale", "uniform",   "DEFT_ReD",   "8"), "8-Chiplet Uniform (128c)",  PALETTE["purple"],"D", "--"),
        (("scale", "uniform",   "DEFT_ReD",  "12"), "12-Chiplet Uniform (192c)", PALETTE["brown"], "v", "--"),
    ]
    for (su, tr, sc, ch), lbl, col, mk, ls in curves_b:
        pts = [(float(r["pir"]), float(r["delay_cyc"])) for r in nox
               if r["suite"] == su and r["traffic"] == tr and r["scheme"] == sc and r["chiplets"] == ch and r["ok"] == "1"]
        pts.sort()
        if pts:
            ax.plot([p[0] for p in pts], [min(p[1], 250) for p in pts],
                    marker=mk, lw=1.8, ms=4.5, ls=ls, color=col, label=lbl)
    ax.set_title("(b) Native Noxim-3.5D: Traffic & Scalability (DeFT Fig.4 / ReD Figs.9-10)")
    ax.set_xlabel("Packet Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("Global Average Delay (cycles, capped 250)")
    ax.set_ylim(0, 260)
    ax.legend(loc="upper left", ncol=1)

    # (c) Native Noxim VL Faults (4F & 8F): ReD_Opt vs ReD_Dis vs DeFT_Ran
    ax = axes[1, 0]
    fault_curves = [
        ("ReD_Opt_4f",  "4 VL Faults (12.5%): ReD Opt (Alg.2)", PALETTE["blue"],   "o", "--"),
        ("ReD_Dis_4f",  "4 VL Faults (12.5%): ReD Dis",         PALETTE["teal"],   "s", "--"),
        ("DeFT_Ran_4f", "4 VL Faults (12.5%): DeFT Ran",        PALETTE["gray"],   "^", "--"),
        ("ReD_Opt_8f",  "8 VL Faults (25.0%): ReD Opt (Alg.2)", PALETTE["green"],  "o", "-"),
        ("ReD_Dis_8f",  "8 VL Faults (25.0%): ReD Dis",         PALETTE["red"],    "s", "-"),
        ("DeFT_Ran_8f", "8 VL Faults (25.0%): DeFT Ran",        PALETTE["orange"], "^", "-"),
    ]
    for sch, lbl, col, mk, ls in fault_curves:
        pts = [(float(r["pir"]), float(r["delay_cyc"])) for r in nox
               if r["suite"] == "vl_faults" and r["scheme"] == sch and r["ok"] == "1"]
        pts.sort()
        if pts:
            ax.plot([p[0] for p in pts], [min(p[1], 500) for p in pts],
                    marker=mk, lw=2.0, ms=5, ls=ls, color=col, label=lbl)
    ax.annotate("At PIR=0.006 (8F):\nReD_Opt=35.3 cyc vs\nReD_Dis=424.2 cyc (-91.7%!)",
                xy=(0.006, 35.3), xytext=(0.0022, 260), fontsize=7.8, color=PALETTE["green"],
                bbox=dict(boxstyle="round,pad=0.3", fc="#eef9ee", ec=PALETTE["green"], lw=0.8),
                arrowprops=dict(arrowstyle="->", color=PALETTE["green"], lw=1.0))
    ax.set_title("(c) Native Noxim-3.5D VL Faults: Alg. 2 Balanced vs. Dis/Ran (ReD Fig.15a)")
    ax.set_xlabel("Packet Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("Global Average Delay (cycles, capped 500)")
    ax.set_ylim(0, 520)
    ax.legend(loc="upper left", fontsize=7.4)

    # (d) Native Noxim Hardware Dynamic Energy (uJ) at PIR=0.006 (Uniform 8F + PARSEC 8F)
    ax = axes[1, 1]
    workloads = ["Uniform\n(8 VL Faults)", "PARSEC\nFluidanimate ROI\n(8 VL Faults)", "PARSEC\nDual BS+FA\n(8 VL Faults)"]
    schemes = ["ReD_Opt_8f", "ReD_Dis_8f", "DeFT_Ran_8f"]
    labels = ["ReD Opt (Alg. 2)", "ReD Dis (Nearest)", "DeFT Ran (Random)"]
    colors = [PALETTE["green"], PALETTE["blue"], PALETTE["orange"]]

    def get_edyn(src_rows, suite, key_field, key_val, sch, pir=0.006):
        for r in src_rows:
            if r["suite"] == suite and r[key_field] == key_val and r["scheme"] == sch and abs(float(r["pir"]) - pir) < 1e-6 and r["ok"] == "1":
                # Energy per received packet (nJ/pkt) = e_dyn_uj * 1000 / rx_pkts!
                return float(r["e_dyn_uj"]) * 1000.0 / max(1, int(r["rx_pkts"]))
        return 0.0

    x = np.arange(len(workloads))
    w = 0.25
    for idx, (sch, lbl, col) in enumerate(zip(schemes, labels, colors)):
        vals = [
            get_edyn(nox, "vl_faults", "traffic", "uniform", sch, 0.006),
            get_edyn(nox_p, "noxim_parsec_8f", "benchmark", "fluidanimate_roi", sch, 0.006),
            get_edyn(nox_p, "noxim_parsec_8f", "benchmark", "dual_bs_fa", sch, 0.006),
        ]
        bars = ax.bar(x + (idx - 1) * w, vals, w, color=col, edgecolor="black", lw=0.6, label=lbl)
        for b, v in zip(bars, vals):
            if v > 0:
                ax.text(b.get_x() + b.get_width() / 2, v + 0.006, f"{v:.3f}", ha="center", va="bottom", fontsize=7.3)
    ax.set_xticks(x)
    ax.set_xticklabels(workloads)
    ax.set_ylabel("Dynamic Energy per Received Packet (nJ/pkt)")
    ax.set_title("(d) Native Noxim power.yaml Dynamic Energy/Pkt at PIR=0.006 (ReD Fig.17)")
    ax.set_ylim(0, 0.31)
    ax.legend(loc="upper right")

    plt.tight_layout(rect=[0, 0, 1, 0.96])
    out = os.path.join(REPO_ROOT, "results", "noxim_validation", "noxim_vs_booksim_deft_red.svg")
    plt.savefig(out)
    plt.close(fig)
    print(f"Saved {out}")


def plot_orion3():
    rows = read_csv("results/orion3/orion3_router_area_power.csv")
    selected = [
        ("Chiplet_5p_2VC_2GHz_32b",   "Chiplet 5p\n2VC (32b)"),
        ("DeFT_6p_2VC_1GHz_32b",      "DeFT 6p\n2VC (1GHz)"),
        ("ReD_6p_2VC_2GHz_32b",       "ReD 6p\n2VC (2GHz)"),
        ("ScaDA_5p_2VC_2.5GHz_136b",  "ScaDA 5p\n(Intra-die)"),
        ("ScaDA_7p_2VC_2.5GHz_136b",  "ScaDA 7p\n(TSV Hub)"),
        ("Pitstop_Base_6VN_12VC_128b","Pitstop Base\nEscape 12VC"),
        ("Pitstop_0VN_5VC_128b",      "Pitstop\n0VN 5VC"),
        ("Pitstop_0VN_3VC_128b",      "Pitstop\n0VN 3VC"),
        ("Pitstop_0VN_2VC_128b",      "Pitstop\n0VN 2VC"),
    ]
    rmap = {r["config"]: r for r in rows}
    data = [(lbl, rmap[k]) for k, lbl in selected if k in rmap]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(12.6, 4.8))
    fig.suptitle(
        "ORION 3.0 (45nm) Hardware Router Area & Power Verification Across All 4 Day-2 Papers",
        fontsize=12, fontweight="bold", y=1.00,
    )

    x = np.arange(len(data))
    areas = [float(r["area_um2"]) / 1000.0 for _, r in data]  # x1000 um2
    p_tot = [float(r["power_mw"]) for _, r in data]
    cols = [PALETTE["gray"], PALETTE["blue"], PALETTE["teal"], PALETTE["orange"], PALETTE["brown"],
            PALETTE["red"], PALETTE["purple"], "#6b8e23", PALETTE["green"]]

    bars = ax1.bar(x, areas, color=cols, edgecolor="black", lw=0.6)
    for b, v in zip(bars, areas):
        ax1.text(b.get_x() + b.get_width() / 2, v + 5, f"{v:.1f}k", ha="center", va="bottom", fontsize=7.5)
    ax1.annotate("-82.3% Router Area\n(347.9k → 61.4k μm²)",
                 xy=(8, areas[8]), xytext=(4.8, 285), fontsize=8.2, fontweight="bold", color=PALETTE["green"],
                 bbox=dict(boxstyle="round,pad=0.3", fc="#eef9ee", ec=PALETTE["green"], lw=0.9),
                 arrowprops=dict(arrowstyle="->", color=PALETTE["green"], lw=1.2))
    ax1.set_xticks(x)
    ax1.set_xticklabels([l for l, _ in data], fontsize=7.6)
    ax1.set_ylabel("Total Router Area (×1000 μm², 45nm)")
    ax1.set_title("(a) ORION 3.0 Router Silicon Area (45nm)")
    ax1.set_ylim(0, 395)

    bars2 = ax2.bar(x, p_tot, color=cols, edgecolor="black", lw=0.6)
    for b, v in zip(bars2, p_tot):
        ax2.text(b.get_x() + b.get_width() / 2, v + 1.8, f"{v:.1f}", ha="center", va="bottom", fontsize=7.5)
    ax2.annotate("-87.2% Router Power\n(103.3 → 13.2 mW)",
                 xy=(8, p_tot[8]), xytext=(4.8, 82), fontsize=8.2, fontweight="bold", color=PALETTE["green"],
                 bbox=dict(boxstyle="round,pad=0.3", fc="#eef9ee", ec=PALETTE["green"], lw=0.9),
                 arrowprops=dict(arrowstyle="->", color=PALETTE["green"], lw=1.2))
    ax2.set_xticks(x)
    ax2.set_xticklabels([l for l, _ in data], fontsize=7.6)
    ax2.set_ylabel("Total Router Power (mW, 45nm)")
    ax2.set_title("(b) ORION 3.0 Total Router Power (45nm)")
    ax2.set_ylim(0, 118)

    plt.tight_layout()
    out = os.path.join(REPO_ROOT, "results", "orion3", "orion3_area_power_validation.svg")
    plt.savefig(out)
    plt.close(fig)
    print(f"Saved {out}")


def plot_netrace_parsec():
    bs_deft = read_csv("results/netrace_parsec/booksim_deft_red_parsec.csv")
    bs_pit = read_csv("results/netrace_parsec/booksim_pitstop_parsec.csv")
    nox_p = read_csv("results/netrace_parsec/noxim_parsec_table.csv")

    fig, axes = plt.subplots(2, 2, figsize=(12.4, 8.8))
    fig.suptitle(
        "Real 64-Core PARSEC 2.1 Netrace Validation (BookSim 2.0 Trace-Replay & Native Noxim-3.5D)",
        fontsize=12.5, fontweight="bold", y=0.99,
    )

    # (a) BookSim DeFT/ReD Real PARSEC Trace Replay (scale=10x, 0 faults)
    ax = axes[0, 0]
    bms = ["blackscholes_roi", "fluidanimate_init", "dual_bs_fa"]
    bm_lbls = ["Blackscholes\nROI (10×)", "Fluidanimate\nInit (10×)", "Dual-App\nBS+FA (10×)"]
    schs = ["DeFT_2VC", "ReD_Adaptive_2VC", "MTR_2VC", "RC_2VC", "MTR_1VC"]
    sch_lbls = ["DeFT (2VC)", "ReD-Adapt (2VC)", "MTR (2VC)", "RC (2VC)", "MTR (1VC)"]
    cols = [PALETTE["green"], PALETTE["teal"], PALETTE["blue"], PALETTE["orange"], PALETTE["red"]]

    x = np.arange(len(bms))
    w = 0.16
    for i, (sc, sl, col) in enumerate(zip(schs, sch_lbls, cols)):
        vals = []
        for bm in bms:
            m = [float(r["plat_cyc"]) for r in bs_deft
                 if r["suite"] == "deft_red_parsec" and r["benchmark"] == bm and float(r["scale"]) == 10.0 and r["scheme"] == sc and r["ok"] == "1"]
            vals.append(m[0] if m else 0.0)
        bars = ax.bar(x + (i - 2) * w, vals, w, color=col, edgecolor="black", lw=0.5, label=sl)
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 1.5, f"{v:.0f}", ha="center", va="bottom", fontsize=6.8)
    ax.set_xticks(x)
    ax.set_xticklabels(bm_lbls)
    ax.set_ylabel("Average Packet Latency (cycles)")
    ax.set_title("(a) BookSim Real PARSEC Replay: DeFT/ReD vs. MTR/RC (DeFT Fig.6 / ReD Fig.12)")
    ax.set_ylim(0, 155)
    ax.legend(loc="upper left", ncol=2, fontsize=7.4)

    # (b) Real PARSEC 8-VL-Faults (25%): BookSim Trace Replay (20x) + Native Noxim (PIR=0.006)
    ax = axes[0, 1]
    groups = ["BookSim 20×\nDual BS+FA (8F)", "BookSim 20×\nFluidanimate (8F)", "Noxim PIR=0.006\nFluidanimate (8F)", "Noxim PIR=0.006\nDual BS+FA (8F)"]
    x = np.arange(len(groups))
    w = 0.25
    opt_vals, dis_vals, ran_vals = [], [], []
    # BookSim values
    for bm in ["dual_bs_fa", "fluidanimate_roi"]:
        for arr, sc in [(opt_vals, "ReD_Opt"), (dis_vals, "ReD_Dis"), (ran_vals, "DeFT_Ran")]:
            m = [float(r["plat_cyc"]) for r in bs_deft
                 if r["suite"] == "deft_red_vlfault_parsec" and r["benchmark"] == bm and int(r["faults"]) == 8 and r["scheme"] == sc]
            arr.append(m[0] if m else 0.0)
    # Native Noxim values
    for bm in ["fluidanimate_roi", "dual_bs_fa"]:
        for arr, sc in [(opt_vals, "ReD_Opt_8f"), (dis_vals, "ReD_Dis_8f"), (ran_vals, "DeFT_Ran_8f")]:
            m = [float(r["delay_cyc"]) for r in nox_p
                 if r["suite"] == "noxim_parsec_8f" and r["benchmark"] == bm and abs(float(r["pir"]) - 0.006) < 1e-6 and r["scheme"] == sc]
            arr.append(m[0] if m else 0.0)

    for idx, (vals, lbl, col) in enumerate([
        (opt_vals, "ReD Opt (Alg. 2)", PALETTE["green"]),
        (dis_vals, "ReD Dis (Nearest)", PALETTE["red"]),
        (ran_vals, "DeFT Ran (Random)", PALETTE["orange"]),
    ]):
        bars = ax.bar(x + (idx - 1) * w, vals, w, color=col, edgecolor="black", lw=0.6, label=lbl)
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 35, f"{v:.0f}", ha="center", va="bottom", fontsize=7.0)
    ax.set_xticks(x)
    ax.set_xticklabels(groups, fontsize=8.0)
    ax.set_ylabel("Average Packet Latency (cycles)")
    ax.set_title("(b) Real PARSEC 8-VL-Faults (25%): BookSim & Native Noxim (ReD Fig.16)")
    ax.set_ylim(0, 2900)
    ax.legend(loc="upper right")

    # (c) Pitstop 6-Class Coherence PARSEC Replay (0F & 12F, scale=14x)
    ax = axes[1, 0]
    p_groups = [
        ("blackscholes_roi", 0,  "Blackscholes\n0 Faults"),
        ("blackscholes_roi", 12, "Blackscholes\n12 Faults"),
        ("fluidanimate_init", 0, "Fluid. Init\n0 Faults"),
        ("fluidanimate_init", 12,"Fluid. Init\n12 Faults"),
    ]
    p_schs = ["Escape_6VN_2VC", "SWAP_6VN_2VC", "SPIN_6VN_2VC", "DRAIN_6VN_2VC", "Pitstop_0VN_2VC"]
    p_lbls = ["Escape (6VN,12VC)", "SWAP (6VN,18VC)", "SPIN (6VN,18VC)", "DRAIN (6VN,18VC)", "Pitstop (0VN,2VC!)"]
    p_cols = [PALETTE["red"], PALETTE["orange"], PALETTE["blue"], PALETTE["purple"], PALETTE["green"]]
    x = np.arange(len(p_groups))
    w = 0.16
    for i, (sc, sl, col) in enumerate(zip(p_schs, p_lbls, p_cols)):
        vals = []
        for bm, flt, _ in p_groups:
            m = [float(r["plat_cyc"]) for r in bs_pit
                 if r["benchmark"] == bm and int(r["faults"]) == flt and float(r["scale"]) == 14.0 and r["scheme"] == sc and r["ok"] == "1"]
            vals.append(m[0] if m else 0.0)
        bars = ax.bar(x + (i - 2) * w, vals, w, color=col, edgecolor="black", lw=0.5, label=sl)
        for b, v in zip(bars, vals):
            ax.text(b.get_x() + b.get_width() / 2, v + 0.35, f"{v:.1f}", ha="center", va="bottom", fontsize=6.5, rotation=90)
    ax.set_xticks(x)
    ax.set_xticklabels([g[2] for g in p_groups], fontsize=8.3)
    ax.set_ylabel("Weighted 6-Class Latency (cycles)")
    ax.set_title("(c) BookSim 6-Class Netrace Coherence: Pitstop 2VC vs. 12-18VC Baselines (14×)")
    ax.set_ylim(24, 38)
    ax.legend(loc="upper left", ncol=2, fontsize=7.2)

    # (d) Native Noxim-3.5D Real PARSEC Empirical Traffic Matrix Sweep (0 faults)
    ax = axes[1, 1]
    for bm, lbl, col, mk in [
        ("fluidanimate_roi",  "Fluidanimate ROI (76% inter-chip, 4032 pairs)", PALETTE["green"], "o"),
        ("dual_bs_fa",        "Dual-App BS+FA (72% inter-chip, 4030 pairs)",   PALETTE["blue"],  "s"),
        ("blackscholes_roi",  "Blackscholes ROI (56% inter-chip, L2 hotspot)", PALETTE["orange"],"^"),
        ("fluidanimate_init", "Fluidanimate Init (84% inter-chip, master HS)", PALETTE["red"],   "D"),
    ]:
        pts = [(float(r["pir"]), float(r["delay_cyc"])) for r in nox_p
               if r["suite"] == "noxim_parsec_0f" and r["benchmark"] == bm and r["ok"] == "1"]
        pts.sort()
        if pts:
            ax.plot([p[0] for p in pts], [min(p[1], 1200) for p in pts],
                    marker=mk, lw=2.0, ms=5.5, color=col, label=lbl)
    ax.set_title("(d) Native Noxim-3.5D PARSEC Empirical 64×64 Traffic Matrix (DEFT 0F)")
    ax.set_xlabel("Scaled Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("Global Average Delay (cycles, capped 1200)")
    ax.set_ylim(0, 1260)
    ax.legend(loc="upper right", fontsize=7.4)

    plt.tight_layout(rect=[0, 0, 1, 0.96])
    out = os.path.join(REPO_ROOT, "results", "netrace_parsec", "netrace_parsec_validation.svg")
    plt.savefig(out)
    plt.close(fig)
    print(f"Saved {out}")


def main():
    plot_noxim_vs_booksim()
    plot_orion3()
    plot_netrace_parsec()


if __name__ == "__main__":
    main()
