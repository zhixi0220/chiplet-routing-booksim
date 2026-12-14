#!/usr/bin/env python3
"""Zero-dependency SVG plotter for BookSim sweep CSV files."""

from __future__ import annotations

import csv
import sys
from collections import defaultdict
from pathlib import Path

COLORS = {
    "naive_xy": "#d62728",
    "updown": "#8c564b",
    "mtr": "#ff7f0e",
    "presort_mtr": "#2ca02c",
    "depth_first": "#1f77b4",
    "global_2vc": "#9467bd",
}


def render_svg(csv_path: Path, svg_path: Path, title: str):
    rows = list(csv.DictReader(csv_path.open()))
    traffics = list(dict.fromkeys(r["traffic"] for r in rows))
    algos = list(dict.fromkeys((r["algo_key"], r["algo_name"]) for r in rows))

    panel_w, panel_h = 420, 320
    margin_l, margin_r, margin_t, margin_b = 58, 20, 48, 52
    plot_w = panel_w - margin_l - margin_r
    plot_h = panel_h - margin_t - margin_b
    total_w = panel_w * len(traffics)
    total_h = panel_h + 70

    y_max = 300.0
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="{total_h}" '
        f'viewBox="0 0 {total_w} {total_h}" style="background:#ffffff;font-family:sans-serif">',
        f'<text x="{total_w/2:.1f}" y="26" text-anchor="middle" font-size="16" font-weight="bold" fill="#222">{title}</text>',
    ]

    # Legend (2 rows if > 4 items)
    lx_start = 50
    ly_base = 44
    for idx_a, (key, name) in enumerate(algos):
        c = COLORS.get(key, "#555")
        row = idx_a // 3
        col = idx_a % 3
        lx = lx_start + col * 265
        ly = ly_base + row * 18
        dash = ' stroke-dasharray="5,3"' if key == "naive_xy" else ""
        out.append(f'<line x1="{lx}" y1="{ly}" x2="{lx+24}" y2="{ly}" stroke="{c}" stroke-width="2.5"{dash}/>')
        out.append(f'<circle cx="{lx+12}" cy="{ly}" r="3.2" fill="{c}"/>')
        out.append(f'<text x="{lx+30}" y="{ly+4}" font-size="11.5" fill="#222">{name}</text>')

    for idx, traffic in enumerate(traffics):
        ox = idx * panel_w + margin_l
        oy = 62 + margin_t

        t_rows = [r for r in rows if r["traffic"] == traffic]
        x_vals = [float(r["flit_injection_rate"]) for r in t_rows]
        x_max = max(x_vals) * 1.05 if x_vals else 0.15

        def sx(x):
            return ox + (x / x_max) * plot_w

        def sy(y):
            y_clamped = min(max(y, 0.0), y_max)
            return oy + plot_h - (y_clamped / y_max) * plot_h

        # Panel title & border
        out.append(f'<text x="{ox + plot_w/2:.1f}" y="{oy - 14}" text-anchor="middle" font-size="13" font-weight="bold" fill="#333">Traffic: {traffic.capitalize()}</text>')
        out.append(f'<rect x="{ox}" y="{oy}" width="{plot_w}" height="{plot_h}" fill="#fafafa" stroke="#ccc"/>')

        # Grid lines
        for tick in range(0, 301, 60):
            yy = sy(tick)
            out.append(f'<line x1="{ox}" y1="{yy:.1f}" x2="{ox+plot_w}" y2="{yy:.1f}" stroke="#e5e5e5" stroke-dasharray="3,3"/>')
            out.append(f'<text x="{ox-8}" y="{yy+4:.1f}" text-anchor="end" font-size="10" fill="#555">{tick}</text>')
        for i in range(5):
            xv = x_max * i / 4
            xx = sx(xv)
            out.append(f'<line x1="{xx:.1f}" y1="{oy}" x2="{xx:.1f}" y2="{oy+plot_h}" stroke="#e5e5e5" stroke-dasharray="3,3"/>')
            out.append(f'<text x="{xx:.1f}" y="{oy+plot_h+16}" text-anchor="middle" font-size="10" fill="#555">{xv:.3f}</text>')

        out.append(f'<text x="{ox + plot_w/2:.1f}" y="{oy+plot_h+36}" text-anchor="middle" font-size="11" fill="#333">Offered Load (flits/node/cycle)</text>')
        if idx == 0:
            out.append(f'<text x="16" y="{oy+plot_h/2:.1f}" text-anchor="middle" font-size="11" fill="#333" transform="rotate(-90 16 {oy+plot_h/2:.1f})">Avg Packet Latency (cycles)</text>')

        # Curves
        for key, _ in algos:
            c = COLORS.get(key, "#555")
            pts = [
                (float(r["flit_injection_rate"]), float(r["pkt_latency"]))
                for r in t_rows
                if r["algo_key"] == key and r["status"] == "OK" and r["pkt_latency"]
            ]
            if pts:
                d = " ".join(f"{'M' if i == 0 else 'L'}{sx(x):.1f},{sy(y):.1f}" for i, (x, y) in enumerate(pts))
                dash = ' stroke-dasharray="5,3"' if key == "naive_xy" else ""
                out.append(f'<path d="{d}" fill="none" stroke="{c}" stroke-width="2.2"{dash}/>')
                for x, y in pts:
                    out.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="3.2" fill="{c}"/>')

            # Deadlock marker
            dl = [r for r in t_rows if r["algo_key"] == key and r["status"] == "DEADLOCK"]
            if dl:
                dx = sx(float(dl[0]["flit_injection_rate"]))
                out.append(f'<line x1="{dx:.1f}" y1="{oy}" x2="{dx:.1f}" y2="{oy+plot_h}" stroke="{c}" stroke-width="1.5" stroke-dasharray="2,2"/>')
                out.append(f'<text x="{dx+4:.1f}" y="{oy+18}" font-size="10" font-weight="bold" fill="{c}">DEADLOCK</text>')

    out.append("</svg>")
    svg_path.write_text("\n".join(out))
    print(f"Saved SVG: {svg_path}")


if __name__ == "__main__":
    csv_in = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("results/turn_restriction_pkt4/turn_restriction_pkt4_results.csv")
    svg_out = Path(sys.argv[2]) if len(sys.argv) > 2 else csv_in.with_suffix(".svg")
    render_svg(csv_in, svg_out, "Turn Restriction: ChipletMesh (64-node, pkt=4, Iso-Buffer=8, Interposer Latency=2)")
