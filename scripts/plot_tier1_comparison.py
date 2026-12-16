#!/usr/bin/env python3
"""Pure-Python SVG plotter for Tier 1 Cross-Simulator Verification:
BookSim 2.0 vs gem5 Garnet 3.0 vs MIT DSENT 45nm.
"""

import csv
import math
import os

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
T1_DIR = os.path.join(ROOT, "results", "tier1_garnet_dsent")
DFBM_DIR = os.path.join(ROOT, "results", "dfbm")

COLORS = {
    "MTR": "#1f77b4",
    "DeFT": "#ff7f0e",
    "RC": "#2ca02c",
    "DFBM": "#d62728",
    "ITB": "#9467bd",
    "VC-SEP": "#ff7f0e",
    "CVN-DB": "#9467bd",
    "BookSim 4-stage": "#7f7f7f",
    "Garnet 2-cyc": "#1f77b4",
    "Garnet 1-cyc": "#2ca02c",
    "DSENT 45nm": "#d62728",
    "Day3 Proxy": "#ff7f0e",
    "Paper RTL": "#1f77b4",
}


def load_csv(path):
    with open(path) as f:
        return list(csv.DictReader(f))


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def svg_header(w, h, title):
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        '<style>text{font-family:DejaVu Sans,Arial,sans-serif;fill:#222;} .title{font-size:15px;font-weight:bold;} .sub{font-size:12px;font-weight:bold;} .lbl{font-size:10px;} .tick{font-size:9px;fill:#444;}</style>',
        f'<text x="{w/2:.1f}" y="24" text-anchor="middle" class="title">{esc(title)}</text>',
    ]


def draw_line_panel(svg, x0, y0, pw, ph, title, xlabel, ylabel, series, xmax=None, ymax=None):
    # series: list of (name, color, dash, [(x, y), ...])
    svg.append(f'<rect x="{x0}" y="{y0}" width="{pw}" height="{ph}" fill="#fafafa" stroke="#ccc" stroke-width="1"/>')
    svg.append(f'<text x="{x0+pw/2:.1f}" y="{y0-8}" text-anchor="middle" class="sub">{esc(title)}</text>')
    all_x = [p[0] for _, _, _, pts in series for p in pts if not math.isnan(p[1])]
    all_y = [p[1] for _, _, _, pts in series for p in pts if not math.isnan(p[1])]
    if not all_x or not all_y:
        return
    xmin = 0.0
    xmax = xmax if xmax is not None else max(all_x) * 1.05
    ymin = 0.0
    ymax = ymax if ymax is not None else min(220.0, max(all_y) * 1.15)
    if ymax <= ymin:
        ymax = ymin + 10.0

    def sx(v): return x0 + (v - xmin) / (xmax - xmin) * pw
    def sy(v): return y0 + ph - (min(ymax, max(ymin, v)) - ymin) / (ymax - ymin) * ph

    # Grid & ticks
    for i in range(5):
        yv = ymin + (ymax - ymin) * i / 4.0
        yy = sy(yv)
        svg.append(f'<line x1="{x0}" y1="{yy:.1f}" x2="{x0+pw}" y2="{yy:.1f}" stroke="#e5e5e5" stroke-width="1"/>')
        svg.append(f'<text x="{x0-6}" y="{yy+3:.1f}" text-anchor="end" class="tick">{yv:.0f}</text>')
    for i in range(5):
        xv = xmin + (xmax - xmin) * i / 4.0
        xx = sx(xv)
        svg.append(f'<line x1="{xx:.1f}" y1="{y0}" x2="{xx:.1f}" y2="{y0+ph}" stroke="#e5e5e5" stroke-width="1"/>')
        svg.append(f'<text x="{xx:.1f}" y="{y0+ph+13}" text-anchor="middle" class="tick">{xv:.2f}</text>')

    svg.append(f'<text x="{x0+pw/2:.1f}" y="{y0+ph+28}" text-anchor="middle" class="lbl">{esc(xlabel)}</text>')
    svg.append(f'<text x="{x0-36}" y="{y0+ph/2:.1f}" text-anchor="middle" class="lbl" transform="rotate(-90 {x0-36} {y0+ph/2:.1f})">{esc(ylabel)}</text>')

    for name, color, dash, pts in series:
        valid = [(x, y) for x, y in pts if not math.isnan(y) and y <= ymax * 1.3]
        if not valid:
            continue
        pstr = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in valid)
        da = f' stroke-dasharray="{dash}"' if dash else ""
        svg.append(f'<polyline fill="none" stroke="{color}" stroke-width="2"{da} points="{pstr}"/>')
        for x, y in valid:
            svg.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="2.6" fill="{color}"/>')

    # Legend inside top-left
    lx, ly = x0 + 8, y0 + 14
    for idx, (name, color, dash, _) in enumerate(series):
        yy = ly + idx * 13
        da = f' stroke-dasharray="{dash}"' if dash else ""
        svg.append(f'<line x1="{lx}" y1="{yy-3}" x2="{lx+16}" y2="{yy-3}" stroke="{color}" stroke-width="2"{da}/>')
        svg.append(f'<text x="{lx+20}" y="{yy}" class="tick">{esc(name)}</text>')


def draw_grouped_bars(svg, x0, y0, pw, ph, title, ylabel, groups, bar_series, ymax=None, ref_band=None):
    # groups: [label1, label2, ...]
    # bar_series: [(name, color, [val_for_g0, val_for_g1, ...]), ...]
    svg.append(f'<rect x="{x0}" y="{y0}" width="{pw}" height="{ph}" fill="#fafafa" stroke="#ccc" stroke-width="1"/>')
    svg.append(f'<text x="{x0+pw/2:.1f}" y="{y0-8}" text-anchor="middle" class="sub">{esc(title)}</text>')
    all_v = [v for _, _, vals in bar_series for v in vals if not math.isnan(v)]
    ymax = ymax if ymax is not None else max(all_v) * 1.18

    def sy(v): return y0 + ph - (min(ymax, max(0.0, v)) / ymax) * ph

    if ref_band is not None:
        lo, hi, label = ref_band
        y_hi, y_lo = sy(hi), sy(lo)
        svg.append(f'<rect x="{x0}" y="{y_hi:.1f}" width="{pw}" height="{y_lo-y_hi:.1f}" fill="#d62728" fill-opacity="0.10"/>')
        svg.append(f'<text x="{x0+pw-4}" y="{y_hi+11:.1f}" text-anchor="end" class="tick" fill="#a01010">{esc(label)}</text>')

    for i in range(5):
        yv = ymax * i / 4.0
        yy = sy(yv)
        svg.append(f'<line x1="{x0}" y1="{yy:.1f}" x2="{x0+pw}" y2="{yy:.1f}" stroke="#e5e5e5" stroke-width="1"/>')
        lbl = f"{yv:.2f}" if ymax <= 3.0 else f"{yv:.0f}"
        svg.append(f'<text x="{x0-6}" y="{yy+3:.1f}" text-anchor="end" class="tick">{lbl}</text>')

    svg.append(f'<text x="{x0-38}" y="{y0+ph/2:.1f}" text-anchor="middle" class="lbl" transform="rotate(-90 {x0-38} {y0+ph/2:.1f})">{esc(ylabel)}</text>')

    ng = len(groups)
    ns = len(bar_series)
    gw = pw / ng
    bw = (gw * 0.76) / ns
    for gi, gname in enumerate(groups):
        gx = x0 + gi * gw + gw * 0.12
        for si, (sname, color, vals) in enumerate(bar_series):
            v = vals[gi]
            if math.isnan(v):
                continue
            bx = gx + si * bw
            by = sy(v)
            bh = y0 + ph - by
            svg.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw-1.5:.1f}" height="{bh:.1f}" fill="{color}" fill-opacity="0.88"/>')
            vtxt = f"{v:.2f}" if ymax <= 3.0 else f"{v:.1f}"
            svg.append(f'<text x="{bx+(bw-1.5)/2:.1f}" y="{by-3:.1f}" text-anchor="middle" style="font-size:8px;">{vtxt}</text>')
        svg.append(f'<text x="{x0+(gi+0.5)*gw:.1f}" y="{y0+ph+14}" text-anchor="middle" class="tick">{esc(gname)}</text>')

    # Legend top-right
    lx = x0 + 8
    ly = y0 + 12
    for si, (sname, color, _) in enumerate(bar_series):
        svg.append(f'<rect x="{lx + si*110}" y="{ly-8}" width="10" height="8" fill="{color}" fill-opacity="0.88"/>')
        svg.append(f'<text x="{lx + si*110 + 13}" y="{ly}" class="tick">{esc(sname)}</text>')


def plot_zll_comparison():
    g_rows = load_csv(os.path.join(T1_DIR, "garnet_zll_pipeline.csv"))
    b_unif = load_csv(os.path.join(DFBM_DIR, "fig10_uniform_synthetic.csv"))
    b_non = load_csv(os.path.join(DFBM_DIR, "fig11_nonuniform_synthetic.csv"))

    def get_bs_zll(rows, tech):
        sub = [float(r["avg_plat"]) for r in rows if r["technique"] == tech and r["traffic"] == "uniform" and int(r["vcs_per_vn"]) == 2]
        return min(sub) if sub else float("nan")

    def get_g_zll(rlat, topo, tech):
        for r in g_rows:
            if int(r["router_latency"]) == rlat and r["topology"] == topo and r["technique"] == tech:
                return float(r["avg_plat"])
        return float("nan")

    techs = ["MTR", "DeFT", "RC", "DFBM"]
    svg = svg_header(960, 400, "Tier 1 Verification: Zero-Load Latency — BookSim 2.0 (4-stage) vs gem5 Garnet 3.0 (2-cyc & 1-cyc VCT)")
    for idx, (topo, title, bs_rows) in enumerate([
        ("uniform", "Uniform 16 VLs (DFBM Fig. 10)", b_unif),
        ("nonuniform", "Non-Uniform 12 VLs (DFBM Fig. 11)", b_non),
    ]):
        series = [
            ("BookSim 4-stage", COLORS["BookSim 4-stage"], [get_bs_zll(bs_rows, t) for t in techs]),
            ("Garnet 2-cyc",    COLORS["Garnet 2-cyc"],    [get_g_zll(2, topo, t) for t in techs]),
            ("Garnet 1-cyc",    COLORS["Garnet 1-cyc"],    [get_g_zll(1, topo, t) for t in techs]),
        ]
        draw_grouped_bars(svg, 65 + idx * 460, 62, 405, 290, title, "Zero-Load Packet Latency (cycles)",
                          techs, series, ymax=55.0, ref_band=(16.0, 22.0, "DFBM Paper Range (16-22 cyc)"))
    svg.append("</svg>")
    out = os.path.join(T1_DIR, "tier1_zll_pipeline_comparison.svg")
    with open(out, "w") as f:
        f.write("\n".join(svg))
    print("Wrote", out)


def plot_garnet_figs10_11():
    u_rows = load_csv(os.path.join(T1_DIR, "garnet_dfbm_fig10_uniform.csv"))
    n_rows = load_csv(os.path.join(T1_DIR, "garnet_dfbm_fig11_nonuniform.csv"))
    svg = svg_header(980, 720, "Native gem5 Garnet 3.0 (2-cycle VCT): DFBM Figs. 10 (Uniform 16 VL) & 11 (Non-Uniform 12 VL)")
    panels = [
        (u_rows, "uniform_random", 2, "Fig. 10(a) Uniform 16 VL — Uniform (2 VCs/VN)"),
        (u_rows, "uniform_random", 4, "Fig. 10(b) Uniform 16 VL — Uniform (4 VCs/VN)"),
        (n_rows, "uniform_random", 2, "Fig. 11(a) Non-Uniform 12 VL — Uniform (2 VCs/VN)"),
        (n_rows, "shuffle",        2, "Fig. 11(c) Non-Uniform 12 VL — Shuffle (2 VCs/VN)"),
    ]
    for idx, (rows, traf, vcs, title) in enumerate(panels):
        col, row = idx % 2, idx // 2
        series = []
        for tech in ["MTR", "DeFT", "RC", "DFBM"]:
            pts = sorted([(float(r["rate"]) * 2.3333, float(r["avg_plat"]))
                          for r in rows if r["traffic"] == traf and int(r["vcs_per_vn"]) == vcs and r["technique"] == tech])
            series.append((tech, COLORS[tech], "", pts))
        draw_line_panel(svg, 70 + col * 470, 65 + row * 330, 405, 255, title,
                        "Injection Rate (flits/node/cycle)", "Avg Packet Latency (cycles)", series, ymax=180.0)
    svg.append("</svg>")
    out = os.path.join(T1_DIR, "tier1_garnet_dfbm_figs10_11.svg")
    with open(out, "w") as f:
        f.write("\n".join(svg))
    print("Wrote", out)


def plot_garnet_figs15_16():
    r15 = load_csv(os.path.join(T1_DIR, "garnet_dfbm_fig15_cvndb_cap.csv"))
    r16 = load_csv(os.path.join(T1_DIR, "garnet_dfbm_fig16_shared_vs_ded.csv"))
    svg = svg_header(980, 400, "Native gem5 Garnet 3.0 (2-cycle VCT): DFBM Fig. 15 (CVN-DB Capacity) & Fig. 16 (Shared vs Dedicated)")

    cap_colors = {"2": "#d62728", "4": "#ff7f0e", "6": "#bcbd22", "8": "#2ca02c", "12": "#1f77b4", "Infinite": "#333333"}
    s15 = []
    for cap in ["2", "4", "6", "8", "12", "Infinite"]:
        pts = sorted([(float(r["rate"]) * 2.3333, float(r["avg_plat"]))
                      for r in r15 if int(r["vcs_per_vn"]) == 2 and r["cvndb_cap"] == cap])
        s15.append((f"CVN-DB={cap}", cap_colors[cap], "4,2" if cap == "Infinite" else "", pts))
    draw_line_panel(svg, 70, 65, 405, 275, "Fig. 15(a) CVN-DB Capacity Sensitivity (2 VCs/VN)",
                    "Injection Rate (flits/node/cycle)", "Avg Packet Latency (cycles)", s15, ymax=160.0)

    s16 = [
        ("2VCs-Share",     "#d62728", "",    sorted([(float(r["rate"])*2.3333, float(r["avg_plat"])) for r in r16 if r["config"] == "2VCs-Share"])),
        ("2VCs-Dedicated", "#ff7f0e", "5,3", sorted([(float(r["rate"])*2.3333, float(r["avg_plat"])) for r in r16 if r["config"] == "2VCs-Dedicated"])),
        ("4VCs-Share",     "#1f77b4", "",    sorted([(float(r["rate"])*2.3333, float(r["avg_plat"])) for r in r16 if r["config"] == "4VCs-Share"])),
        ("4VCs-Dedicated", "#2ca02c", "5,3", sorted([(float(r["rate"])*2.3333, float(r["avg_plat"])) for r in r16 if r["config"] == "4VCs-Dedicated"])),
    ]
    draw_line_panel(svg, 540, 65, 405, 275, "Fig. 16 Shared CVN-DB vs Per-VN Dedicated Buffer",
                    "Injection Rate (flits/node/cycle)", "Avg Packet Latency (cycles)", s16, ymax=160.0)

    svg.append("</svg>")
    out = os.path.join(T1_DIR, "tier1_garnet_dfbm_figs15_16.svg")
    with open(out, "w") as f:
        f.write("\n".join(svg))
    print("Wrote", out)


def plot_dsent_calibration():
    d12 = load_csv(os.path.join(T1_DIR, "dsent45nm_dfbm_fig12.csv"))
    d17 = load_csv(os.path.join(T1_DIR, "dsent45nm_rc_fig17.csv"))

    svg = svg_header(1040, 420, "Tier 1 MIT DSENT 45nm (Bulk45LVT) Physical Power & Area Calibration")

    # Left: DFBM Fig. 12 Area & Power
    schemes = [r["scheme"] for r in d12]
    s12 = [
        ("DSENT 45nm Area",  "#d62728", [float(r["dsent_norm_area"]) for r in d12]),
        ("Paper RTL Area",   "#1f77b4", [float(r["paper_rtl_norm_area"]) for r in d12]),
        ("DSENT 45nm Power", "#2ca02c", [float(r["dsent_norm_power"]) for r in d12]),
    ]
    draw_grouped_bars(svg, 65, 65, 415, 295, "DFBM Fig. 12: Normalized Area & Power (vs MTR)",
                      "Normalized to MTR = 1.0", schemes, s12, ymax=2.0)

    # Right: RC Fig. 17 across 9 synthetic patterns (DSENT 45nm)
    trafs = []
    for r in d17:
        if r["traffic"] not in trafs:
            trafs.append(r["traffic"])
    short_t = [t.replace("bit-complement", "bitcomp").replace("badperm_yarc", "badperm").replace("bad_dragon", "baddrag") for t in trafs]
    def get17(t, tech):
        for r in d17:
            if r["traffic"] == t and r["technique"] == tech:
                return float(r["dsent_norm_energy"])
        return float("nan")
    s17 = [
        ("MTR",    COLORS["MTR"],    [get17(t, "MTR") for t in trafs]),
        ("ITB",    COLORS["ITB"],    [get17(t, "ITB") for t in trafs]),
        ("VC-SEP", COLORS["VC-SEP"], [get17(t, "VC-SEP") for t in trafs]),
        ("RC",     COLORS["RC"],     [get17(t, "RC") for t in trafs]),
    ]
    draw_grouped_bars(svg, 535, 65, 480, 295, "RC Fig. 17: DSENT 45nm Normalized Energy (9 Patterns)",
                      "Normalized Energy / 100k pkts", short_t, s17, ymax=1.35)

    svg.append("</svg>")
    out = os.path.join(T1_DIR, "tier1_dsent45nm_power_area.svg")
    with open(out, "w") as f:
        f.write("\n".join(svg))
    print("Wrote", out)


if __name__ == "__main__":
    plot_zll_comparison()
    plot_garnet_figs10_11()
    plot_garnet_figs15_16()
    plot_dsent_calibration()
