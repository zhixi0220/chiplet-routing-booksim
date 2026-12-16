#!/usr/bin/env python3
"""
Plot Deadlock Recovery & Resolution Reproduction Figures (SVG + PNG)
from results/deadlock_recovery/*.csv.
"""

import csv
from collections import defaultdict
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parent.parent
RES_DIR = ROOT / "results" / "deadlock_recovery"

plt.rcParams.update({
    "font.size": 9,
    "axes.titlesize": 10,
    "axes.labelsize": 9,
    "legend.fontsize": 7.5,
    "lines.linewidth": 1.6,
    "lines.markersize": 4.5,
    "figure.dpi": 150,
})

MARKERS = ["o", "s", "^", "D", "v", "P", "X", "*"]
COLORS = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf"]


def load_csv(name):
    p = RES_DIR / name
    if not p.exists():
        return []
    with open(p, "r") as f:
        return list(csv.DictReader(f))


def parse_rec(rec_str):
    d = {}
    if not rec_str:
        return d
    for item in rec_str.split(";"):
        if "=" in item:
            k, v = item.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def to_float(v):
    if v is None or v == "" or v == "None":
        return None
    try:
        return float(v)
    except Exception:
        return None


def plot_curves(ax, rows, title, xlabel="Injection Rate (pkts/cycle/node)", ylabel="Avg Packet Latency (cycles)",
                y_key="avg_plat", y_cap=400.0, scheme_order=None):
    by_scheme = defaultdict(list)
    for r in rows:
        y = to_float(r.get(y_key))
        x = to_float(r.get("rate"))
        if x is not None and y is not None and y <= y_cap:
            by_scheme[r["scheme"]].append((x, y))
    schemes = scheme_order if scheme_order else sorted(by_scheme.keys())
    for idx, s in enumerate(schemes):
        pts = sorted(by_scheme.get(s, []))
        if not pts:
            continue
        xs, ys = zip(*pts)
        ax.plot(xs, ys, marker=MARKERS[idx % len(MARKERS)], color=COLORS[idx % len(COLORS)], label=s)
    ax.set_title(title)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.grid(True, linestyle="--", alpha=0.35)
    if by_scheme:
        ax.legend(loc="best", frameon=True, framealpha=0.85)


# =============================================================================
# 1. DISHA (ISCA 1995)
# =============================================================================
def plot_disha():
    rows = load_csv("disha_results.csv")
    if not rows:
        return
    fig, axes = plt.subplots(2, 3, figsize=(14, 8))
    # Fig 3b: Timeout latency
    fig3 = [r for r in rows if r["exp"] == "fig3"]
    plot_curves(axes[0, 0], fig3, "DISHA Fig.3b: Timeout Sweep (M=3, Uniform)",
                y_cap=1200.0, scheme_order=["DISHA_M3_T4", "DISHA_M3_T8", "DISHA_M3_T64"])
    # Fig 3a: Token seizures vs injection rate
    ax = axes[0, 1]
    by_s = defaultdict(list)
    for r in fig3:
        rec = parse_rec(r["rec_stats"])
        seiz = to_float(rec.get("DISHA_TOKEN_SEIZURES"))
        x = to_float(r["rate"])
        if seiz is not None and x is not None:
            by_s[r["scheme"]].append((x, seiz))
    for idx, s in enumerate(["DISHA_M3_T4", "DISHA_M3_T8", "DISHA_M3_T64"]):
        pts = sorted(by_s.get(s, []))
        if pts:
            xs, ys = zip(*pts)
            ax.plot(xs, ys, marker=MARKERS[idx], color=COLORS[idx], label=s)
    ax.set_title("DISHA Fig.3a: Token Seizures vs Load")
    ax.set_xlabel("Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("Token Seizures (count)")
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend()

    order = ["DOR", "Turn", "Duato", "DISHA_M0", "DISHA_M3"]
    plot_curves(axes[0, 2], [r for r in rows if r["exp"] == "fig4_7_uniform"],
                "DISHA Fig.4: 16x16 Torus Uniform", y_cap=1200.0, scheme_order=order)
    plot_curves(axes[1, 0], [r for r in rows if r["exp"] == "fig4_7_bitrev"],
                "DISHA Fig.5: 16x16 Torus Bit-Reversal", y_cap=1200.0, scheme_order=order)
    plot_curves(axes[1, 1], [r for r in rows if r["exp"] == "fig4_7_transpose"],
                "DISHA Fig.6: 16x16 Torus Transpose", y_cap=1200.0, scheme_order=order)
    plot_curves(axes[1, 2], [r for r in rows if r["exp"] == "fig4_7_hotspot"],
                "DISHA Fig.7: 16x16 Torus Hot Spot (5%)", y_cap=1200.0, scheme_order=order)

    fig.suptitle("DISHA (ISCA 1995) BookSim 2.0 Reproduction — 16x16 2D Torus, 32-flit Wormhole, 4 Edge VCs + 1 DB VC", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(RES_DIR / "disha_reproduction.png")
    fig.savefig(RES_DIR / "disha_reproduction.svg")
    plt.close(fig)


# =============================================================================
# 2. SPIN (ISCA 2018)
# =============================================================================
def plot_spin():
    rows = load_csv("spin_results.csv")
    if not rows:
        return
    fig, axes = plt.subplots(2, 3, figsize=(14, 8))
    mesh_order = ["WF_1VC", "WF_3VC", "EscapeVC_2VC", "EscapeVC_3VC", "FAvORS_1VC_SPIN", "FAvORS_3VC_SPIN"]
    for ax, tr, title in [
        (axes[0, 0], "transpose", "SPIN Fig.7a: 8x8 Mesh Transpose"),
        (axes[0, 1], "tornado", "SPIN Fig.7b: 8x8 Mesh Tornado"),
        (axes[0, 2], "bitrot", "SPIN Fig.7c: 8x8 Mesh Bit-Rotation"),
        (axes[1, 0], "uniform", "SPIN Fig.7d: 8x8 Mesh Uniform"),
    ]:
        sub = [r for r in rows if r["exp"] == "fig7_mesh" and r["traffic"] == tr]
        plot_curves(ax, sub, title, y_cap=400.0, scheme_order=mesh_order)

    df_order = ["UGAL_3VC_Dally", "UGAL_3VC_SPIN", "Minimal_1VC_SPIN", "FAvORS_NMin_1VC_SPIN"]
    plot_curves(axes[1, 1], [r for r in rows if r["exp"] == "fig6_dragonfly" and r["traffic"] == "bitcomp"],
                "SPIN Fig.6: Dragonfly (k=4) Bit-Complement", y_cap=400.0, scheme_order=df_order)

    # Fig 9: Spins & False Positives vs Injection Rate
    ax = axes[1, 2]
    st_rows = [r for r in rows if r["exp"] == "fig8b_9_spin_stats"]
    for idx, s in enumerate(["SPIN_1VC", "SPIN_3VC"]):
        pts_sp, pts_fp = [], []
        for r in st_rows:
            if r["scheme"] != s:
                continue
            rec = parse_rec(r["rec_stats"])
            x = to_float(r["rate"])
            sp = to_float(rec.get("SPIN_COUNT")) or 0.0
            fp = to_float(rec.get("SPIN_FALSE_POSITIVES")) or 0.0
            if x is not None:
                pts_sp.append((x, sp))
                pts_fp.append((x, fp))
        pts_sp.sort(); pts_fp.sort()
        if pts_sp:
            xs, ys = zip(*pts_sp)
            ax.plot(xs, ys, marker=MARKERS[idx], color=COLORS[idx], label=f"{s} Spins")
            xs2, ys2 = zip(*pts_fp)
            ax.plot(xs2, ys2, marker=MARKERS[idx], linestyle="--", color=COLORS[idx], label=f"{s} FalsePos")
    ax.set_title("SPIN Fig.9: Spins & False Positives (8x8 Mesh)")
    ax.set_xlabel("Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("Count")
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend()

    fig.suptitle("SPIN (ISCA 2018) BookSim 2.0 Reproduction — 8x8 Mesh & Dragonfly (1+5 Flit VCT, t_DD=128)", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(RES_DIR / "spin_reproduction.png")
    fig.savefig(RES_DIR / "spin_reproduction.svg")
    plt.close(fig)


# =============================================================================
# 3. SWAP (MICRO 2019)
# =============================================================================
def plot_swap():
    rows = load_csv("swap_results.csv")
    if not rows:
        return
    fig, axes = plt.subplots(2, 3, figsize=(14, 8))
    f8_order = ["XY", "WestFirst", "EscapeVC", "SPIN", "SWAP_1", "SWAP_16K"]
    for ax, tr, title in [
        (axes[0, 0], "transpose", "SWAP Fig.8a: 8x8 Mesh Transpose (4VC)"),
        (axes[0, 1], "shuffle", "SWAP Fig.8b: 8x8 Mesh Shuffle (4VC)"),
        (axes[0, 2], "bitrot", "SWAP Fig.8c: 8x8 Mesh Bit-Rotation (4VC)"),
        (axes[1, 0], "uniform", "SWAP Fig.8d: 8x8 Mesh Uniform (4VC)"),
    ]:
        plot_curves(ax, [r for r in rows if r["exp"] == "fig8_mesh" and r["traffic"] == tr],
                    title, y_cap=400.0, scheme_order=f8_order)

    plot_curves(axes[1, 1], [r for r in rows if r["exp"] == "fig9_fault4"],
                "SWAP Fig.9b: 8x8 Mesh + 4 Link Faults (Uniform)",
                y_cap=400.0, scheme_order=["UpDown", "EscapeVC", "SPIN", "SWAP_1"])

    # Fig 13: SwapDutyCycle K sensitivity
    ax = axes[1, 2]
    f13 = [r for r in rows if r["exp"] == "fig13_duty_cycle"]
    ks = [1, 4, 16, 64, 256, 1024]
    for idx, rate_val in enumerate([0.02, 0.10, 0.18]):
        ys = []
        for k in ks:
            match = [r for r in f13 if r["scheme"] == f"K_{k}" and abs((to_float(r["rate"]) or 0) - rate_val) < 1e-4]
            val = 0.0
            if match:
                rec = parse_rec(match[0]["rec_stats"])
                val = to_float(rec.get("SWAP_SUCCEEDED")) or 0.0
            ys.append(val)
        ax.plot(ks, ys, marker=MARKERS[idx], color=COLORS[idx], label=f"rate={rate_val}")
    ax.set_xscale("log", base=2)
    ax.set_title("SWAP Fig.13: Successful Swaps vs Duty Cycle K")
    ax.set_xlabel("SwapDutyCycle K (log2)")
    ax.set_ylabel("Successful Swaps (count)")
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend()

    fig.suptitle("SWAP (MICRO 2019) BookSim 2.0 Reproduction — 8x8 Mesh, Faulty Mesh & Duty-Cycle Sweep", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(RES_DIR / "swap_reproduction.png")
    fig.savefig(RES_DIR / "swap_reproduction.svg")
    plt.close(fig)


# =============================================================================
# 4. DRAIN (HPCA 2020)
# =============================================================================
def plot_drain():
    rows = load_csv("drain_results.csv")
    if not rows:
        return
    fig, axes = plt.subplots(2, 2, figsize=(12, 8))
    faults = [0, 1, 4, 8, 12]
    schemes = ["EscapeVC", "SPIN", "DRAIN"]

    # Fig 10 & Fig 11: Saturation Throughput & Low-Load Latency vs Fault Count (Uniform & Transpose)
    for col, tr in enumerate(["uniform", "transpose"]):
        ax_lat = axes[0, col]
        ax_tp = axes[1, col]
        for idx, s in enumerate(schemes):
            low_lats, sat_tps = [], []
            for nf in faults:
                sub = [r for r in rows if r["exp"] == f"fig10_11_f{nf}" and r["traffic"] == tr and r["scheme"] == s]
                # Low-load latency at rate = 0.01
                ll = [to_float(r["avg_plat"]) for r in sub if abs((to_float(r["rate"]) or 0) - 0.01) < 1e-4]
                low_lats.append(ll[0] if ll and ll[0] is not None else np.nan)
                # Saturation throughput: max accepted flit rate among non-saturated points
                tps = [to_float(r["acc_rate_actual"]) for r in sub if to_float(r["acc_rate_actual"]) is not None and (to_float(r["avg_plat"]) or 999) < 350.0]
                sat_tps.append(max(tps) if tps else 0.0)
            ax_lat.plot(faults, low_lats, marker=MARKERS[idx], color=COLORS[idx], label=s)
            ax_tp.plot(faults, sat_tps, marker=MARKERS[idx], color=COLORS[idx], label=s)
        ax_lat.set_title(f"DRAIN Fig.11: Low-Load Latency vs Faults ({tr})")
        ax_lat.set_xlabel("# Random Link Faults")
        ax_lat.set_ylabel("Avg Packet Latency (cycles)")
        ax_lat.grid(True, linestyle="--", alpha=0.35)
        ax_lat.legend()

        ax_tp.set_title(f"DRAIN Fig.10: Saturation Throughput vs Faults ({tr})")
        ax_tp.set_xlabel("# Random Link Faults")
        ax_tp.set_ylabel("Max Accepted Flit Rate")
        ax_tp.grid(True, linestyle="--", alpha=0.35)
        ax_tp.legend()

    fig.suptitle("DRAIN (HPCA 2020) BookSim 2.0 Reproduction — 8x8 Faulty Mesh (0–12 Link Faults, Epoch=64K)", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(RES_DIR / "drain_reproduction.png")
    fig.savefig(RES_DIR / "drain_reproduction.svg")
    plt.close(fig)

    # Separate Fig 14 Epoch Sensitivity Plot
    fig2, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.2))
    epochs = [16, 64, 128, 1024, 4096, 16384, 64000]
    for idx, nf in enumerate([0, 4, 8]):
        ll_list, tp_list = [], []
        for ep in epochs:
            sub = [r for r in rows if r["exp"] == f"fig14_epoch_f{nf}" and r["scheme"] == f"ep_{ep}"]
            ll = [to_float(r["avg_plat"]) for r in sub if abs((to_float(r["rate"]) or 0) - 0.01) < 1e-4]
            ll_list.append(ll[0] if ll and ll[0] is not None else np.nan)
            tps = [to_float(r["acc_rate_actual"]) for r in sub if to_float(r["acc_rate_actual"]) is not None and (to_float(r["avg_plat"]) or 999) < 350.0]
            tp_list.append(max(tps) if tps else 0.0)
        ax1.plot(epochs, ll_list, marker=MARKERS[idx], color=COLORS[idx], label=f"{nf} faults")
        ax2.plot(epochs, tp_list, marker=MARKERS[idx], color=COLORS[idx], label=f"{nf} faults")
    ax1.set_xscale("log", base=2); ax2.set_xscale("log", base=2)
    ax1.set_title("DRAIN Fig.14a: Low-Load Latency vs Epoch")
    ax1.set_xlabel("Drain Epoch (cycles)"); ax1.set_ylabel("Avg Packet Latency (cycles)")
    ax1.grid(True, linestyle="--", alpha=0.35); ax1.legend()
    ax2.set_title("DRAIN Fig.14b: Saturation Throughput vs Epoch")
    ax2.set_xlabel("Drain Epoch (cycles)"); ax2.set_ylabel("Max Accepted Flit Rate")
    ax2.grid(True, linestyle="--", alpha=0.35); ax2.legend()
    fig2.tight_layout()
    fig2.savefig(RES_DIR / "drain_fig14_epoch.png")
    fig2.savefig(RES_DIR / "drain_fig14_epoch.svg")
    plt.close(fig2)


# =============================================================================
# 5. Steered Bubble (ACM TACO 2025)
# =============================================================================
def plot_sb():
    rows = load_csv("steered_bubble_results.csv")
    if not rows:
        return
    fig, axes = plt.subplots(2, 3, figsize=(14, 8))
    order = ["MTR", "DeFT", "RC", "UPP", "SteeredBubble"]
    plot_curves(axes[0, 0], [r for r in rows if r["exp"] == "fig7_vc2" and r["traffic"] == "bitrot"],
                "SB Fig.7a: Bit-Rotation (2 VCs, 0 Faults)", y_cap=400.0, scheme_order=order)
    plot_curves(axes[0, 1], [r for r in rows if r["exp"] == "fig7_vc2" and r["traffic"] == "uniform"],
                "SB Fig.7b: Uniform (2 VCs, 0 Faults)", y_cap=400.0, scheme_order=order)
    plot_curves(axes[0, 2], [r for r in rows if r["exp"] == "fig7_vc4" and r["traffic"] == "bitrot"],
                "SB Fig.7c: Bit-Rotation (4 VCs, 0 Faults)", y_cap=400.0, scheme_order=order)
    plot_curves(axes[1, 0], [r for r in rows if r["exp"] == "fig8_fault1" and r["traffic"] == "bitrot"],
                "SB Fig.8a: 1 Faulty Vertical Link (Bit-Rot, 2VC)", y_cap=400.0, scheme_order=order)
    plot_curves(axes[1, 1], [r for r in rows if r["exp"] == "fig8_fault4" and r["traffic"] == "uniform"],
                "SB Fig.8b: 4 Faulty Vertical Links (Uniform, 2VC)", y_cap=400.0, scheme_order=order)

    # Fig 11: Detection accuracy (Tout vs ICT vs Up-Down at Th=10)
    ax = axes[1, 2]
    det = [r for r in rows if r["exp"] == "fig11_13_detect" and r["scheme"] == "Th_10"]
    xs, y_tout, y_ict, y_ud = [], [], [], []
    for r in sorted(det, key=lambda z: to_float(z["rate"]) or 0):
        rec = parse_rec(r["rec_stats"])
        xs.append(to_float(r["rate"]))
        y_tout.append(to_float(rec.get("SB_TOUT_DETECTIONS")) or 0)
        y_ict.append(to_float(rec.get("SB_ICT_DETECTIONS")) or 0)
        y_ud.append(to_float(rec.get("SB_UPDOWN_DETECTIONS")) or 0)
    if xs:
        ax.plot(xs, y_tout, marker="o", color=COLORS[1], label="Tout")
        ax.plot(xs, y_ict, marker="s", color=COLORS[3], label="ICT")
        ax.plot(xs, y_ud, marker="^", color=COLORS[2], label="Up-Down (SB)")
        ax.set_yscale("symlog", linthresh=1)
    ax.set_title("SB Fig.11: Deadlock Detections (Th=10)")
    ax.set_xlabel("Injection Rate (pkts/cycle/node)")
    ax.set_ylabel("# Detections (symlog)")
    ax.grid(True, linestyle="--", alpha=0.35)
    ax.legend()

    fig.suptitle("Steered Bubble (ACM TACO 2025) BookSim 2.0 Reproduction — 4x(4x4) Chiplets + 4x4 Active Interposer", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(RES_DIR / "steered_bubble_reproduction.png")
    fig.savefig(RES_DIR / "steered_bubble_reproduction.svg")
    plt.close(fig)


# =============================================================================
# 6. IPDR (IEEE TVLSI 2025)
# =============================================================================
def plot_ipdr():
    rows = load_csv("ipdr_results.csv")
    if not rows:
        return
    fig, axes = plt.subplots(2, 3, figsize=(14, 8))
    order = ["RC", "Composable", "DeFT", "VDA", "SteeredBubble", "IPDR"]

    plot_curves(axes[0, 0], [r for r in rows if r["exp"] == "fig10_ipdr_2c_mesh_ring" and r["traffic"] == "bitrev"],
                "IPDR Fig.10a: 2-Chiplet Mesh+Ring (Bit-Rev, 4VC)", y_cap=400.0, scheme_order=order)
    plot_curves(axes[0, 1], [r for r in rows if r["exp"] == "fig10_ipdr_4c_mesh_mesh" and r["traffic"] == "bitrev"],
                "IPDR Fig.10b: 4-Chiplet Mesh+Mesh (Bit-Rev, 4VC)", y_cap=400.0, scheme_order=order)
    plot_curves(axes[0, 2], [r for r in rows if r["exp"] == "fig10_ipdr_4c_ring_mesh" and r["traffic"] == "bitrev"],
                "IPDR Fig.10c: 4-Chiplet Ring+Mesh (Bit-Rev, 4VC)", y_cap=400.0, scheme_order=order)

    plot_curves(axes[1, 0], [r for r in rows if r["exp"] == "fig11_2vc" and r["traffic"] == "bitrot"],
                "IPDR Fig.11: 2-Chiplet Reduced VCs (2VC, Bit-Rot)", y_cap=400.0, scheme_order=order)
    plot_curves(axes[1, 1], [r for r in rows if r["exp"] == "fig15_fault4"],
                "IPDR Fig.15: 4 NoP Link Faults (Bit-Rev)", y_cap=400.0, scheme_order=["VDA", "DeFT", "IPDR"])
    plot_curves(axes[1, 2], [r for r in rows if r["exp"] == "fig14_packing" and r["traffic"] == "bitrev"],
                "IPDR Fig.14: Packet Packing Ablation (Bit-Rev)", y_cap=400.0, scheme_order=["NoPack", "WithPack"])

    fig.suptitle("IPDR (IEEE TVLSI 2025) BookSim 2.0 Reproduction — Passive/Bridge Multi-Chiplet Topologies (NoP=6 cyc)", fontsize=12)
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(RES_DIR / "ipdr_reproduction.png")
    fig.savefig(RES_DIR / "ipdr_reproduction.svg")
    plt.close(fig)

    # Extra panel: Fig 13 (NoP BW scaling) & Fig 16 (NoP Latency scaling)
    fig2, (ax1, ax2) = plt.subplots(1, 2, figsize=(11, 4.2))
    # Summarize at rate=0.03
    for idx, s in enumerate(["VDA", "DeFT", "IPDR"]):
        bws = [1, 2, 4]
        y_bw = []
        for bw in bws:
            m = [r for r in rows if r["exp"] == f"fig13_bw{bw}" and r["scheme"] == s and abs((to_float(r["rate"]) or 0) - 0.03) < 1e-4]
            y_bw.append(to_float(m[0]["avg_plat"]) if m and to_float(m[0]["avg_plat"]) is not None else np.nan)
        ax1.plot(bws, y_bw, marker=MARKERS[idx], color=COLORS[idx], label=s)

        lats = [3, 6, 9, 12]
        y_lat = []
        for lt in lats:
            m = [r for r in rows if r["exp"] == f"fig16_lat{lt}" and r["scheme"] == s and abs((to_float(r["rate"]) or 0) - 0.03) < 1e-4]
            y_lat.append(to_float(m[0]["avg_plat"]) if m and to_float(m[0]["avg_plat"]) is not None else np.nan)
        ax2.plot(lats, y_lat, marker=MARKERS[idx], color=COLORS[idx], label=s)

    ax1.set_title("IPDR Fig.13: NoP Bandwidth Scaling (rate=0.03, Bit-Rev)")
    ax1.set_xlabel("NoP Bandwidth Scale (x1=128Gb/s, x2=256, x4=512)")
    ax1.set_ylabel("Avg Packet Latency (cycles)")
    ax1.grid(True, linestyle="--", alpha=0.35); ax1.legend()

    ax2.set_title("IPDR Fig.16: NoP Latency Scaling (rate=0.03, Bit-Rev)")
    ax2.set_xlabel("NoP Link Latency (cycles)")
    ax2.set_ylabel("Avg Packet Latency (cycles)")
    ax2.grid(True, linestyle="--", alpha=0.35); ax2.legend()

    fig2.tight_layout()
    fig2.savefig(RES_DIR / "ipdr_figs13_16_scaling.png")
    fig2.savefig(RES_DIR / "ipdr_figs13_16_scaling.svg")
    plt.close(fig2)


if __name__ == "__main__":
    plot_disha()
    plot_spin()
    plot_swap()
    plot_drain()
    plot_sb()
    plot_ipdr()
    print("Generated all deadlock recovery figures in", RES_DIR)
