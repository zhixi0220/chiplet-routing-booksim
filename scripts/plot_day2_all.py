#!/usr/bin/env python3
"""
Pure-Python vector SVG plotting suite for Day 2 reproductions:
  - DeFT (DATE 2022)
  - ReD (IEEE TCAD 2024)
  - ScaDA-Rou (IEEE TCAS-II 2026)
  - Pitstop (IEEE HPCA 2021)
Zero third-party plotting dependencies; produces crisp multi-panel publication SVGs.
"""

import os
import csv
import math
from collections import defaultdict

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PALETTE = [
    "#1f77b4", "#d62728", "#2ca02c", "#ff7f0e",
    "#9467bd", "#8c564b", "#e377c2", "#17becf", "#7f7f7f"
]


def esc(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def read_csv(path: str):
    if not os.path.exists(path):
        return []
    with open(path) as f:
        return list(csv.DictReader(f))


class SVGCanvas:
    def __init__(self, width: int, height: int, title: str = ""):
        self.w = width
        self.h = height
        self.elems = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
            '<style>'
            'text { font-family: "DejaVu Sans", Arial, sans-serif; fill: #222; }'
            '.title { font-size: 15px; font-weight: bold; }'
            '.ptitle { font-size: 12px; font-weight: bold; }'
            '.axis { font-size: 10px; fill: #444; }'
            '.tick { font-size: 9px; fill: #555; }'
            '.leg { font-size: 9.5px; }'
            '</style>',
            f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        ]
        if title:
            self.elems.append(f'<text class="title" x="{width/2:.1f}" y="22" text-anchor="middle">{esc(title)}</text>')

    def add(self, s: str):
        self.elems.append(s)

    def save(self, path: str):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write("\n".join(self.elems) + "\n</svg>\n")


def draw_line_panel(
    cv: SVGCanvas, x0: float, y0: float, pw: float, ph: float,
    title: str, xlabel: str, ylabel: str, series: list,
    xmin=None, xmax=None, ymin=None, ymax=None,
    invert_x: bool = False, log_y: bool = False, show_legend: bool = True,
):
    # series: list of (label, color, dashed, [(x, y), ...])
    ml, mr, mt, mb = 50, 14, 24, 36
    gx, gy = x0 + ml, y0 + mt
    gw, gh = pw - ml - mr, ph - mt - mb

    all_x = [p[0] for _, _, _, pts in series for p in pts]
    all_y = [p[1] for _, _, _, pts in series for p in pts if (not log_y or p[1] > 0)]
    if not all_x or not all_y:
        cv.add(f'<text class="ptitle" x="{x0+pw/2:.1f}" y="{y0+ph/2:.1f}" text-anchor="middle">{esc(title)} (no data)</text>')
        return

    if xmin is None: xmin = min(all_x)
    if xmax is None: xmax = max(all_x)
    if xmax == xmin: xmax = xmin + 1.0
    if ymin is None: ymin = 0.0 if not log_y else max(1.0, min(all_y))
    if ymax is None: ymax = max(all_y) * 1.12
    if ymax <= ymin: ymax = ymin + 1.0

    def sx(v):
        t = (v - xmin) / (xmax - xmin)
        if invert_x: t = 1.0 - t
        return gx + max(0.0, min(1.0, t)) * gw

    def sy(v):
        if log_y:
            lv = math.log10(max(v, ymin))
            t = (lv - math.log10(ymin)) / max(1e-9, math.log10(ymax) - math.log10(ymin))
        else:
            t = (v - ymin) / (ymax - ymin)
        return gy + gh - max(0.0, min(1.0, t)) * gh

    cv.add(f'<rect x="{gx:.1f}" y="{gy:.1f}" width="{gw:.1f}" height="{gh:.1f}" fill="#fafafa" stroke="#ccc" stroke-width="1"/>')
    cv.add(f'<text class="ptitle" x="{gx+gw/2:.1f}" y="{y0+15:.1f}" text-anchor="middle">{esc(title)}</text>')

    # Grid & Y ticks
    ny = 4
    for i in range(ny + 1):
        if log_y:
            yv = ymin * ((ymax / ymin) ** (i / ny))
        else:
            yv = ymin + (ymax - ymin) * i / ny
        py = sy(yv)
        cv.add(f'<line x1="{gx:.1f}" y1="{py:.1f}" x2="{gx+gw:.1f}" y2="{py:.1f}" stroke="#e5e5e5" stroke-width="0.8"/>')
        lbl = f"{yv:.3g}" if yv < 10 else f"{yv:.0f}"
        cv.add(f'<text class="tick" x="{gx-5:.1f}" y="{py+3:.1f}" text-anchor="end">{lbl}</text>')

    # X ticks
    nx = 4
    for i in range(nx + 1):
        xv = xmin + (xmax - xmin) * i / nx
        px = sx(xv)
        cv.add(f'<line x1="{px:.1f}" y1="{gy:.1f}" x2="{px:.1f}" y2="{gy+gh:.1f}" stroke="#efefef" stroke-width="0.8"/>')
        lbl = f"{xv:.3g}"
        cv.add(f'<text class="tick" x="{px:.1f}" y="{gy+gh+12:.1f}" text-anchor="middle">{lbl}</text>')

    cv.add(f'<text class="axis" x="{gx+gw/2:.1f}" y="{gy+gh+27:.1f}" text-anchor="middle">{esc(xlabel)}</text>')
    cv.add(f'<text class="axis" x="{x0+13:.1f}" y="{gy+gh/2:.1f}" text-anchor="middle" transform="rotate(-90 {x0+13:.1f},{gy+gh/2:.1f})">{esc(ylabel)}</text>')

    # Plot curves
    for label, color, dashed, pts in series:
        pts_c = [(x, min(ymax, max(ymin, y))) for x, y in pts if (not log_y or y > 0)]
        if not pts_c:
            continue
        pts_c.sort(key=lambda p: p[0], reverse=invert_x)
        d_str = " ".join(f"{'M' if i==0 else 'L'}{sx(x):.1f},{sy(y):.1f}" for i, (x, y) in enumerate(pts_c))
        dash_attr = ' stroke-dasharray="5,3"' if dashed else ""
        cv.add(f'<path d="{d_str}" fill="none" stroke="{color}" stroke-width="1.8"{dash_attr}/>')
        for x, y in pts_c:
            cv.add(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="2.6" fill="{color}"/>')

    if show_legend:
        lx, ly = gx + 6, gy + 12
        for idx, (label, color, dashed, pts) in enumerate(series):
            if not pts:
                continue
            y_i = ly + idx * 12
            dash_attr = ' stroke-dasharray="4,2"' if dashed else ""
            cv.add(f'<line x1="{lx:.1f}" y1="{y_i-3:.1f}" x2="{lx+14:.1f}" y2="{y_i-3:.1f}" stroke="{color}" stroke-width="2"{dash_attr}/>')
            cv.add(f'<text class="leg" x="{lx+18:.1f}" y="{y_i:.1f}">{esc(label)}</text>')


def draw_grouped_bars(
    cv: SVGCanvas, x0: float, y0: float, pw: float, ph: float,
    title: str, ylabel: str, groups: list, series_names: list, values: dict,
    ymin=0.0, ymax=None, log_y: bool = False, show_legend: bool = True,
    rotate_x: bool = False,
):
    # values[(group, series)] = float
    ml, mr, mt, mb = 50, 14, 26, (56 if rotate_x else 36)
    gx, gy = x0 + ml, y0 + mt
    gw, gh = pw - ml - mr, ph - mt - mb

    all_v = [v for v in values.values() if v is not None and (not log_y or v > 0)]
    if not all_v:
        cv.add(f'<text class="ptitle" x="{x0+pw/2:.1f}" y="{y0+ph/2:.1f}" text-anchor="middle">{esc(title)} (no data)</text>')
        return
    if ymax is None:
        ymax = max(all_v) * (1.5 if log_y else 1.18)
    if log_y and ymin <= 0:
        ymin = 1.0

    def sy(v):
        if log_y:
            lv = math.log10(max(v, ymin))
            t = (lv - math.log10(ymin)) / max(1e-9, math.log10(ymax) - math.log10(ymin))
        else:
            t = (v - ymin) / max(1e-9, ymax - ymin)
        return gy + gh - max(0.0, min(1.0, t)) * gh

    cv.add(f'<rect x="{gx:.1f}" y="{gy:.1f}" width="{gw:.1f}" height="{gh:.1f}" fill="#fafafa" stroke="#ccc"/>')
    cv.add(f'<text class="ptitle" x="{gx+gw/2:.1f}" y="{y0+15:.1f}" text-anchor="middle">{esc(title)}</text>')

    ny = 4
    for i in range(ny + 1):
        yv = (ymin * ((ymax / ymin) ** (i / ny))) if log_y else (ymin + (ymax - ymin) * i / ny)
        py = sy(yv)
        cv.add(f'<line x1="{gx:.1f}" y1="{py:.1f}" x2="{gx+gw:.1f}" y2="{py:.1f}" stroke="#e5e5e5" stroke-width="0.8"/>')
        lbl = f"{yv:.3g}" if yv < 10 else f"{yv:.0f}"
        cv.add(f'<text class="tick" x="{gx-5:.1f}" y="{py+3:.1f}" text-anchor="end">{lbl}</text>')
    cv.add(f'<text class="axis" x="{x0+13:.1f}" y="{gy+gh/2:.1f}" text-anchor="middle" transform="rotate(-90 {x0+13:.1f},{gy+gh/2:.1f})">{esc(ylabel)}</text>')

    ng = len(groups)
    ns = len(series_names)
    slot_w = gw / max(1, ng)
    bar_w = max(2.0, (slot_w * 0.78) / max(1, ns))
    y_base = sy(max(ymin, 0.0) if not log_y else ymin)

    for gi, g in enumerate(groups):
        gx_c = gx + gi * slot_w + slot_w * 0.11
        for si, s in enumerate(series_names):
            v = values.get((g, s))
            if v is None or (log_y and v <= 0):
                continue
            bx = gx_c + si * bar_w
            by = sy(min(ymax, max(ymin, v)))
            bh = max(0.5, abs(y_base - by))
            top = min(y_base, by)
            cv.add(f'<rect x="{bx:.1f}" y="{top:.1f}" width="{bar_w-0.6:.1f}" height="{bh:.1f}" fill="{PALETTE[si % len(PALETTE)]}" opacity="0.88"/>')
        tx = gx + (gi + 0.5) * slot_w
        if rotate_x:
            cv.add(f'<text class="tick" x="{tx:.1f}" y="{gy+gh+10:.1f}" text-anchor="end" transform="rotate(-35 {tx:.1f},{gy+gh+10:.1f})">{esc(g)}</text>')
        else:
            cv.add(f'<text class="tick" x="{tx:.1f}" y="{gy+gh+13:.1f}" text-anchor="middle">{esc(g)}</text>')

    if show_legend:
        lx = gx + 6
        ly = gy + 11
        for si, s in enumerate(series_names):
            col = PALETTE[si % len(PALETTE)]
            row = si // 4
            ci = si % 4
            xx = lx + ci * (gw / min(4, max(1, ns)))
            yy = ly + row * 12
            cv.add(f'<rect x="{xx:.1f}" y="{yy-7:.1f}" width="8" height="8" fill="{col}"/>')
            cv.add(f'<text class="leg" x="{xx+11:.1f}" y="{yy:.1f}">{esc(s)}</text>')


# =========================================================================
# 1 & 2. DeFT + ReD Figures
# =========================================================================
def plot_deft_red():
    syn = read_csv(os.path.join(REPO_ROOT, "results/red/synthetic_sweeps.csv"))
    vc = read_csv(os.path.join(REPO_ROOT, "results/red/vc_utilization.csv"))
    reach = read_csv(os.path.join(REPO_ROOT, "results/red/vl_reachability.csv"))
    flt = read_csv(os.path.join(REPO_ROOT, "results/red/fault_latency_sweeps.csv"))
    ham = read_csv(os.path.join(REPO_ROOT, "results/red/fig16_hamiltonian_updates.csv"))
    par = read_csv(os.path.join(REPO_ROOT, "results/red/parsec_proxy.csv"))
    eng = read_csv(os.path.join(REPO_ROOT, "results/red/fig17_energy.csv"))

    # A. DeFT Fig. 4 + ReD Figs. 9 & 10 (6 panels + Noxim ablation)
    if syn:
        cv = SVGCanvas(1140, 620, "DeFT (Fig. 4) & ReD (Figs. 9-10): Synthetic Traffic & Scalability + Noxim-like Ablation")
        panels = [
            ("4chip_bs", "uniform", 4, "4 Chiplets: Uniform (BookSim 2-stg)"),
            ("4chip_bs", "localized", 4, "4 Chiplets: Localized 40%"),
            ("4chip_bs", "hotspot", 4, "4 Chiplets: Hotspot 3x10%"),
            ("4chip_noxim", "uniform", 4, "Noxim-like Ablation (buf=2, wftc=1)"),
            ("scale", "uniform", 6, "Scalability: 6 Chiplets (96 cores)"),
            ("scale", "uniform", 8, "Scalability: 8 Chiplets (128 cores)"),
            ("scale", "uniform", 12, "Scalability: 12 Chiplets (192 cores)"),
        ]
        # Draw 6 main panels (3x2) in red_figs9_10_synthetic_scale.svg
        main_panels = [panels[0], panels[1], panels[2], panels[4], panels[5], panels[6]]
        scheme_style = [
            ("ReD_DeFT", PALETTE[0], False),
            ("MTR_1VC",  PALETTE[1], False),
            ("MTR_2VC",  PALETTE[1], True),
            ("RC_2VC",   PALETTE[2], False),
            ("Duato_4VC",PALETTE[3], True),
        ]
        for idx, (suite, traf, C, title) in enumerate(main_panels):
            col, row = idx % 3, idx // 3
            series = []
            for sc, color, dash in scheme_style:
                pts = [(float(r["pir"]), float(r["lat"])) for r in syn
                       if r["suite"] == suite and r["traffic"] == traf and int(r["chiplets"]) == C
                       and r["scheme"] == sc and r["ok"] == "1"]
                if pts:
                    series.append((sc, color, dash, pts))
            draw_line_panel(cv, 10 + col * 375, 36 + row * 285, 365, 275,
                            title, "Packet Injection Rate", "Avg Latency (cycles)", series,
                            ymin=20, ymax=150, show_legend=(idx == 0))
        cv.save(os.path.join(REPO_ROOT, "results/red/red_figs9_10_synthetic_scale.svg"))

        # DeFT Fig. 4 (2x2: 4C Uniform, Localized, Hotspot, 6C Uniform + Noxim ablation as 5th/6th)
        cv2 = SVGCanvas(1140, 340, "DeFT Fig. 4 & BookSim vs Noxim Microarchitecture Calibration")
        for idx, (suite, traf, C, title) in enumerate([panels[0], panels[1], panels[2], panels[3]]):
            series = []
            for sc, color, dash in scheme_style[:4]:
                pts = [(float(r["pir"]), float(r["lat"])) for r in syn
                       if r["suite"] == suite and r["traffic"] == traf and int(r["chiplets"]) == C
                       and r["scheme"] == sc and r["ok"] == "1"]
                if pts:
                    series.append((sc, color, dash, pts))
            draw_line_panel(cv2, 10 + idx * 280, 36, 275, 290,
                            title, "PIR", "Latency (cyc)", series, ymin=20, ymax=150, show_legend=(idx == 0))
        cv2.save(os.path.join(REPO_ROOT, "results/deft/deft_fig4_synthetic.svg"))

    # B. DeFT Fig. 5 & ReD Fig. 11: VC Utilization
    if vc:
        cv = SVGCanvas(960, 320, "DeFT Fig. 5 & ReD Fig. 11: Per-Component VC1 vs VC2 Utilization (%)")
        for idx, traf in enumerate(["Uniform", "Localized", "Hotspot"]):
            comps = ["Interposer", "Chiplet-1", "Chiplet-2", "Chiplet-3", "Chiplet-4"]
            vals = {}
            for r in vc:
                if r["traffic"] == traf:
                    vals[(r["component"], "VC1 (VN.0)")] = float(r["vc1_pct"])
                    vals[(r["component"], "VC2 (VN.1)")] = float(r["vc2_pct"])
            draw_grouped_bars(cv, 10 + idx * 315, 34, 305, 275, f"{traf} Traffic", "Utilization (%)",
                              comps, ["VC1 (VN.0)", "VC2 (VN.1)"], vals, ymin=0, ymax=75, show_legend=(idx == 0), rotate_x=True)
        cv.save(os.path.join(REPO_ROOT, "results/red/red_fig11_vc_util.svg"))
        cv.save(os.path.join(REPO_ROOT, "results/deft/deft_fig5_vc_util.svg"))

    # C. DeFT Fig. 7 & ReD Figs. 13-14: VL Reachability
    if reach:
        cv = SVGCanvas(1140, 340, "DeFT Fig. 7 & ReD Figs. 13-14: Combinatorial VL-Fault Reachability (%)")
        for idx, (C, title) in enumerate([(4, "4 Chiplets (32 VLs)"), (6, "6 Chiplets (48 VLs)"), (12, "12 Chiplets (96 VLs)")]):
            sub = [r for r in reach if int(r["chiplets"]) == C]
            groups = [f"{r['faulty_vls']}({float(r['fault_rate_pct']):.1f}%)" for r in sub]
            snames = ["ReD/DeFT", "MTR-Avg", "MTR-Wrst", "RC-Avg", "RC-Wrst"]
            vals = {}
            for g, r in zip(groups, sub):
                vals[(g, "ReD/DeFT")] = float(r["red_avg"])
                vals[(g, "MTR-Avg")] = float(r["mtr_avg"])
                vals[(g, "MTR-Wrst")] = float(r["mtr_worst"])
                vals[(g, "RC-Avg")] = float(r["rc_avg"])
                vals[(g, "RC-Wrst")] = float(r["rc_worst"])
            draw_grouped_bars(cv, 10 + idx * 375, 34, 365, 295, title, "Reachability (%)",
                              groups, snames, vals, ymin=25, ymax=105, show_legend=(idx == 0), rotate_x=True)
        cv.save(os.path.join(REPO_ROOT, "results/red/red_figs13_14_reachability.svg"))
        cv.save(os.path.join(REPO_ROOT, "results/deft/deft_fig7_reachability.svg"))

    # D. DeFT Fig. 8 & ReD Fig. 15 (a-d): Fault-Injected Latency
    if flt:
        cv = SVGCanvas(1000, 620, "DeFT Fig. 8 & ReD Fig. 15 (a-d): Latency Under VL, Chiplet-HL, Interposer-HL & Combined Faults")
        pdefs = [
            ("vl_faults", "(a) VL Faults (12.5% & 25%): ReD vs Dis vs Ran",
             [("ReD_faultfree", PALETTE[0], False), ("ReD_DeFT_4f", PALETTE[2], False),
              ("ReD_Dis_4f", PALETTE[3], True), ("ReD_DeFT_8f", PALETTE[1], False),
              ("ReD_Dis_8f", PALETTE[4], True), ("DeFT_Ran_8f", PALETTE[5], True)]),
            ("chiplet_hl", "(b) Chiplet HL Faults (4 & 8 Faults)",
             [("ReD_XY_0f", PALETTE[0], False), ("ReD_Adapt_0f", PALETTE[2], True),
              ("ReD_Adapt_4f", PALETTE[3], False), ("ReD_Adapt_8f", PALETTE[1], False)]),
            ("interposer_hl", "(c) Interposer HL Faults (4 Faults)",
             [("ReD_XY_0f", PALETTE[0], False), ("ReD_Adapt_0f", PALETTE[2], True),
              ("ReD_Adapt_4f", PALETTE[1], False)]),
            ("combined", "(d) Combined Faults (VL + Chiplet HL + Interposer HL)",
             [("ReD_XY_0f", PALETTE[0], False), ("ReD_Adapt_0f", PALETTE[2], True),
              ("ReD_Adapt_4f", PALETTE[3], False), ("ReD_Adapt_8f", PALETTE[1], False)]),
        ]
        for idx, (pname, title, styles) in enumerate(pdefs):
            col, row = idx % 2, idx // 2
            series = []
            for cname, color, dash in styles:
                pts = [(float(r["pir"]), float(r["lat"])) for r in flt
                       if r["panel"] == pname and r["curve"] == cname and r["ok"] == "1"]
                if pts:
                    series.append((cname, color, dash, pts))
            draw_line_panel(cv, 15 + col * 490, 36 + row * 285, 475, 275,
                            title, "Packet Injection Rate", "Avg Latency (cycles)", series,
                            ymin=25, ymax=150, show_legend=True)
        cv.save(os.path.join(REPO_ROOT, "results/red/red_fig15_all_faults.svg"))
        cv.save(os.path.join(REPO_ROOT, "results/deft/deft_fig8_vl_fault_latency.svg"))

    # E. ReD Fig. 16: Hamiltonian Updates
    if ham:
        cv = SVGCanvas(860, 340, "ReD Fig. 16: Updated Routers (%) Under 1-8 Faulty HLs (Hamiltonian vs _F vs _2F)")
        for idx, dom in enumerate(["chiplet", "interposer"]):
            sub = [r for r in ham if r["domain"] == dom]
            groups = [r["faulty_hls"] for r in sub]
            vals = {}
            for r in sub:
                g = r["faulty_hls"]
                vals[(g, "Hamiltonian")] = float(r["hamiltonian_pct"])
                vals[(g, "Hamiltonian_F")] = float(r["hamiltonian_f_pct"])
                vals[(g, "Hamiltonian_2F")] = float(r["hamiltonian_2f_pct"])
            draw_grouped_bars(cv, 15 + idx * 420, 34, 410, 290, f"({chr(97+idx)}) {dom.title()}", "Updated Routers (%)",
                              groups, ["Hamiltonian", "Hamiltonian_F", "Hamiltonian_2F"], vals, ymin=20, ymax=105, show_legend=(idx == 0))
        cv.save(os.path.join(REPO_ROOT, "results/red/red_fig16_hamiltonian.svg"))

    # F. DeFT Fig. 6 & ReD Fig. 12 (PARSEC proxy) + ReD Fig. 17 (Energy)
    if par:
        cv = SVGCanvas(980, 340, "DeFT Fig. 6 & ReD Fig. 12 (BookSim Workload Proxy): Latency Improvement (%)")
        for idx, mode in enumerate(["single", "dual"]):
            sub = [r for r in par if r["mode"] == mode]
            groups = [r["app"] for r in sub]
            vals = {}
            for r in sub:
                g = r["app"]
                if r["imp_vs_mtr1_pct"]: vals[(g, "vs MTR(1VC)")] = float(r["imp_vs_mtr1_pct"])
                if r["imp_vs_mtr2_pct"]: vals[(g, "vs MTR(2VC)")] = float(r["imp_vs_mtr2_pct"])
                if r["imp_vs_rc_pct"]:   vals[(g, "vs RC(2VC)")]  = float(r["imp_vs_rc_pct"])
            draw_grouped_bars(cv, 10 + idx * 485, 34, 475, 295, f"{mode.title()}-App Proxy", "Latency Improvement (%)",
                              groups, ["vs MTR(1VC)", "vs MTR(2VC)", "vs RC(2VC)"], vals, ymin=-5, ymax=48, show_legend=(idx == 0), rotate_x=True)
        cv.save(os.path.join(REPO_ROOT, "results/red/red_fig12_parsec_proxy.svg"))
        cv.save(os.path.join(REPO_ROOT, "results/deft/deft_fig6_parsec_proxy.svg"))

    if eng:
        cv = SVGCanvas(660, 320, "ReD Fig. 17: Normalized Energy (Table III Power x BookSim Activity)")
        groups = [f"{r['scenario']}:{r['scheme']}" for r in eng]
        vals = {(f"{r['scenario']}:{r['scheme']}", "Norm. Energy"): float(r["norm_energy"]) for r in eng if r["norm_energy"]}
        draw_grouped_bars(cv, 15, 34, 630, 275, "Normalized to Fault-Free MTR (Uniform PIR=0.010)", "Normalized Energy",
                          groups, ["Norm. Energy"], vals, ymin=0, ymax=1.25, show_legend=False, rotate_x=True)
        cv.save(os.path.join(REPO_ROOT, "results/red/red_fig17_energy.svg"))


# =========================================================================
# 3. ScaDA-Rou Figures (TCAS-II 2026)
# =========================================================================
def plot_scada():
    sw = read_csv(os.path.join(REPO_ROOT, "results/scada_rou/scada_latency_sweeps.csv"))
    tp = read_csv(os.path.join(REPO_ROOT, "results/scada_rou/scada_throughput_summary.csv"))
    pr = read_csv(os.path.join(REPO_ROOT, "results/scada_rou/scada_fig7_parsec_proxy.csv"))
    traffics = ["uniform", "hotspot", "reverse", "transpose", "rotation"]

    if sw:
        # Fig. 3: Chiplet scales 4x4x4(4x4, 6x6, 8x8)
        for fig_name, title, scales in [
            ("scada_fig3_chiplet_scales.svg", "ScaDA-Rou Fig. 3: Latency vs Packet Interval Across Chiplet Scales",
             ["4x4x4(4x4)", "4x4x4(6x6)", "4x4x4(8x8)"]),
            ("scada_fig4_system_scales.svg", "ScaDA-Rou Fig. 4: Latency vs Packet Interval Across System Scales",
             ["4x4x4(4x4)", "6x6x6(4x4)", "8x8x8(4x4)"]),
        ]:
            cv = SVGCanvas(1220, 560, title)
            for idx, mode in enumerate(traffics):
                col, row = idx % 3, idx // 3
                series = []
                for si, sc in enumerate(scales):
                    for scheme, dash in [("ScaDA-Rou", False), ("DoR", True)]:
                        pts = [(float(r["interval_1e7s"]), float(r["lat_us"])) for r in sw
                               if r["scale"] == sc and r["traffic"] == mode and r["scheme"] == scheme and r["ok"] == "1"]
                        if pts:
                            series.append((f"{scheme} {sc}", PALETTE[si], dash, pts))
                draw_line_panel(cv, 10 + col * 400, 34 + row * 260, 390, 250,
                                f"({chr(97+idx)}) {mode}", "Packet Interval (1e-7 s, high->low)", "Latency (us)",
                                series, ymin=0.0, ymax=0.18, invert_x=True, show_legend=(idx == 0))
            cv.save(os.path.join(REPO_ROOT, "results/scada_rou", fig_name))

    if tp:
        cv = SVGCanvas(1100, 360, "ScaDA-Rou Figs. 5 & 6: Saturation Throughput (Gb/s) Across Chiplet & System Scales")
        for idx, (title, scales) in enumerate([
            ("Fig. 5: Chiplet Scales 4x4x4(4x4..8x8)", ["4x4x4(8x8)", "4x4x4(6x6)", "4x4x4(4x4)"]),
            ("Fig. 6: System Scales (8x8x8..4x4x4)(4x4)", ["8x8x8(4x4)", "6x6x6(4x4)", "4x4x4(4x4)"]),
        ]):
            groups = []
            vals = {}
            for sc in scales:
                short_sc = sc.replace("4x4x4", "4c").replace("6x6x6", "6c").replace("8x8x8", "8c")
                for mode in traffics:
                    g = f"{short_sc}:{mode[:3]}"
                    groups.append(g)
                    for r in tp:
                        if r["scale"] == sc and r["traffic"] == mode:
                            vals[(g, "ScaDA-Rou")] = float(r["scada_tp_gbps"])
                            vals[(g, "DoR")] = float(r["dor_tp_gbps"])
            draw_grouped_bars(cv, 10 + idx * 545, 34, 535, 315, title, "Throughput (Gb/s)",
                              groups, ["ScaDA-Rou", "DoR"], vals, ymin=0, show_legend=(idx == 0), rotate_x=True)
        cv.save(os.path.join(REPO_ROOT, "results/scada_rou/scada_figs5_6_throughput.svg"))

    if pr:
        cv = SVGCanvas(760, 330, "ScaDA-Rou Fig. 7 (BookSim Workload Proxy): Latency (us) Across 10 PARSEC Proxies")
        groups = [r["trace_proxy"] for r in pr]
        vals = {}
        for r in pr:
            if r["scada_lat_us"]: vals[(r["trace_proxy"], "ScaDA-Rou")] = float(r["scada_lat_us"])
            if r["dor_lat_us"]:   vals[(r["trace_proxy"], "DoR")] = float(r["dor_lat_us"])
        draw_grouped_bars(cv, 15, 34, 730, 285, "4x4x4(4x4) Real-Application Proxy Latency", "Latency (us)",
                          groups, ["ScaDA-Rou", "DoR"], vals, ymin=0, show_legend=True, rotate_x=True)
        cv.save(os.path.join(REPO_ROOT, "results/scada_rou/scada_fig7_parsec_proxy.svg"))


# =========================================================================
# 4. Pitstop Figures (HPCA 2021)
# =========================================================================
def plot_pitstop():
    f10 = read_csv(os.path.join(REPO_ROOT, "results/pitstop/fig10_synthetic.csv"))
    f14 = read_csv(os.path.join(REPO_ROOT, "results/pitstop/fig14_shared_ni.csv"))
    f18 = read_csv(os.path.join(REPO_ROOT, "results/pitstop/fig18_high_deadlock.csv"))
    f6c = read_csv(os.path.join(REPO_ROOT, "results/pitstop/figs11_17_6class_proxy.csv"))

    if f10:
        cv = SVGCanvas(980, 600, "Pitstop Fig. 10 (a-d): 8x8 Mesh Synthetic Traffic (2 VCs, VCT, Bimodal 1 & 4 Flits)")
        pinfo = [
            ("a_uniform_0f_1c",   "(a) Uniform (0 Faults, 1-cyc)"),
            ("b_transpose_0f_1c", "(b) Transpose (0 Faults, 1-cyc)"),
            ("c_shuffle_0f_1c",   "(c) Shuffle (0 Faults, 1-cyc)"),
            ("d_uniform_12f_3c",  "(d) Uniform (12 Faults, 3-cyc)"),
        ]
        sstyle = [
            ("EscapeVC", PALETTE[0], True),
            ("SWAP",     PALETTE[1], False),
            ("SPIN",     PALETTE[2], True),
            ("DRAIN",    PALETTE[3], False),
            ("Pitstop",  PALETTE[4], False),
        ]
        for idx, (pk, title) in enumerate(pinfo):
            col, row = idx % 2, idx // 2
            series = []
            for sc, color, dash in sstyle:
                pts = [(float(r["pir"]), float(r["lat"])) for r in f10
                       if r["panel"] == pk and r["scheme"] == sc and r["ok"] == "1"]
                if pts:
                    series.append((sc, color, dash, pts))
            draw_line_panel(cv, 15 + col * 480, 34 + row * 280, 465, 270,
                            title, "Injection Rate (pkt/node/cyc)", "Avg Packet Latency (cycles)",
                            series, ymin=0, ymax=120, show_legend=(idx == 0))
        cv.save(os.path.join(REPO_ROOT, "results/pitstop/pitstop_fig10_synthetic.svg"))

    if f14:
        cv = SVGCanvas(860, 340, "Pitstop Fig. 14: Shared NI Injection/Ejection Buffer (NoC=1 VC, NIC VC=2..8)")
        for idx, (pk, title) in enumerate([("a_uniform", "(a) Uniform"), ("b_hotspot", "(b) Hotspot (64->1)")]):
            series = []
            for si, nvc in enumerate([2, 4, 6, 8]):
                pts = [(float(r["pir"]), float(r["lat"])) for r in f14
                       if r["panel"] == pk and int(r["nic_vcs"]) == nvc and r["ok"] == "1"]
                if pts:
                    series.append((f"VC={nvc} (Shared={nvc-2})", PALETTE[si], si % 2 == 1, pts))
            draw_line_panel(cv, 15 + idx * 420, 34, 410, 290, title, "Injection Rate", "Avg Latency (cycles)",
                            series, ymin=0, ymax=120, show_legend=True)
        cv.save(os.path.join(REPO_ROOT, "results/pitstop/pitstop_fig14_shared_ni.svg"))

    if f18:
        cv = SVGCanvas(620, 340, "Pitstop Fig. 18: High Deadlock-Rate Sensitivity (1 VC, CW Cycle, Bit-Complement)")
        series = []
        for si, sc in enumerate(["West-first", "SPIN", "SWAP", "DRAIN", "Pitstop"]):
            pts = [(float(r["pir"]), float(r["lat"])) for r in f18 if r["scheme"] == sc and r["ok"] == "1"]
            if pts:
                series.append((sc, PALETTE[si], si in (1, 3), pts))
        draw_line_panel(cv, 20, 34, 580, 290, "8x8 Mesh, 1 VC, Forced CW Turn Cycle",
                        "Injection Rate (pkt/node/cyc)", "Avg Packet Latency (cycles)",
                        series, ymin=0, ymax=120, show_legend=True)
        cv.save(os.path.join(REPO_ROOT, "results/pitstop/pitstop_fig18_high_deadlock.svg"))

    if f6c:
        benches = []
        for r in f6c:
            if r["benchmark"] not in benches:
                benches.append(r["benchmark"])
        # Figs. 11(a,b) & 13: Normalized Latency across 6-class proxy
        cv = SVGCanvas(1160, 360, "Pitstop Figs. 11 & 13 (6-Class Coherence Proxy, 4x4 Mesh): Normalized Latency vs Escape(6,2)")
        for idx, (sc_k, title, cfgs) in enumerate([
            ("F0_1c", "Fig. 11(a): 0 Faults, 1-cyc", ["Escape_6_2", "SWAP_6_2", "SPIN_6_2", "DRAIN_6_2", "Pitstop_0_2", "Pitstop_0_3", "Pitstop_0_4", "Pitstop_0_5"]),
            ("F8_1c", "Fig. 11(b): 8 Faults, 1-cyc", ["Escape_6_2", "SWAP_6_2", "SPIN_6_2", "DRAIN_6_2", "Pitstop_0_2", "Pitstop_0_3", "Pitstop_0_4", "Pitstop_0_5"]),
            ("F8_3c", "Fig. 13: 8 Faults, 3-cyc",    ["Escape_6_2", "SWAP_6_2", "SPIN_6_2", "DRAIN_6_2", "Pitstop_0_5"]),
        ]):
            vals = {}
            for r in f6c:
                if r["scenario"] == sc_k and r["config"] in cfgs and r["norm_lat"]:
                    vals[(r["benchmark"], r["config"])] = float(r["norm_lat"])
            # Add AVG group
            for c in cfgs:
                xs = [vals[(b, c)] for b in benches if (b, c) in vals]
                if xs:
                    vals[("AVG", c)] = sum(xs) / len(xs)
            draw_grouped_bars(cv, 10 + idx * 380, 34, 370, 315, title, "Norm. Latency",
                              benches + ["AVG"], cfgs, vals, ymin=0, ymax=1.4, show_legend=(idx == 0), rotate_x=True)
        cv.save(os.path.join(REPO_ROOT, "results/pitstop/pitstop_figs11_13_6class.svg"))

        # Fig. 12: Golden Packet Fraction (%)
        cvg = SVGCanvas(760, 330, "Pitstop Fig. 12 (6-Class Proxy): Fraction of Golden Packets (%)")
        g_series = ["VC=2,F=0", "VC=2,F=8", "VC=5,F=0", "VC=5,F=8"]
        gvals = {}
        for r in f6c:
            key = None
            if r["scenario"] == "F0_1c" and r["config"] == "Pitstop_0_2": key = "VC=2,F=0"
            elif r["scenario"] == "F8_1c" and r["config"] == "Pitstop_0_2": key = "VC=2,F=8"
            elif r["scenario"] == "F0_1c" and r["config"] == "Pitstop_0_5": key = "VC=5,F=0"
            elif r["scenario"] == "F8_1c" and r["config"] == "Pitstop_0_5": key = "VC=5,F=8"
            if key and r["ok"] == "1":
                gvals[(r["benchmark"], key)] = float(r["golden_pct"])
        for k in g_series:
            xs = [gvals[(b, k)] for b in benches if (b, k) in gvals]
            if xs: gvals[("AVG", k)] = sum(xs) / len(xs)
        draw_grouped_bars(cvg, 15, 34, 730, 285, "Fraction of Golden Packets Across 4x4 6-Class Profiles",
                          "Golden Packets (%)", benches + ["AVG"], g_series, gvals, ymin=0, show_legend=True, rotate_x=True)
        cvg.save(os.path.join(REPO_ROOT, "results/pitstop/pitstop_fig12_golden_pct.svg"))

        # Figs. 16 & 17: Normalized Static Energy + 99th-Percentile Tail Latency (log scale)
        cve = SVGCanvas(1040, 350, "Pitstop Figs. 16 & 17 (6-Class Proxy): Static Energy & 99th-Percentile Tail Latency")
        e_cfgs = ["Escape_6_2", "SWAP_6_2", "SPIN_6_2", "DRAIN_6_2", "Pitstop_0_2"]
        evals = {}
        for r in f6c:
            if r["scenario"] == "F0_1c" and r["config"] in e_cfgs and r["norm_static_energy"]:
                evals[(r["benchmark"], r["config"])] = float(r["norm_static_energy"])
        for c in e_cfgs:
            xs = [evals[(b, c)] for b in benches if (b, c) in evals]
            if xs: evals[("AVG", c)] = sum(xs) / len(xs)
        draw_grouped_bars(cve, 10, 34, 505, 305, "Fig. 16: Normalized Static Energy (F=0, 1-cyc)", "Norm. Static Energy",
                          benches + ["AVG"], e_cfgs, evals, ymin=0, ymax=1.35, show_legend=True, rotate_x=True)

        t_cfgs = ["SWAP_6_2", "SPIN_6_2", "DRAIN_6_2", "Pitstop_0_2", "Pitstop_0_3"]
        tvals = {}
        for r in f6c:
            if r["scenario"] == "F8_1c" and r["config"] in t_cfgs and r["p99"]:
                tvals[(r["benchmark"], r["config"])] = float(r["p99"])
        for c in t_cfgs:
            xs = [tvals[(b, c)] for b in benches if (b, c) in tvals]
            if xs: tvals[("AVG", c)] = sum(xs) / len(xs)
        draw_grouped_bars(cve, 525, 34, 505, 305, "Fig. 17: 99th-Percentile Tail Latency (F=8, Log Scale)", "p99 Latency (cycles)",
                          benches + ["AVG"], t_cfgs, tvals, ymin=10, ymax=5000, log_y=True, show_legend=True, rotate_x=True)
        cve.save(os.path.join(REPO_ROOT, "results/pitstop/pitstop_figs16_17_energy_tail.svg"))


def main():
    plot_deft_red()
    plot_scada()
    plot_pitstop()
    print("All Day 2 SVGs generated cleanly!")


if __name__ == "__main__":
    main()
