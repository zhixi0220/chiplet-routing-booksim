#!/usr/bin/env python3
"""Supplementary Microarchitecture Ablation for Depth-First Fig. 11(a):
Tests a 2x2 factorial design in BookSim 2.0 to isolate WHY Depth-First vs DeFT/VDA
saturation gap is wider in default BookSim than in Noxim-3.5D:
  Factor A (Pipeline Depth / Credit RTT):
    - Default 4-stage (routing_delay=1, speculative=0)
    - Shallow 2-stage (routing_delay=0, speculative=1, Noxim-like)
  Factor B (VC Buffer Depth vs packet_size=8):
    - vc_buf_size = 4 (half-packet, wormhole tail blocking)
    - vc_buf_size = 8 (full-packet, eliminates single-VC credit bubble)
"""

from __future__ import annotations

import csv
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKSIM = ROOT / "src" / "booksim"
CFG_25D = ROOT / "src" / "examples" / "chiplet_mesh_mtr"
OUT_DIR = ROOT / "results" / "depth_first"

CONFIGS = [
    ("4-Stage, buf=4 (BookSim Default)", ["routing_delay=1", "speculative=0", "vc_buf_size=4"]),
    ("2-Stage, buf=4 (Noxim-like Pipe)", ["routing_delay=0", "speculative=1", "vc_buf_size=4"]),
    ("4-Stage, buf=8 (Full-Pkt Buf)",    ["routing_delay=1", "speculative=0", "vc_buf_size=8"]),
    ("2-Stage, buf=8 (Shallow+FullBuf)", ["routing_delay=0", "speculative=1", "vc_buf_size=8"]),
]

ALGOS = [
    ("Depth-First (2VC/1VC)", "depth_first"),
    ("DeFT (2VC/2VC)",        "deft"),
    ("VDA (2VC/2VC)",         "vda"),
]

PIRS = [0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014, 0.016, 0.018, 0.020, 0.022, 0.024]


def run_sim(extra_args: list[str], routing: str, pir: float):
    cmd = [
        str(BOOKSIM),
        str(CFG_25D),
        f"routing_function={routing}",
        "boundary_placement=corners",
        "num_vcs=2",
        "packet_size=8",
        "traffic=uniform",
        "interposer_latency=1",
        "sim_type=latency",
        "sample_period=1000",
        "warmup_periods=2",
        "max_samples=8",
        "deadlock_warn_timeout=256",
        f"injection_rate={pir}",
        *extra_args,
    ]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=15)
    out = proc.stdout
    deadlock = "Possible network deadlock" in out
    unstable = "Simulation unstable" in out or "exceeded 500 cycles" in out
    m_lat = re.findall(r"Packet latency average\s*=\s*([0-9.eE+-]+)", out)
    m_acc = re.findall(r"Accepted flit rate average\s*=\s*([0-9.eE+-]+)", out)
    lat = float(m_lat[-1]) if m_lat else None
    acc = float(m_acc[-1]) if m_acc else None
    if deadlock:
        status = "DEADLOCK"
    elif unstable or (lat is not None and lat > 250.0):
        status = "SATURATED"
    else:
        status = "OK"
    return status, lat, acc


def render_svg(rows: list[dict], svg_path: Path):
    palette = {
        "Depth-First (2VC/1VC)": "#1f77b4",
        "DeFT (2VC/2VC)": "#ff7f0e",
        "VDA (2VC/2VC)": "#2ca02c",
    }
    cols, rows_n = 2, 2
    pw, ph = 460, 310
    ml, mr, mt, mb = 58, 20, 44, 48
    plot_w, plot_h = pw - ml - mr, ph - mt - mb
    W, H = cols * pw, rows_n * ph + 46
    y_max = 220.0

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" style="background:#fff;font-family:sans-serif">',
        f'<text x="{W/2:.1f}" y="26" text-anchor="middle" font-size="15.5" font-weight="bold" fill="#111">'
        f'Fig. 11(a) Microarchitecture Ablation: Pipeline Depth x VC Buffer Depth (pkt=8, Uniform)</text>',
    ]

    for idx, (cfg_name, _) in enumerate(CONFIGS):
        c_idx = idx % cols
        r_idx = idx // cols
        ox = c_idx * pw + ml
        oy = 40 + r_idx * ph + mt

        c_rows = [r for r in rows if r["config"] == cfg_name]
        x_max = 0.025

        def sx(x): return ox + (x / x_max) * plot_w
        def sy(y): return oy + plot_h - (min(max(y, 0.0), y_max) / y_max) * plot_h

        out.append(f'<text x="{ox+plot_w/2:.1f}" y="{oy-12}" text-anchor="middle" font-size="12.5" font-weight="bold" fill="#222">{cfg_name}</text>')
        out.append(f'<rect x="{ox}" y="{oy}" width="{plot_w}" height="{plot_h}" fill="#fafafa" stroke="#ccc"/>')

        for tick in range(0, 221, 55):
            yy = sy(tick)
            out.append(f'<line x1="{ox}" y1="{yy:.1f}" x2="{ox+plot_w}" y2="{yy:.1f}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
            out.append(f'<text x="{ox-6}" y="{yy+3.5:.1f}" text-anchor="end" font-size="9.5" fill="#555">{tick}</text>')
        for i in range(6):
            xv = x_max * i / 5
            xx = sx(xv)
            out.append(f'<line x1="{xx:.1f}" y1="{oy}" x2="{xx:.1f}" y2="{oy+plot_h}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
            out.append(f'<text x="{xx:.1f}" y="{oy+plot_h+14}" text-anchor="middle" font-size="9.5" fill="#555">{xv:.3f}</text>')

        out.append(f'<text x="{ox+plot_w/2:.1f}" y="{oy+plot_h+32}" text-anchor="middle" font-size="10.5" fill="#333">Packet Injection Rate (PIR)</text>')
        if c_idx == 0:
            out.append(f'<text x="15" y="{oy+plot_h/2:.1f}" text-anchor="middle" font-size="10.5" fill="#333" transform="rotate(-90 15 {oy+plot_h/2:.1f})">Avg Latency (cycles)</text>')

        for a_i, (a_name, _) in enumerate(ALGOS):
            col = palette[a_name]
            pts = [
                (float(r["pir"]), float(r["pkt_latency"]))
                for r in c_rows
                if r["algo"] == a_name and r["pkt_latency"] is not None
            ]
            if pts:
                d = " ".join(f"{'M' if k==0 else 'L'}{sx(x):.1f},{sy(y):.1f}" for k, (x, y) in enumerate(pts))
                out.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="2.2"/>')
                for x, y in pts:
                    out.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="3.0" fill="{col}"/>')
            ly = oy + 14 + a_i * 15
            out.append(f'<line x1="{ox+8}" y1="{ly}" x2="{ox+24}" y2="{ly}" stroke="{col}" stroke-width="2.2"/>')
            out.append(f'<text x="{ox+28}" y="{ly+3.5}" font-size="10" fill="#222">{a_name}</text>')

    out.append("</svg>")
    svg_path.write_text("\n".join(out))
    print(f"Saved SVG: {svg_path}")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    for cfg_name, extra_args in CONFIGS:
        print(f"\n=== {cfg_name} ===")
        for a_name, routing in ALGOS:
            for pir in PIRS:
                status, lat, acc = run_sim(extra_args, routing, pir)
                rows.append({
                    "config": cfg_name,
                    "algo": a_name,
                    "pir": pir,
                    "status": status,
                    "pkt_latency": lat,
                    "accepted_flit_rate": acc,
                })
                lat_s = f"{lat:.2f}" if lat is not None else "N/A"
                acc_s = f"{acc:.4f}" if acc is not None else "N/A"
                print(f"  {a_name:22s} | PIR={pir:.3f} | {status:9s} | lat={lat_s:>7s} | acc_flit={acc_s}")
                if status in ("DEADLOCK", "SATURATED"):
                    break

    csv_path = OUT_DIR / "fig11_microarch_ablation.csv"
    with csv_path.open("w", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["config", "algo", "pir", "status", "pkt_latency", "accepted_flit_rate"]
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nSaved CSV: {csv_path}")
    render_svg(rows, OUT_DIR / "fig11_microarch_ablation.svg")


if __name__ == "__main__":
    main()
