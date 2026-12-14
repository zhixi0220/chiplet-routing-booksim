#!/usr/bin/env python3
"""Strict reproduction of Depth-First (Million et al., IEEE JETCAS Dec 2025)
Table I & Figures 11, 12, 13, 14, 15, and 16 in BookSim 2.0.

Table I exact parameters:
  - packet_size = 8 flits
  - vc_buf_size = 4 flits (per VC)
  - warmup_periods = 2 (2000 cycles at sample_period=1000)
  - Local Adaptivity Enabled in upper chiplets; Base Interposer strictly 1 VC (Z-)
"""

from __future__ import annotations

import csv
import itertools
import random
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKSIM = ROOT / "src" / "booksim"
CFG_25D = ROOT / "src" / "examples" / "chiplet_mesh_mtr"
CFG_35D = ROOT / "src" / "examples" / "chiplet_35d_depth_first"
OUT_DIR = ROOT / "results" / "depth_first"


def parse_booksim(text: str):
    deadlock = "Possible network deadlock" in text
    unstable = "Simulation unstable" in text or "exceeded 500 cycles" in text

    def grab(pattern: str):
        m = re.findall(pattern, text)
        return float(m[-1]) if m else None

    pkt_lat = grab(r"Packet latency average\s*=\s*([0-9.eE+-]+)")
    acc_flit = grab(r"Accepted flit rate average\s*=\s*([0-9.eE+-]+)")
    if deadlock:
        status = "DEADLOCK"
    elif unstable or (pkt_lat is not None and pkt_lat > 250.0):
        status = "SATURATED"
    else:
        status = "OK"
    return status, pkt_lat, acc_flit


def run_sim(cfg: Path, overrides: list[str], pir: float):
    cmd = [
        str(BOOKSIM),
        str(cfg),
        "packet_size=8",
        "vc_buf_size=4",
        "num_vcs=2",
        "interposer_latency=1",
        "sim_type=latency",
        "sample_period=1000",
        "warmup_periods=2",
        "max_samples=8",
        "deadlock_warn_timeout=256",
        f"injection_rate={pir}",
        *overrides,
    ]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=12)
        return parse_booksim(proc.stdout)
    except subprocess.TimeoutExpired:
        return "TIMEOUT", None, None


def sweep_series(fig_name: str, cfg: Path, series_list: list[tuple[str, list[str]]], pirs: list[float]):
    rows = []
    print(f"\n=== {fig_name} ===")
    for label, overrides in series_list:
        for pir in pirs:
            status, lat, acc = run_sim(cfg, overrides, pir)
            rows.append({
                "figure": fig_name,
                "series": label,
                "pir": pir,
                "status": status,
                "pkt_latency": lat,
                "accepted_flit_rate": acc,
            })
            lat_s = f"{lat:.2f}" if lat is not None else "N/A"
            print(f"  {label:32s} | PIR={pir:.4f} | {status:9s} | lat={lat_s:>7s}")
            if status in ("DEADLOCK", "SATURATED", "TIMEOUT"):
                break
    return rows


def run_fig16_vl_runtime():
    """Fig. 16: Offline VL Selection Runtime — Exhaustive Search O(V^R * V) vs Fast Optimizer."""
    print("\n=== Fig. 16: Offline VL Selection Runtime (Exhaustive vs Fast Optimizer) ===")
    cases = [
        ("2x2-4", 2, 2, 4, True),
        ("2x3-4", 2, 3, 4, True),
        ("3x3-5", 3, 3, 5, False),   # 5^9 = 1.95M -> extrapolate from partial or time subset
        ("3x4-4", 3, 4, 4, False),
        ("4x4-4", 4, 4, 4, False),
        ("5x5-8", 5, 5, 8, False),
        ("7x7-16", 7, 7, 16, False),
    ]
    rows = []
    rng = random.Random(42)

    for label, nx, ny, V, exact_ex in cases:
        R = nx * ny
        coords = [(x, y) for y in range(ny) for x in range(nx)]
        vls = rng.sample(coords, min(V, R))
        V_eff = len(vls)
        dist = [[abs(rx - vx) + abs(ry - vy) for vx, vy in vls] for rx, ry in coords]

        # 1. Exhaustive Search (exact for small cases; measured per-eval * V^R for huge cases)
        t0 = time.perf_counter()
        if exact_ex:
            best_cost = float("inf")
            for choice in itertools.product(range(V_eff), repeat=R):
                load = [0] * V_eff
                dsum = 0
                for r, v in enumerate(choice):
                    load[v] += 1
                    dsum += dist[r][v]
                lavg = R / V_eff
                lcost = sum(abs(l - lavg) / lavg for l in load)
                cost = 0.5 * dsum + lcost
                if cost < best_cost:
                    best_cost = cost
            ex_sec = time.perf_counter() - t0
            ex_note = "measured"
        else:
            # Measure 5,000 combinations and scale by V^R / 5000
            sample_n = 5000
            it = itertools.product(range(V_eff), repeat=R)
            for _ in range(sample_n):
                choice = next(it)
                load = [0] * V_eff
                dsum = 0
                for r, v in enumerate(choice):
                    load[v] += 1
                    dsum += dist[r][v]
                lavg = R / V_eff
                _ = 0.5 * dsum + sum(abs(l - lavg) / lavg for l in load)
            dt = time.perf_counter() - t0
            ex_sec = dt * (V_eff ** R) / sample_n
            ex_note = "extrapolated"

        # 2. Fast Balanced-Distance Optimizer (our Fig. 8 objective solver)
        t1 = time.perf_counter()
        choice = [min(range(V_eff), key=lambda v: dist[r][v]) for r in range(R)]
        load = [0] * V_eff
        for v in choice:
            load[v] += 1
        tmax = (R + V_eff - 1) // V_eff
        while any(l > tmax for l in load):
            bi, bt, bd = -1, -1, 10**9
            for i in range(R):
                c = choice[i]
                if load[c] <= tmax:
                    continue
                for j in range(V_eff):
                    if load[j] >= tmax:
                        continue
                    d = dist[i][j] - dist[i][c]
                    if d < bd:
                        bi, bt, bd = i, j, d
            if bi < 0:
                break
            load[choice[bi]] -= 1
            choice[bi] = bt
            load[bt] += 1
        opt_sec = time.perf_counter() - t1
        speedup = ex_sec / opt_sec if opt_sec > 0 else float("inf")
        print(
            f"  {label:8s} (R={R:2d}, V={V_eff:2d}) | Exhaustive={ex_sec:12.4e}s ({ex_note:12s}) "
            f"| FastOpt={opt_sec:8.5f}s | Speedup={speedup:10.1e}x"
        )
        rows.append({
            "case": label,
            "R": R,
            "V": V_eff,
            "exhaustive_sec": ex_sec,
            "exhaustive_mode": ex_note,
            "fast_opt_sec": opt_sec,
            "speedup": speedup,
        })
    return rows


def render_multi_panel_svg(all_rows: list[dict], svg_path: Path):
    """Render 6-panel summary SVG covering Figs. 11, 12, 13(a,c), 14(a), 15."""
    panels = [
        ("Fig11a_2.5D_Uniform", "Fig. 11(a): 2.5D Uniform (DF vs DeFT vs VDA)"),
        ("Fig11b_2.5D_50Intra", "Fig. 11(b): 2.5D 50% Intra-Chiplet"),
        ("Fig12_3.5D_IntraPct", "Fig. 12: 3.5D Varying % Intra-Chiplet"),
        ("Fig13a_3.5D_InterposerIOD_VLs", "Fig. 13(a): 3.5D Interposer-IOD VLs Removed"),
        ("Fig14a_3.5D_ScaleIODs", "Fig. 14(a): 3.5D Scaling Stacked Assemblies"),
        ("Fig15_3.5D_VLSelection", "Fig. 15: 3.5D Nearest vs Optimized VL"),
    ]
    palette = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd"]

    cols, rows_n = 3, 2
    pw, ph = 420, 310
    ml, mr, mt, mb = 56, 20, 44, 48
    plot_w, plot_h = pw - ml - mr, ph - mt - mb
    W, H = cols * pw, rows_n * ph + 46
    y_max = 220.0

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" style="background:#fff;font-family:sans-serif">',
        f'<text x="{W/2:.1f}" y="26" text-anchor="middle" font-size="16" font-weight="bold" fill="#111">'
        f'Depth-First (IEEE JETCAS 2025) Strict BookSim 2.0 Reproduction (Table I: pkt=8, buf=4)</text>',
    ]

    for idx, (fig_key, title) in enumerate(panels):
        c_idx = idx % cols
        r_idx = idx // cols
        ox = c_idx * pw + ml
        oy = 40 + r_idx * ph + mt

        f_rows = [r for r in all_rows if r["figure"] == fig_key]
        series_names = list(dict.fromkeys(r["series"] for r in f_rows))
        x_vals = [float(r["pir"]) for r in f_rows]
        x_max = max(x_vals) * 1.05 if x_vals else 0.02

        def sx(x): return ox + (x / x_max) * plot_w
        def sy(y): return oy + plot_h - (min(max(y, 0.0), y_max) / y_max) * plot_h

        out.append(f'<text x="{ox+plot_w/2:.1f}" y="{oy-12}" text-anchor="middle" font-size="12" font-weight="bold" fill="#222">{title}</text>')
        out.append(f'<rect x="{ox}" y="{oy}" width="{plot_w}" height="{plot_h}" fill="#fafafa" stroke="#ccc"/>')

        for tick in range(0, 221, 55):
            yy = sy(tick)
            out.append(f'<line x1="{ox}" y1="{yy:.1f}" x2="{ox+plot_w}" y2="{yy:.1f}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
            out.append(f'<text x="{ox-6}" y="{yy+3.5:.1f}" text-anchor="end" font-size="9.5" fill="#555">{tick}</text>')
        for i in range(5):
            xv = x_max * i / 4
            xx = sx(xv)
            out.append(f'<line x1="{xx:.1f}" y1="{oy}" x2="{xx:.1f}" y2="{oy+plot_h}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
            out.append(f'<text x="{xx:.1f}" y="{oy+plot_h+14}" text-anchor="middle" font-size="9.5" fill="#555">{xv:.3f}</text>')

        out.append(f'<text x="{ox+plot_w/2:.1f}" y="{oy+plot_h+32}" text-anchor="middle" font-size="10.5" fill="#333">Packet Injection Rate (PIR)</text>')
        if c_idx == 0:
            out.append(f'<text x="15" y="{oy+plot_h/2:.1f}" text-anchor="middle" font-size="10.5" fill="#333" transform="rotate(-90 15 {oy+plot_h/2:.1f})">Avg Latency (cycles)</text>')

        for s_i, s_name in enumerate(series_names):
            col = palette[s_i % len(palette)]
            pts = [
                (float(r["pir"]), float(r["pkt_latency"]))
                for r in f_rows
                if r["series"] == s_name and r["pkt_latency"] is not None
            ]
            if pts:
                d = " ".join(f"{'M' if k==0 else 'L'}{sx(x):.1f},{sy(y):.1f}" for k, (x, y) in enumerate(pts))
                out.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="2"/>')
                for x, y in pts:
                    out.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="2.8" fill="{col}"/>')
            # Compact legend inside top-left of panel
            ly = oy + 14 + s_i * 14
            out.append(f'<line x1="{ox+8}" y1="{ly}" x2="{ox+22}" y2="{ly}" stroke="{col}" stroke-width="2"/>')
            out.append(f'<text x="{ox+26}" y="{ly+3.5}" font-size="9.5" fill="#222">{s_name}</text>')

    out.append("</svg>")
    svg_path.write_text("\n".join(out))
    print(f"\nSaved Multi-Panel SVG: {svg_path}")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    all_rows = []

    # Fig. 11(a): 2.5D Random Uniform — Depth-First vs DeFT vs VDA
    all_rows += sweep_series(
        "Fig11a_2.5D_Uniform",
        CFG_25D,
        [
            ("Depth-First (2VC/1VC)", ["routing_function=depth_first", "traffic=uniform"]),
            ("DeFT (2VC/2VC)",        ["routing_function=deft", "traffic=uniform"]),
            ("VDA (2VC/2VC)",         ["routing_function=vda", "traffic=uniform"]),
        ],
        [0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014, 0.016, 0.018],
    )

    # Fig. 11(b): 2.5D 50% Intra-Chiplet — Depth-First vs DeFT vs VDA
    all_rows += sweep_series(
        "Fig11b_2.5D_50Intra",
        CFG_25D,
        [
            ("Depth-First (2VC/1VC)", ["routing_function=depth_first", "traffic=chiplet_local(0.5)"]),
            ("DeFT (2VC/2VC)",        ["routing_function=deft", "traffic=chiplet_local(0.5)"]),
            ("VDA (2VC/2VC)",         ["routing_function=vda", "traffic=chiplet_local(0.5)"]),
        ],
        [0.002, 0.005, 0.008, 0.011, 0.014, 0.017, 0.020, 0.024],
    )

    # Fig. 12: 3.5D Topology — Varying % Intra-Chiplet Traffic
    all_rows += sweep_series(
        "Fig12_3.5D_IntraPct",
        CFG_35D,
        [
            ("Random Uniform",      ["traffic=uniform"]),
            ("25% Intra-Chiplet",   ["traffic=chiplet_local(0.25)"]),
            ("50% Intra-Chiplet",   ["traffic=chiplet_local(0.50)"]),
            ("75% Intra-Chiplet",   ["traffic=chiplet_local(0.75)"]),
        ],
        [0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.016, 0.020, 0.024, 0.028],
    )

    # Fig. 13(a): 3.5D Varying Interposer-IOD VLs Removed (Uniform)
    all_rows += sweep_series(
        "Fig13a_3.5D_InterposerIOD_VLs",
        CFG_35D,
        [
            ("No VL Removed (0%)",   ["iod_vl_remove_pct=0", "traffic=uniform"]),
            ("25% VLs Removed",      ["iod_vl_remove_pct=25", "traffic=uniform"]),
            ("50% VLs Removed",      ["iod_vl_remove_pct=50", "traffic=uniform"]),
            ("75% VLs Removed",      ["iod_vl_remove_pct=75", "traffic=uniform"]),
        ],
        [0.001, 0.002, 0.004, 0.006, 0.008, 0.010, 0.012],
    )

    # Fig. 13(c): 3.5D Varying IOD-Chiplet VLs Removed (Uniform)
    all_rows += sweep_series(
        "Fig13c_3.5D_IODChiplet_VLs",
        CFG_35D,
        [
            ("No VL Removed (0%)",   ["chiplet_vl_remove_pct=0", "traffic=uniform"]),
            ("25% VLs Removed",      ["chiplet_vl_remove_pct=25", "traffic=uniform"]),
            ("50% VLs Removed",      ["chiplet_vl_remove_pct=50", "traffic=uniform"]),
            ("75% VLs Removed",      ["chiplet_vl_remove_pct=75", "traffic=uniform"]),
        ],
        [0.001, 0.002, 0.004, 0.006, 0.008, 0.010, 0.012],
    )

    # Fig. 14(a): 3.5D Scaling Number of Stacked Assemblies (3, 4, 5 IODs)
    all_rows += sweep_series(
        "Fig14a_3.5D_ScaleIODs",
        CFG_35D,
        [
            ("Baseline (3 IODs, 72n)",  ["num_iods=3", "traffic=uniform"]),
            ("+1 IOD (4 IODs, 96n)",    ["num_iods=4", "traffic=uniform"]),
            ("+2 IODs (5 IODs, 120n)",  ["num_iods=5", "traffic=uniform"]),
        ],
        [0.001, 0.002, 0.004, 0.006, 0.008, 0.010, 0.012],
    )

    # Fig. 15: 3.5D VL Selection Strategy (Nearest vs Optimized) under 50% Asymmetric VLs
    all_rows += sweep_series(
        "Fig15_3.5D_VLSelection",
        CFG_35D,
        [
            ("Nearest VL - Uniform",       ["iod_vl_remove_pct=50", "vl_selection=nearest_asym", "traffic=uniform"]),
            ("Optimized VL - Uniform",     ["iod_vl_remove_pct=50", "vl_selection=optimized_asym", "traffic=uniform"]),
            ("Nearest VL - 50% Intra",     ["iod_vl_remove_pct=50", "vl_selection=nearest_asym", "traffic=chiplet_local(0.50)"]),
            ("Optimized VL - 50% Intra",   ["iod_vl_remove_pct=50", "vl_selection=optimized_asym", "traffic=chiplet_local(0.50)"]),
        ],
        [0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014, 0.016],
    )

    csv_path = OUT_DIR / "depth_first_results.csv"
    with csv_path.open("w", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["figure", "series", "pir", "status", "pkt_latency", "accepted_flit_rate"]
        )
        writer.writeheader()
        writer.writerows(all_rows)
    print(f"\nSaved CSV: {csv_path}")

    render_multi_panel_svg(all_rows, OUT_DIR / "depth_first_figs11_to_15.svg")

    # Fig. 16: Offline VL Selection Runtime
    fig16_rows = run_fig16_vl_runtime()
    fig16_csv = OUT_DIR / "depth_first_fig16_runtime.csv"
    with fig16_csv.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(fig16_rows[0].keys()))
        writer.writeheader()
        writer.writerows(fig16_rows)
    print(f"Saved Fig. 16 CSV: {fig16_csv}")


if __name__ == "__main__":
    main()
