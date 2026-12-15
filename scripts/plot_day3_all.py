#!/usr/bin/env python3
"""Publication-quality pure-Python SVG plotter for Day 3 (RC & DFBM reproductions).
Generates all figures for:
  - RC (Majumder et al., arXiv'19 / IEEE TC'21): Figs. 8, 9, 10, 11, 12, 13, 14, 15, 16, 17
  - DFBM (Chen et al., IEEE HPCA'26):            Figs. 3, 10, 11, 12, 13-14, 15, 16, 17
"""

import csv
import math
import os
from collections import defaultdict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RC_DIR = os.path.join(ROOT, "results", "rc")
DFBM_DIR = os.path.join(ROOT, "results", "dfbm")

COLORS_RC = {
    "MTR":    "#2563eb",
    "ITB":    "#16a34a",
    "VC-SEP": "#ea580c",
    "RC":     "#111827",
    "NaiveXY":"#dc2626",
}

COLORS_DFBM = {
    "MTR":    "#dc2626",
    "DeFT":   "#16a34a",
    "RC":     "#2563eb",
    "DFBM":   "#7c3aed",
    "CVN-DB": "#0891b2",
}

MARKERS = {
    "MTR": "circle",
    "ITB": "square",
    "VC-SEP": "triangle",
    "RC": "diamond",
    "DeFT": "square",
    "DFBM": "circle",
    "NaiveXY": "cross",
}


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


class SVG:
    def __init__(self, w, h, bg="#ffffff"):
        self.w = w
        self.h = h
        self.els = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
            '<style>text{font-family:DejaVu Sans,Arial,sans-serif;fill:#1f2937;}</style>',
            f'<rect width="{w}" height="{h}" fill="{bg}"/>',
        ]

    def add(self, s):
        self.els.append(s)

    def line(self, x1, y1, x2, y2, stroke="#374151", sw=1, dash=""):
        d = f' stroke-dasharray="{dash}"' if dash else ""
        self.add(f'<line x1="{x1:.2f}" y1="{y1:.2f}" x2="{x2:.2f}" y2="{y2:.2f}" stroke="{stroke}" stroke-width="{sw}"{d}/>')

    def rect(self, x, y, w, h, fill="none", stroke="none", sw=1, rx=0):
        r = f' rx="{rx}"' if rx else ""
        self.add(f'<rect x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{r}/>')

    def text(self, x, y, s, size=11, anchor="middle", weight="normal", fill="#1f2937", rot=0):
        tr = f' transform="rotate({rot} {x:.2f} {y:.2f})"' if rot else ""
        self.add(f'<text x="{x:.2f}" y="{y:.2f}" font-size="{size}" font-weight="{weight}" text-anchor="{anchor}" fill="{fill}"{tr}>{esc(s)}</text>')

    def polyline(self, pts, stroke="#111827", sw=2.0, dash=""):
        if len(pts) < 2:
            return
        d = f' stroke-dasharray="{dash}"' if dash else ""
        pstr = " ".join(f"{x:.2f},{y:.2f}" for x, y in pts)
        self.add(f'<polyline fill="none" stroke="{stroke}" stroke-width="{sw}" points="{pstr}"{d}/>')

    def marker(self, x, y, kind, color, r=3.2):
        if kind == "circle":
            self.add(f'<circle cx="{x:.2f}" cy="{y:.2f}" r="{r}" fill="{color}" stroke="#ffffff" stroke-width="0.6"/>')
        elif kind == "square":
            self.add(f'<rect x="{x-r:.2f}" y="{y-r:.2f}" width="{2*r:.2f}" height="{2*r:.2f}" fill="{color}" stroke="#ffffff" stroke-width="0.6"/>')
        elif kind == "triangle":
            pts = f"{x:.2f},{y-r-0.6:.2f} {x-r:.2f},{y+r:.2f} {x+r:.2f},{y+r:.2f}"
            self.add(f'<polygon points="{pts}" fill="{color}" stroke="#ffffff" stroke-width="0.6"/>')
        elif kind == "diamond":
            pts = f"{x:.2f},{y-r-0.5:.2f} {x+r+0.5:.2f},{y:.2f} {x:.2f},{y+r+0.5:.2f} {x-r-0.5:.2f},{y:.2f}"
            self.add(f'<polygon points="{pts}" fill="{color}" stroke="#ffffff" stroke-width="0.6"/>')
        else:
            self.line(x - r, y - r, x + r, y + r, color, 1.4)
            self.line(x - r, y + r, x + r, y - r, color, 1.4)

    def save(self, path):
        self.els.append("</svg>")
        with open(path, "w") as f:
            f.write("\n".join(self.els))
        print(f"  Wrote {os.path.relpath(path, ROOT)}")


def draw_axes_and_grid(svg, x0, y0, pw, ph, xmin, xmax, ymin, ymax,
                       xticks=4, yticks=4, xlabel="", ylabel="", title="", xfmt="{:.3f}", yfmt="{:.0f}"):
    svg.rect(x0, y0, pw, ph, fill="#fafafa", stroke="#9ca3af", sw=1)
    for i in range(yticks + 1):
        v = ymin + (ymax - ymin) * i / yticks
        yy = y0 + ph - ph * i / yticks
        svg.line(x0, yy, x0 + pw, yy, "#e5e7eb", 0.8)
        svg.text(x0 - 6, yy + 3.5, yfmt.format(v), size=9.5, anchor="end", fill="#4b5563")
    if xticks > 0:
        for i in range(xticks + 1):
            v = xmin + (xmax - xmin) * i / xticks
            xx = x0 + pw * i / xticks
            svg.line(xx, y0, xx, y0 + ph, "#e5e7eb", 0.8)
            svg.text(xx, y0 + ph + 14, xfmt.format(v), size=9.0, anchor="middle", fill="#4b5563")
    if title:
        svg.text(x0 + pw / 2, y0 - 8, title, size=11, weight="bold")
    if xlabel:
        svg.text(x0 + pw / 2, y0 + ph + 30, xlabel, size=10, fill="#374151")
    if ylabel:
        svg.text(x0 - 38, y0 + ph / 2, ylabel, size=10, fill="#374151", rot=-90)


def draw_legend(svg, x, y, items, colors, markers=None, cols=4, col_w=95):
    for idx, name in enumerate(items):
        cx = x + (idx % cols) * col_w
        cy = y + (idx // cols) * 18
        c = colors[name]
        svg.line(cx, cy, cx + 18, cy, c, 2.2)
        if markers and name in markers:
            svg.marker(cx + 9, cy, markers[name], c, 3.2)
        svg.text(cx + 24, cy + 3.5, name, size=10.5, anchor="start", weight="bold")


# ==============================================================================
# RC PAPER FIGURES (Figs. 8 - 17)
# ==============================================================================

def plot_rc_fig8():
    rows = read_csv(os.path.join(RC_DIR, "fig8_synthetic.csv"))
    traffics = ["asymmetric", "bad_dragon", "badperm_yarc", "bit-complement",
                "randperm", "shuffle", "tornado", "transpose", "uniform"]
    techs = ["MTR", "ITB", "VC-SEP", "RC"]
    W, H = 1040, 720
    svg = SVG(W, H)
    svg.text(W / 2, 24, "RC Fig. 8 Reproduction: Load-Latency across 9 Synthetic Traffic Patterns (apu_68, 2 VCs, 8-flit pkts, rc_buf=4)", size=13, weight="bold")
    draw_legend(svg, 310, 44, techs, COLORS_RC, MARKERS, cols=4, col_w=110)

    pw, ph = 265, 160
    gx, gy = 70, 56
    ox, oy = 68, 78
    ymin, ymax = 20.0, 160.0

    for idx, tname in enumerate(traffics):
        col, row = idx % 3, idx // 3
        x0 = ox + col * (pw + gx)
        y0 = oy + row * (ph + gy)
        sub = [r for r in rows if r["traffic"] == tname and r["technique"] in techs]
        xmax = max((float(r["rate"]) for r in sub), default=0.025)
        xmax = max(0.016, min(0.030, xmax + 0.001))
        xmin = 0.002
        draw_axes_and_grid(svg, x0, y0, pw, ph, xmin, xmax, ymin, ymax,
                           xticks=4, yticks=4,
                           xlabel="Injection Rate (pkts/node/cyc)" if row == 2 else "",
                           ylabel="Avg Latency (cyc)" if col == 0 else "",
                           title=tname, xfmt="{:.3f}")
        for tech in techs:
            pts_raw = sorted([(float(r["rate"]), float(r["plat"])) for r in sub if r["technique"] == tech])
            pts = []
            for rx, ry in pts_raw:
                ry_c = min(ymax, max(ymin, ry))
                px = x0 + (rx - xmin) / (xmax - xmin) * pw
                py = y0 + ph - (ry_c - ymin) / (ymax - ymin) * ph
                pts.append((px, py))
            svg.polyline(pts, COLORS_RC[tech], 2.0)
            for px, py in pts:
                svg.marker(px, py, MARKERS[tech], COLORS_RC[tech], 2.8)

    svg.save(os.path.join(RC_DIR, "rc_fig8_synthetic.svg"))


def heat_color(val, vmax):
    t = max(0.0, min(1.0, val / max(1e-6, vmax)))
    # White -> light blue -> steel blue -> dark navy (matching RC Fig. 9 palette)
    r = int(245 - t * 225)
    g = int(248 - t * 205)
    b = int(255 - t * 145)
    return f"rgb({r},{g},{b})"


def plot_rc_fig9():
    rows = read_csv(os.path.join(RC_DIR, "fig9_heatmap.csv"))
    techs = ["MTR", "ITB", "VC-SEP", "RC"]
    by_t = defaultdict(dict)
    rates = {}
    for r in rows:
        by_t[r["technique"]][int(r["router_id"])] = float(r["avg_residency"])
        rates[r["technique"]] = float(r["near_sat_rate"])

    W, H = 980, 320
    svg = SVG(W, H)
    svg.text(W / 2, 22, "RC Fig. 9 Reproduction: Per-Router Average Packet Residency Latency Heatmap (UR, Near Saturation)", size=13, weight="bold")

    vmax = 20.0
    cell = 18
    for idx, tech in enumerate(techs):
        ox = 35 + idx * 232
        oy = 52
        vals = by_t[tech]
        # 4 GPU chiplets (4x4 each) on top row (2x2 layout of chiplets) -> compact 2x2 grid of 4x4 + bottom CPU 2x2 & Interp 4x4
        # Layout: GPU-0 (top-left), GPU-1 (top-right), GPU-2 (mid-left), GPU-3 (mid-right), CPU (bot-left), Interposer (bot-right)
        blocks = [
            ("GPU-0", 0,  4, 4, ox,            oy),
            ("GPU-1", 16, 4, 4, ox + 4*cell+8, oy),
            ("GPU-2", 32, 4, 4, ox,            oy + 4*cell+14),
            ("GPU-3", 48, 4, 4, ox + 4*cell+8, oy + 4*cell+14),
            ("CPU",   64, 2, 2, ox + 18,       oy + 8*cell+32),
            ("Interp",68, 4, 4, ox + 4*cell+8, oy + 8*cell+28),
        ]
        for bname, base, bw, bh, bx, by in blocks:
            for y in range(bh):
                for x in range(bw):
                    rid = base + y * bw + x
                    v = vals.get(rid, 0.0)
                    svg.rect(bx + x * cell, by + y * cell, cell - 1, cell - 1,
                             fill=heat_color(v, vmax), stroke="#9ca3af", sw=0.5)
            svg.rect(bx, by, bw * cell - 1, bh * cell - 1, fill="none", stroke="#111827", sw=1.1)
            svg.text(bx + bw * cell / 2, by - 3, bname, size=8.0, fill="#4b5563")
        max_v = max(vals.values()) if vals else 0.0
        svg.text(ox + 4 * cell + 4, H - 14, f"({chr(97+idx)}) {tech} @ {rates.get(tech,0):.4f} (max={max_v:.1f}c)", size=10.5, weight="bold")

    # Colorbar on right
    cbx, cby, cbw, cbh = W - 40, 60, 14, 190
    for i in range(40):
        frac = 1.0 - i / 39.0
        svg.rect(cbx, cby + i * (cbh / 40.0), cbw, cbh / 40.0 + 0.5, fill=heat_color(frac * vmax, vmax))
    svg.rect(cbx, cby, cbw, cbh, fill="none", stroke="#374151", sw=0.8)
    for v in [0, 5, 10, 15, 20]:
        yy = cby + cbh - (v / vmax) * cbh
        svg.text(cbx + cbw + 5, yy + 3, str(v), size=9, anchor="start")
    svg.save(os.path.join(RC_DIR, "rc_fig9_heatmap.svg"))


def plot_rc_fig10():
    rows_a = read_csv(os.path.join(RC_DIR, "fig10a_zll.csv"))
    rows_b = [r for r in read_csv(os.path.join(RC_DIR, "fig10b_breakdown.csv")) if int(r["stable"]) == 1]

    W, H = 900, 340
    svg = SVG(W, H)
    svg.text(W / 2, 22, "RC Fig. 10 Reproduction: (a) UR Zero-Load Latency & (b) RC Latency Breakdown across Injection Rates", size=12.5, weight="bold")

    # Panel (a) bar chart
    x0, y0, pw, ph = 70, 56, 300, 220
    ymin, ymax = 35.0, 55.0
    draw_axes_and_grid(svg, x0, y0, pw, ph, 0, 4, ymin, ymax, xticks=0, yticks=4,
                       ylabel="Avg Packet Latency (cycles)", title="(a) Zero-Load Latency (UR)")
    bw = 44
    for i, r in enumerate(rows_a):
        tech = r["technique"]
        v = float(r["zll_plat"])
        bx = x0 + 22 + i * 70
        bh = max(2.0, (v - ymin) / (ymax - ymin) * ph)
        svg.rect(bx, y0 + ph - bh, bw, bh, fill=COLORS_RC[tech], stroke="#111827", sw=0.7)
        svg.text(bx + bw / 2, y0 + ph - bh - 5, f"{v:.1f}", size=9.5, weight="bold")
        svg.text(bx + bw / 2, y0 + ph + 16, tech, size=10, weight="bold")

    # Panel (b) 100% stacked bar chart
    x1, y1, pw1, ph1 = 460, 56, 390, 220
    draw_axes_and_grid(svg, x1, y1, pw1, ph1, 0, len(rows_b), 0, 100, xticks=0, yticks=4,
                       ylabel="Latency Breakdown (%)", title="(b) RC Latency Breakdown (UR)", yfmt="{:.0f}%")
    seg_colors = [("net_pct", "#2563eb", "Net Delay"), ("q_pct", "#ea580c", "Q Delay"), ("grant_pct", "#6b7280", "Grant (OPIC)")]
    n = max(1, len(rows_b))
    step = pw1 / n
    barw = min(40, step * 0.62)
    for i, r in enumerate(rows_b):
        bx = x1 + i * step + (step - barw) / 2
        acc = 0.0
        for key, col, _ in seg_colors:
            pct = float(r[key])
            sh = pct / 100.0 * ph1
            yy = y1 + ph1 - (acc + pct) / 100.0 * ph1
            svg.rect(bx, yy, barw, sh, fill=col, stroke="#ffffff", sw=0.5)
            acc += pct
        svg.text(bx + barw / 2, y1 + ph1 + 15, f"{float(r['rate']):.3f}", size=9.0)
    # Legend for (b)
    for i, (_, col, lab) in enumerate(seg_colors):
        lx = x1 + 35 + i * 115
        svg.rect(lx, y1 + ph1 + 32, 12, 10, fill=col)
        svg.text(lx + 16, y1 + ph1 + 41, lab, size=9.5, anchor="start")

    svg.save(os.path.join(RC_DIR, "rc_fig10_zll_and_breakdown.svg"))


def plot_rc_fig11():
    rows = read_csv(os.path.join(RC_DIR, "fig11_link_util.csv"))
    # Extract outbound vertical links (src < 68, dst >= 68) and interposer links (src >= 68, dst >= 68)
    v_rc = sorted([float(r["util_pct"]) for r in rows if r["technique"] == "RC" and int(r["src_router"]) < 68 and int(r["dst_router"]) >= 68])
    v_mtr = sorted([float(r["util_pct"]) for r in rows if r["technique"] == "MTR" and int(r["src_router"]) < 68 and int(r["dst_router"]) >= 68])

    W, H = 860, 340
    svg = SVG(W, H)
    svg.text(W / 2, 22, "RC Fig. 11 Reproduction: Outbound Boundary Link Utilization Distribution (ASAC Workload, RC vs MTR)", size=12.5, weight="bold")
    x0, y0, pw, ph = 70, 56, 740, 220
    ymax = max(100.0, max(v_rc + v_mtr + [80.0]) * 1.1)
    draw_axes_and_grid(svg, x0, y0, pw, ph, 0, len(v_rc), 0, ymax, xticks=0, yticks=5,
                       xlabel="20 Boundary Vertical Links (sorted by utilization)", ylabel="Link Utilization (%)", yfmt="{:.0f}%")
    n = max(1, len(v_rc))
    step = pw / n
    bw = step * 0.36
    for i in range(n):
        bx = x0 + i * step + step * 0.12
        for j, (vals, tech) in enumerate([(v_mtr, "MTR"), (v_rc, "RC")]):
            v = vals[i] if i < len(vals) else 0.0
            bh = v / ymax * ph
            svg.rect(bx + j * (bw + 1), y0 + ph - bh, bw, bh, fill=COLORS_RC[tech])
        svg.text(bx + bw, y0 + ph + 13, f"B{i}", size=8.0)

    def _std(vs):
        if not vs: return 0.0
        m = sum(vs) / len(vs)
        return math.sqrt(sum((x - m) ** 2 for x in vs) / len(vs))

    svg.rect(x0 + 18, y0 + 10, 320, 44, fill="#ffffff", stroke="#d1d5db", sw=1, rx=4)
    svg.text(x0 + 28, y0 + 28, f"MTR: mean={sum(v_mtr)/len(v_mtr):.1f}%, std={_std(v_mtr):.1f}%, max={max(v_mtr):.1f}%", size=10, anchor="start", fill=COLORS_RC["MTR"], weight="bold")
    svg.text(x0 + 28, y0 + 45, f"RC : mean={sum(v_rc)/len(v_rc):.1f}%, std={_std(v_rc):.1f}%, max={max(v_rc):.1f}%", size=10, anchor="start", fill=COLORS_RC["RC"], weight="bold")
    svg.save(os.path.join(RC_DIR, "rc_fig11_link_util.svg"))


def plot_rc_fig12():
    rows = read_csv(os.path.join(RC_DIR, "fig12_workload_proxy.csv"))
    W, H = 860, 340
    svg = SVG(W, H)
    svg.text(W / 2, 22, "RC Fig. 12 Proxy: Normalized Runtime (PARSEC Homogeneous & GPU Heterogeneous BookSim Proxy, lower is better)", size=12, weight="bold")
    x0, y0, pw, ph = 65, 55, 760, 210
    draw_axes_and_grid(svg, x0, y0, pw, ph, 0, len(rows), 0.85, 1.05, xticks=0, yticks=4,
                       ylabel="Normalized Runtime (vs MTR)", yfmt="{:.2f}")
    draw_legend(svg, 330, 40, ["MTR", "RC"], COLORS_RC, None, cols=2, col_w=90)
    step = pw / len(rows)
    bw = step * 0.34
    for i, r in enumerate(rows):
        bx = x0 + i * step + step * 0.15
        for j, (key, tech) in enumerate([("mtr_norm_runtime", "MTR"), ("rc_norm_runtime", "RC")]):
            v = float(r[key])
            bh = max(1.0, (v - 0.85) / 0.20 * ph)
            svg.rect(bx + j * (bw + 2), y0 + ph - bh, bw, bh, fill=COLORS_RC[tech])
        svg.text(bx + bw, y0 + ph + 16, r["workload"], size=9.0, rot=-20)
    # Separator between PARSEC (7) and GPU (3)
    sx = x0 + 7 * step
    svg.line(sx, y0, sx, y0 + ph, "#9ca3af", 1.2, "4,3")
    svg.text(x0 + 3.5 * step, y0 + ph + 48, "PARSEC Proxy (Homogeneous)", size=10, weight="bold")
    svg.text(x0 + 8.5 * step, y0 + ph + 48, "GPU Proxy (Heterogeneous)", size=10, weight="bold")
    svg.save(os.path.join(RC_DIR, "rc_fig12_workload_proxy.svg"))


def plot_rc_fig13():
    rows = read_csv(os.path.join(RC_DIR, "fig13_adaptive.csv"))
    W, H = 760, 320
    svg = SVG(W, H)
    svg.text(W / 2, 22, "RC Fig. 13 Reproduction: Routing Obliviousness — Static XY vs Dynamic Credit-Based Adaptive Routing", size=12, weight="bold")
    panels = [("4x4_4B", "4x4 GPU (4B) + 2x2 CPU (68 nodes, 84 routers)"),
              ("8x8_8B", "8x8 GPU (8B) + 4x4 CPU (272 nodes, 304 routers)")]
    for idx, (sys_k, title) in enumerate(panels):
        sub = [r for r in rows if r["system"] == sys_k]
        x0, y0, pw, ph = 80 + idx * 365, 62, 280, 200
        ymax = max((float(r["sat_flit_rate"]) for r in sub), default=0.2) * 1.25
        draw_axes_and_grid(svg, x0, y0, pw, ph, 0, 2, 0, ymax, xticks=0, yticks=4,
                           ylabel="Saturation Throughput (flits/node/cyc)", title=title, yfmt="{:.3f}")
        for i, r in enumerate(sub):
            v = float(r["sat_flit_rate"])
            col = "#374151" if r["routing"] == "Static" else "#2563eb"
            bx = x0 + 48 + i * 115
            bw = 68
            bh = v / ymax * ph
            svg.rect(bx, y0 + ph - bh, bw, bh, fill=col)
            svg.text(bx + bw / 2, y0 + ph - bh - 6, f"{v:.4f}", size=10, weight="bold")
            svg.text(bx + bw / 2, y0 + ph + 16, r["routing"] + " Routing", size=10, weight="bold")
    svg.save(os.path.join(RC_DIR, "rc_fig13_adaptive.svg"))


def plot_rc_fig14():
    rows = read_csv(os.path.join(RC_DIR, "fig14_scalability.csv"))
    techs = ["MTR", "ITB", "VC-SEP", "RC"]
    panels = [
        ("14a_8x4x4_4B", "(a) 8x(4x4 GPU) + 1x(2x2 CPU), 4B (132 nodes)"),
        ("14b_2x8x8_4B", "(b) 2x(8x8 GPU) + 1x(2x2 CPU), 4B (132 nodes)"),
        ("14c_4x8x8_4B", "(c) 4x(8x8 GPU) + 1x(4x4 CPU), 4B (272 nodes)"),
        ("14d_4x8x8_8B", "(d) 4x(8x8 GPU) + 1x(4x4 CPU), 8B (272 nodes)"),
    ]
    W, H = 960, 620
    svg = SVG(W, H)
    svg.text(W / 2, 22, "RC Fig. 14 Reproduction: System Scalability across Chiplet Sizes & Boundary Counts (with ZLL Insets)", size=13, weight="bold")
    draw_legend(svg, 270, 42, techs, COLORS_RC, MARKERS, cols=4, col_w=110)

    pw, ph = 390, 210
    for idx, (tag, title) in enumerate(panels):
        col, row = idx % 2, idx // 2
        x0 = 70 + col * 465
        y0 = 75 + row * 270
        sub = [r for r in rows if r["tag"] == tag]
        xmax = max((float(r["rate"]) for r in sub), default=0.015) * 1.05
        xmin = 0.0
        ymin, ymax = 20.0, 180.0
        draw_axes_and_grid(svg, x0, y0, pw, ph, xmin, xmax, ymin, ymax,
                           xticks=4, yticks=4, xlabel="Injection Rate (pkts/node/cyc)" if row == 1 else "",
                           ylabel="Avg Packet Latency (cyc)" if col == 0 else "", title=title, xfmt="{:.3f}")
        zlls = {}
        for tech in techs:
            pts_raw = sorted([(float(r["rate"]), float(r["plat"])) for r in sub if r["technique"] == tech])
            if pts_raw:
                zlls[tech] = pts_raw[0][1]
            pts = []
            for rx, ry in pts_raw:
                px = x0 + (rx - xmin) / (xmax - xmin) * pw
                py = y0 + ph - (min(ymax, max(ymin, ry)) - ymin) / (ymax - ymin) * ph
                pts.append((px, py))
            svg.polyline(pts, COLORS_RC[tech], 2.0)
            for px, py in pts:
                svg.marker(px, py, MARKERS[tech], COLORS_RC[tech], 2.8)
        # ZLL inset bar chart (bottom-right of panel)
        ix, iy, iw, ih = x0 + pw - 135, y0 + ph - 88, 126, 78
        svg.rect(ix, iy, iw, ih, fill="#ffffff", stroke="#6b7280", sw=0.8)
        svg.text(ix + iw / 2, iy + 11, "ZLL (cycles)", size=8.5, weight="bold")
        zmax = max(zlls.values()) * 1.15 if zlls else 80.0
        for ti, tech in enumerate(techs):
            zv = zlls.get(tech, 0.0)
            bh = zv / zmax * (ih - 24)
            bx = ix + 10 + ti * 28
            svg.rect(bx, iy + ih - 8 - bh, 20, bh, fill=COLORS_RC[tech])
            svg.text(bx + 10, iy + ih - 10 - bh, f"{zv:.0f}", size=7.5)

    svg.save(os.path.join(RC_DIR, "rc_fig14_scalability.svg"))


def plot_rc_fig15():
    rows = read_csv(os.path.join(RC_DIR, "fig15_8b_all_traffic.csv"))
    traffics = ["asymmetric", "bad_dragon", "badperm_yarc", "bit-complement",
                "randperm", "shuffle", "tornado", "transpose", "uniform"]
    techs = ["MTR", "ITB", "VC-SEP", "RC"]
    lut = {(r["traffic"], r["technique"]): (float(r["zll"]), float(r["sat_rate"])) for r in rows}

    W, H = 960, 380
    svg = SVG(W, H)
    svg.text(W / 2, 22, "RC Fig. 15 Reproduction: 8 Boundaries / 8x8 GPU (272 nodes) — ZLL (Bars, Left) & Saturation Throughput (Dots, Right)", size=12, weight="bold")
    draw_legend(svg, 270, 42, techs, COLORS_RC, None, cols=4, col_w=110)

    x0, y0, pw, ph = 65, 65, 815, 230
    ymax_l = 100.0
    ymax_r = max((v[1] for v in lut.values()), default=0.010) * 1.18
    draw_axes_and_grid(svg, x0, y0, pw, ph, 0, len(traffics), 0, ymax_l, xticks=0, yticks=5,
                       ylabel="Zero-Load Latency (cycles)", yfmt="{:.0f}")
    # Right Y-axis ticks (Throughput)
    for i in range(6):
        v = ymax_r * i / 5
        yy = y0 + ph - ph * i / 5
        svg.text(x0 + pw + 6, yy + 3.5, f"{v:.4f}", size=9.0, anchor="start", fill="#4b5563")
    svg.text(x0 + pw + 56, y0 + ph / 2, "Saturation Rate (pkts/node/cyc)", size=10, fill="#374151", rot=90)

    step = pw / len(traffics)
    bw = step * 0.18
    for ti, tname in enumerate(traffics):
        gx = x0 + ti * step + step * 0.12
        for ki, tech in enumerate(techs):
            zll, sat = lut.get((tname, tech), (0.0, 0.0))
            bx = gx + ki * (bw + 1.5)
            bh = min(ymax_l, zll) / ymax_l * ph
            svg.rect(bx, y0 + ph - bh, bw, bh, fill=COLORS_RC[tech], stroke="#111827", sw=0.5)
            dy = y0 + ph - min(ymax_r, sat) / ymax_r * ph
            svg.add(f'<circle cx="{bx+bw/2:.2f}" cy="{dy:.2f}" r="3.4" fill="#ffffff" stroke="#111827" stroke-width="1.2"/>')
        svg.text(gx + 2 * bw, y0 + ph + 16, tname, size=9.0, rot=-18)

    svg.save(os.path.join(RC_DIR, "rc_fig15_8b_all_traffic.svg"))


def plot_rc_fig16():
    rows = read_csv(os.path.join(RC_DIR, "fig16_rcbuf_vc_sens.csv"))
    rcbs = ["1", "2", "4", "8", "16", "32", "64", "128", "256", "512", "1024", "inf"]
    vcs = ["1", "2", "4", "8"]
    vc_cols = {"1": "#2563eb", "2": "#16a34a", "4": "#ea580c", "8": "#111827"}
    lut = {(r["rc_buf_size"], r["num_vcs"]): float(r["sat_throughput"]) for r in rows}

    W, H = 940, 350
    svg = SVG(W, H)
    svg.text(W / 2, 22, "RC Fig. 16 Reproduction: Throughput Sensitivity to rc_buffer Size & VC Count (apu_68, 4B/chiplet)", size=12.5, weight="bold")
    for i, v in enumerate(vcs):
        lx = 290 + i * 95
        svg.rect(lx, 36, 14, 10, fill=vc_cols[v])
        svg.text(lx + 20, 45, f"{v} VC", size=10, anchor="start", weight="bold")

    x0, y0, pw, ph = 65, 62, 840, 225
    ymax = max(lut.values(), default=0.025) * 1.15
    draw_axes_and_grid(svg, x0, y0, pw, ph, 0, len(rcbs), 0, ymax, xticks=0, yticks=5,
                       xlabel="rc_buffer size (packets)", ylabel="Saturation Throughput (pkts/node/cyc)", yfmt="{:.3f}")
    step = pw / len(rcbs)
    bw = step * 0.18
    for i, rcb in enumerate(rcbs):
        gx = x0 + i * step + step * 0.12
        for j, v in enumerate(vcs):
            val = lut.get((rcb, v), 0.0)
            bh = val / ymax * ph
            svg.rect(gx + j * (bw + 1), y0 + ph - bh, bw, bh, fill=vc_cols[v])
        svg.text(gx + 2 * bw, y0 + ph + 15, rcb, size=9.5, weight="bold")

    svg.save(os.path.join(RC_DIR, "rc_fig16_rcbuf_vc_sens.svg"))


def plot_rc_fig17():
    rows = read_csv(os.path.join(RC_DIR, "fig17_energy.csv"))
    traffics = ["asymmetric", "bad_dragon", "badperm_yarc", "bit-complement",
                "randperm", "shuffle", "tornado", "transpose", "uniform"]
    techs = ["MTR", "ITB", "VC-SEP", "RC"]
    lut = {(r["traffic"], r["technique"]): float(r["norm_energy"]) for r in rows}

    W, H = 940, 350
    svg = SVG(W, H)
    svg.text(W / 2, 22, "RC Fig. 17 Reproduction: Normalized Network Energy across 9 Synthetic Traffic Patterns (0.013 pkt/n/c, vs MTR)", size=12, weight="bold")
    draw_legend(svg, 260, 42, techs, COLORS_RC, None, cols=4, col_w=110)

    x0, y0, pw, ph = 65, 62, 840, 215
    ymax = max(2.0, min(3.0, max(lut.values(), default=2.0) * 1.1))
    draw_axes_and_grid(svg, x0, y0, pw, ph, 0, len(traffics), 0, ymax, xticks=0, yticks=4,
                       ylabel="Normalized Energy (vs MTR)", yfmt="{:.1f}")
    # Reference line at 1.0
    y10 = y0 + ph - 1.0 / ymax * ph
    svg.line(x0, y10, x0 + pw, y10, "#6b7280", 1.0, "4,3")
    step = pw / len(traffics)
    bw = step * 0.18
    for ti, tname in enumerate(traffics):
        gx = x0 + ti * step + step * 0.12
        for ki, tech in enumerate(techs):
            v = min(ymax, lut.get((tname, tech), 0.0))
            bh = v / ymax * ph
            svg.rect(gx + ki * (bw + 1.5), y0 + ph - bh, bw, bh, fill=COLORS_RC[tech])
        svg.text(gx + 2 * bw, y0 + ph + 16, tname, size=9.0, rot=-18)

    svg.save(os.path.join(RC_DIR, "rc_fig17_energy.svg"))


# ==============================================================================
# DFBM PAPER FIGURES (Figs. 3, 10, 11, 12, 13-14, 15, 16, 17)
# ==============================================================================

def plot_dfbm_fig3():
    rows = read_csv(os.path.join(DFBM_DIR, "fig3_vn_activity.csv"))
    W, H = 820, 320
    svg = SVG(W, H)
    svg.text(W / 2, 22, "DFBM Fig. 3 Reproduction: Spatio-Temporal VN Activity Distribution (MESI_Two_Level 3-VN Proxy)", size=12.5, weight="bold")
    vn_cols = {"VN0 (Req)": "#2563eb", "VN1 (Fwd-Req)": "#16a34a", "VN2 (Rsp)": "#dc2626"}
    draw_legend(svg, 210, 42, list(vn_cols.keys()), vn_cols, None, cols=3, col_w=140)

    x0, y0, pw, ph = 65, 60, 720, 210
    xmax = max((int(r["sample_time"]) for r in rows), default=750)
    ymax = max((max(int(r["vn0_req"]), int(r["vn1_fwd"]), int(r["vn2_rsp"])) for r in rows), default=40) * 1.15
    draw_axes_and_grid(svg, x0, y0, pw, ph, 0, xmax, 0, ymax, xticks=7, yticks=5,
                       xlabel="Sample Time (cycles)", ylabel="VN Activities (pkts/window)", xfmt="{:.0f}")
    for key, col in [("vn0_req", "#2563eb"), ("vn1_fwd", "#16a34a"), ("vn2_rsp", "#dc2626")]:
        pts = [(x0 + int(r["sample_time"]) / xmax * pw, y0 + ph - int(r[key]) / ymax * ph) for r in rows]
        svg.polyline(pts, col, 1.8)
    svg.save(os.path.join(DFBM_DIR, "dfbm_fig3_vn_activity.svg"))


def plot_dfbm_fig10_or_11(csv_name, svg_name, main_title):
    rows = read_csv(os.path.join(DFBM_DIR, csv_name))
    techs = ["MTR", "DeFT", "RC", "DFBM"]
    panels = [
        ("uniform_random", 2, "(a) uniform_random 2VCs"),
        ("bit_rotation",   2, "(b) bit_rotation 2VCs"),
        ("uniform_random", 4, "(c) uniform_random 4VCs"),
        ("bit_rotation",   4, "(d) bit_rotation 4VCs"),
    ]
    W, H = 1080, 320
    svg = SVG(W, H)
    svg.text(W / 2, 22, main_title, size=12.5, weight="bold")
    draw_legend(svg, 330, 42, techs, COLORS_DFBM, MARKERS, cols=4, col_w=105)

    pw, ph = 205, 190
    ymin, ymax = 25.0, 95.0
    for idx, (tname, vpv, title) in enumerate(panels):
        x0 = 60 + idx * 255
        y0 = 70
        sub = [r for r in rows if r["traffic"] == tname and int(r["vcs_per_vn"]) == vpv]
        xmax = max((float(r["total_rate"]) for r in sub), default=0.22) * 1.03
        xmin = 0.0
        draw_axes_and_grid(svg, x0, y0, pw, ph, xmin, xmax, ymin, ymax, xticks=4, yticks=4,
                           xlabel="Injection Rate (pkts/cyc/node)", ylabel="Latency (cycles)" if idx == 0 else "",
                           title=title, xfmt="{:.2f}")
        for tech in techs:
            pts_raw = sorted([(float(r["total_rate"]), float(r["avg_plat"])) for r in sub if r["technique"] == tech])
            pts = []
            for rx, ry in pts_raw:
                px = x0 + (rx - xmin) / (xmax - xmin) * pw
                py = y0 + ph - (min(ymax, max(ymin, ry)) - ymin) / (ymax - ymin) * ph
                pts.append((px, py))
            svg.polyline(pts, COLORS_DFBM[tech], 2.0)
            for px, py in pts:
                svg.marker(px, py, MARKERS[tech], COLORS_DFBM[tech], 2.8)
    svg.save(os.path.join(DFBM_DIR, svg_name))


def plot_dfbm_fig12():
    rows = read_csv(os.path.join(DFBM_DIR, "fig12_area_power.csv"))
    W, H = 820, 320
    svg = SVG(W, H)
    svg.text(W / 2, 22, "DFBM Fig. 12 Reproduction: Comparative Normalized Area & Power Overhead (OpenSMART + BookSim Activity)", size=12, weight="bold")
    for pidx, (col_key, title, ylab) in enumerate([("norm_area", "(a) Normalized Area (vs MTR)", "Normalized Area"),
                                                   ("norm_power", "(b) Normalized Power (vs MTR)", "Normalized Power")]):
        x0, y0, pw, ph = 70 + pidx * 390, 58, 320, 200
        draw_axes_and_grid(svg, x0, y0, pw, ph, 0, len(rows), 0.8, 1.65, xticks=0, yticks=4,
                           ylabel=ylab, title=title, yfmt="{:.2f}")
        bw = 42
        for i, r in enumerate(rows):
            sc = r["scheme"]
            v = float(r[col_key])
            bx = x0 + 18 + i * 60
            bh = max(2.0, (v - 0.8) / 0.85 * ph)
            svg.rect(bx, y0 + ph - bh, bw, bh, fill=COLORS_DFBM[sc])
            svg.text(bx + bw / 2, y0 + ph - bh - 5, f"{v:.3f}", size=9.0, weight="bold")
            svg.text(bx + bw / 2, y0 + ph + 16, sc, size=9.5, weight="bold")
    svg.save(os.path.join(DFBM_DIR, "dfbm_fig12_area_power.svg"))


def plot_dfbm_figs13_14():
    rows13 = read_csv(os.path.join(DFBM_DIR, "fig13_fullsys_uniform.csv"))
    rows14 = read_csv(os.path.join(DFBM_DIR, "fig14_fullsys_nonuniform.csv"))
    techs = ["MTR", "DeFT", "RC", "DFBM"]

    W, H = 980, 560
    svg = SVG(W, H)
    svg.text(W / 2, 22, "DFBM Figs. 13 & 14 Proxy: Normalized Latency under 3-VN MESI_Two_Level Coherence Workloads (2 VCs/VN)", size=12.5, weight="bold")
    draw_legend(svg, 280, 42, techs, COLORS_DFBM, None, cols=4, col_w=105)

    for pidx, (rows, title) in enumerate([
        (rows13, "Fig. 13 Proxy: Uniform Vertical Channel Distribution (16 VLs)"),
        (rows14, "Fig. 14 Proxy: Non-Uniform Vertical Channel Distribution (12 VLs)"),
    ]):
        x0, y0, pw, ph = 65, 76 + pidx * 245, 880, 175
        ymax = max(1.35, min(1.8, max(float(r[f"{t}_norm"]) for r in rows for t in techs) * 1.08))
        ymin = 0.70
        draw_axes_and_grid(svg, x0, y0, pw, ph, 0, len(rows), ymin, ymax, xticks=0, yticks=4,
                           ylabel="Normalized Latency", title=title, yfmt="{:.2f}")
        y1 = y0 + ph - (1.0 - ymin) / (ymax - ymin) * ph
        svg.line(x0, y1, x0 + pw, y1, "#6b7280", 1.0, "4,3")
        step = pw / len(rows)
        bw = step * 0.18
        for wi, r in enumerate(rows):
            gx = x0 + wi * step + step * 0.12
            for ti, tech in enumerate(techs):
                v = min(ymax, float(r[f"{tech}_norm"]))
                bh = max(1.0, (v - ymin) / (ymax - ymin) * ph)
                svg.rect(gx + ti * (bw + 1.5), y0 + ph - bh, bw, bh, fill=COLORS_DFBM[tech])
            svg.text(gx + 2 * bw, y0 + ph + 15, r["workload"], size=9.5, weight="bold" if r["workload"] == "Avg" else "normal")
    svg.save(os.path.join(DFBM_DIR, "dfbm_figs13_14_fullsys_proxy.svg"))


def plot_dfbm_fig15():
    rows = read_csv(os.path.join(DFBM_DIR, "fig15_cvndb_capacity.csv"))
    caps = [4, 5, 6, 7, 8, 9, 10, 11, 12, 0]
    palette = ["#991b1b", "#dc2626", "#ea580c", "#d97706", "#65a30d",
               "#16a34a", "#0d9488", "#0284c7", "#2563eb", "#111827"]
    W, H = 960, 380
    svg = SVG(W, H)
    svg.text(W / 2, 22, "DFBM Fig. 15 Reproduction: Impact of CVN-DB Buffer Capacity (4..12, Infinite) with Varying VCs", size=12.5, weight="bold")
    for idx, cap in enumerate(caps):
        lab = "Inf" if cap == 0 else str(cap)
        lx = 90 + idx * 80
        svg.line(lx, 42, lx + 16, 42, palette[idx], 2.2)
        svg.text(lx + 21, 45.5, lab, size=9.5, anchor="start", weight="bold")

    for pidx, (vpv, title) in enumerate([(2, "(a) 2 VCs per VN"), (4, "(b) 4 VCs per VN")]):
        x0, y0, pw, ph = 65 + pidx * 465, 72, 405, 250
        sub = [r for r in rows if int(r["vcs_per_vn"]) == vpv]
        xmax = max((float(r["total_rate"]) for r in sub), default=0.25) * 1.03
        ymin, ymax = 25.0, 95.0
        draw_axes_and_grid(svg, x0, y0, pw, ph, 0.0, xmax, ymin, ymax, xticks=5, yticks=5,
                           xlabel="Injection Rate (pkts/cyc/node)", ylabel="Latency (cycles)" if pidx == 0 else "",
                           title=title, xfmt="{:.2f}")
        for ci, cap in enumerate(caps):
            pts_raw = sorted([(float(r["total_rate"]), float(r["avg_plat"])) for r in sub if int(r["rcb"]) == cap])
            pts = []
            for rx, ry in pts_raw:
                px = x0 + rx / xmax * pw
                py = y0 + ph - (min(ymax, max(ymin, ry)) - ymin) / (ymax - ymin) * ph
                pts.append((px, py))
            sw = 2.4 if cap in (4, 8, 0) else 1.5
            dash = "5,3" if cap == 0 else ""
            svg.polyline(pts, palette[ci], sw, dash)
            for px, py in pts:
                svg.marker(px, py, "circle" if cap != 0 else "diamond", palette[ci], 2.3)

    svg.save(os.path.join(DFBM_DIR, "dfbm_fig15_cvndb_capacity.svg"))


def plot_dfbm_fig16():
    rows = read_csv(os.path.join(DFBM_DIR, "fig16_shared_vs_dedicated.csv"))
    series = [
        ("2VCs-Share",     "#dc2626", "circle",   ""),
        ("2VCs-Dedicated", "#7f1d1d", "triangle", "5,3"),
        ("4VCs-Share",     "#2563eb", "square",   ""),
        ("4VCs-Dedicated", "#1e3a8a", "diamond",  "5,3"),
    ]
    W, H = 760, 360
    svg = SVG(W, H)
    svg.text(W / 2, 22, "DFBM Fig. 16 Reproduction: Latency & Throughput Impact — Shared (CVN-DB) vs Dedicated per-VN Buffers", size=12, weight="bold")
    for i, (lab, col, mk, dsh) in enumerate(series):
        lx = 115 + i * 150
        svg.line(lx, 42, lx + 20, 42, col, 2.2, dsh)
        svg.marker(lx + 10, 42, mk, col, 3.0)
        svg.text(lx + 26, 45.5, lab, size=10, anchor="start", weight="bold")

    x0, y0, pw, ph = 70, 65, 650, 240
    xmax = max((float(r["total_rate"]) for r in rows), default=0.28) * 1.03
    ymin, ymax = 25.0, 95.0
    draw_axes_and_grid(svg, x0, y0, pw, ph, 0.0, xmax, ymin, ymax, xticks=6, yticks=5,
                       xlabel="Injection Rate (pkts/cyc/node)", ylabel="Average Latency (cycles)", xfmt="{:.2f}")
    for lab, col, mk, dsh in series:
        pts_raw = sorted([(float(r["total_rate"]), float(r["avg_plat"])) for r in rows if r["tag"] == lab])
        pts = [(x0 + rx / xmax * pw, y0 + ph - (min(ymax, max(ymin, ry)) - ymin) / (ymax - ymin) * ph) for rx, ry in pts_raw]
        svg.polyline(pts, col, 2.2, dsh)
        for px, py in pts:
            svg.marker(px, py, mk, col, 3.2)
    svg.save(os.path.join(DFBM_DIR, "dfbm_fig16_shared_vs_dedicated.svg"))


def plot_dfbm_fig17():
    rows = read_csv(os.path.join(DFBM_DIR, "fig17_dummy_packets.csv"))
    W, H = 820, 320
    svg = SVG(W, H)
    svg.text(W / 2, 22, "DFBM Fig. 17 Proxy: Percentage of Localized Dummy Packets across 11 PARSEC Coherence Profiles", size=12, weight="bold")
    x0, y0, pw, ph = 65, 52, 720, 195
    ymax = max(0.5, max((float(r["dummy_pct"]) for r in rows), default=0.5) * 1.35)
    draw_axes_and_grid(svg, x0, y0, pw, ph, 0, len(rows) - 1, 0.0, ymax, xticks=0, yticks=4,
                       ylabel="Dummy Packet Percentage (%)", yfmt="{:.2f}%")
    pts = []
    for i, r in enumerate(rows):
        px = x0 + (i + 0.5) / len(rows) * pw
        v = float(r["dummy_pct"])
        py = y0 + ph - v / ymax * ph
        pts.append((px, py))
        svg.text(px, y0 + ph + 16, r["workload"], size=9.0, rot=-25)
    svg.polyline(pts, "#2563eb", 2.2)
    for px, py in pts:
        svg.marker(px, py, "circle", "#2563eb", 3.5)
    svg.save(os.path.join(DFBM_DIR, "dfbm_fig17_dummy_packets.svg"))


def main():
    print("Generating RC SVGs...")
    plot_rc_fig8()
    plot_rc_fig9()
    plot_rc_fig10()
    plot_rc_fig11()
    plot_rc_fig12()
    plot_rc_fig13()
    plot_rc_fig14()
    plot_rc_fig15()
    plot_rc_fig16()
    plot_rc_fig17()
    print("Generating DFBM SVGs...")
    plot_dfbm_fig3()
    plot_dfbm_fig10_or_11("fig10_uniform_synthetic.csv", "dfbm_fig10_uniform_synthetic.svg",
                          "DFBM Fig. 10 Reproduction: Latency & Throughput under Uniform Vertical Channels (16 VLs)")
    plot_dfbm_fig10_or_11("fig11_nonuniform_synthetic.csv", "dfbm_fig11_nonuniform_synthetic.svg",
                          "DFBM Fig. 11 Reproduction: Latency & Throughput under Non-Uniform Vertical Channels (12 VLs)")
    plot_dfbm_fig12()
    plot_dfbm_figs13_14()
    plot_dfbm_fig15()
    plot_dfbm_fig16()
    plot_dfbm_fig17()
    print("ALL 18 DAY 3 SVG FIGURES GENERATED SUCCESSFULLY!")


if __name__ == "__main__":
    main()
