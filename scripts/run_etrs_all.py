#!/usr/bin/env python3
"""Plot ETRS (Cao et al., J. Supercomputing 2024) Figs. 14-20 from etrs_results.csv
AND run BookSim 2.0 end-to-end validation of the 4x4 chiplet solutions produced
by Sym, ETRS, and FTRA at r = 0.3, 0.5, 0.7!
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

from run_mtr_complete import (
    TMP_DIR as MTR_TMP,
    build_chiplet_system_topo,
    build_local_routing_table_generic,
    render_svg_grid,
    run_sweep_parallel,
)

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "results" / "etrs"
CFG_DIR = OUT_DIR / "configs"


def load_etrs_csv(path: Path) -> list[dict]:
    rows = []
    with path.open() as f:
        for r in csv.DictReader(f):
            r["k"] = int(r["k"])
            r["m"] = int(r["m"])
            r["r"] = float(r["r"])
            r["ad_over_ar"] = float(r["ad_over_ar"])
            r["min_ad"] = float(r["min_ad"])
            r["max_ar"] = float(r["max_ar"])
            r["evals"] = int(r["evals"])
            r["raw_combos"] = int(r["raw_combos"])
            r["cpp_sec"] = float(r["cpp_sec"])
            r["py_est_sec"] = float(r["py_est_sec"])
            rows.append(r)
    return rows


def render_bars_figs17_19(rows: list[dict], svg_path: Path):
    """6-panel grouped bar chart reproducing ETRS Figs. 17(a,b), 18(a,b), 19(a,b)."""
    panels = [
        (3, "ad_over_ar", "Fig. 17(a): AD/AR (3x3 chiplet)", 4.5),
        (4, "ad_over_ar", "Fig. 17(b): AD/AR (4x4 chiplet)", 5.5),
        (3, "min_ad",     "Fig. 18(a): AD (3x3 chiplet)",    2.5),
        (4, "min_ad",     "Fig. 18(b): AD (4x4 chiplet)",    3.0),
        (3, "max_ar",     "Fig. 19(a): AR (3x3 chiplet)",    1.0),
        (4, "max_ar",     "Fig. 19(b): AR (4x4 chiplet)",    1.0),
    ]
    algos = [("Sym", "#e67e22"), ("FTRA", "#2ecc71"), ("ETRS", "#7f8c8d")]
    r_vals = [0.3, 0.4, 0.5, 0.6, 0.7]

    cols, rows_n = 2, 3
    pw, ph = 460, 270
    ml, mr, mt, mb = 54, 20, 40, 44
    plot_w, plot_h = pw - ml - mr, ph - mt - mb
    W, H = cols * pw, rows_n * ph + 44

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" style="background:#fff;font-family:sans-serif">',
        f'<text x="{W/2:.1f}" y="24" text-anchor="middle" font-size="15.5" font-weight="bold" fill="#111">ETRS (J. Supercomputing 2024) Reproduction: Figs. 17, 18, and 19 (3x3 &amp; 4x4)</text>',
    ]

    for idx, (k, metric, title, y_max) in enumerate(panels):
        c_idx, r_idx = idx % cols, idx // cols
        ox = c_idx * pw + ml
        oy = 38 + r_idx * ph + mt

        out.append(f'<text x="{ox+plot_w/2:.1f}" y="{oy-12}" text-anchor="middle" font-size="12" font-weight="bold" fill="#222">{title}</text>')
        out.append(f'<rect x="{ox}" y="{oy}" width="{plot_w}" height="{plot_h}" fill="#fafafa" stroke="#ccc"/>')

        for i in range(5):
            yv = y_max * i / 4
            yy = oy + plot_h - (yv / y_max) * plot_h
            out.append(f'<line x1="{ox}" y1="{yy:.1f}" x2="{ox+plot_w}" y2="{yy:.1f}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
            out.append(f'<text x="{ox-6}" y="{yy+3.5:.1f}" text-anchor="end" font-size="9.5" fill="#555">{yv:.2f}</text>')

        gw = plot_w / len(r_vals)
        bw = gw * 0.24
        for ri, rv in enumerate(r_vals):
            gx = ox + ri * gw + gw * 0.14
            out.append(f'<text x="{ox + (ri+0.5)*gw:.1f}" y="{oy+plot_h+15}" text-anchor="middle" font-size="10" fill="#333">r={rv:.1f}</text>')
            for ai, (aname, col) in enumerate(algos):
                match = [x for x in rows if x["k"] == k and abs(x["r"] - rv) < 1e-6 and x["algo"] == aname]
                if not match:
                    continue
                val = match[0][metric]
                if val > 1e6:
                    continue
                bh = min(val / y_max, 1.0) * plot_h
                bx = gx + ai * (bw + 2)
                by = oy + plot_h - bh
                out.append(f'<rect x="{bx:.1f}" y="{by:.1f}" width="{bw:.1f}" height="{bh:.1f}" fill="{col}" stroke="#333" stroke-width="0.6"/>')

        # Legend top-right
        for ai, (aname, col) in enumerate(algos):
            lx = ox + plot_w - 165 + ai * 55
            ly = oy + 8
            out.append(f'<rect x="{lx}" y="{ly}" width="10" height="10" fill="{col}" stroke="#333" stroke-width="0.5"/>')
            out.append(f'<text x="{lx+13}" y="{ly+8.5}" font-size="9.5" fill="#222">{aname}</text>')

    out.append("</svg>")
    svg_path.write_text("\n".join(out))
    print(f"Saved ETRS Figs. 17-19 SVG: {svg_path}")


def render_runtime_fig20(rows: list[dict], svg_path: Path):
    """2-panel log-scale Runtime plot reproducing ETRS Fig. 20(a,b)."""
    algos = [("BF", "#111111"), ("Sym", "#d62728"), ("FTRA", "#2ca02c"), ("ETRS", "#1f77b4")]
    r_vals = [0.3, 0.4, 0.5, 0.6, 0.7]
    W, H = 900, 340
    pw, ph = 450, 290
    ml, mr, mt, mb = 64, 24, 42, 48
    plot_w, plot_h = pw - ml - mr, ph - mt - mb

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" style="background:#fff;font-family:sans-serif">',
        f'<text x="{W/2:.1f}" y="24" text-anchor="middle" font-size="15" font-weight="bold" fill="#111">ETRS (J. Supercomputing 2024) Fig. 20: Search Runtime (Log Scale, Python-Calibrated)</text>',
    ]

    for idx, (k, title, emin, emax) in enumerate([
        (3, "Fig. 20(a): Runtime under 3x3 chiplet", -1, 3),
        (4, "Fig. 20(b): Runtime under 4x4 chiplet", 1, 8),
    ]):
        ox = idx * pw + ml
        oy = 40 + mt

        def sx(i): return ox + (i / (len(r_vals) - 1)) * plot_w
        def sy(val):
            e = math.log10(max(val, 10 ** emin))
            e = min(max(e, emin), emax)
            return oy + plot_h - ((e - emin) / (emax - emin)) * plot_h

        out.append(f'<text x="{ox+plot_w/2:.1f}" y="{oy-12}" text-anchor="middle" font-size="12" font-weight="bold" fill="#222">{title}</text>')
        out.append(f'<rect x="{ox}" y="{oy}" width="{plot_w}" height="{plot_h}" fill="#fafafa" stroke="#ccc"/>')

        for e in range(emin, emax + 1):
            yy = sy(10 ** e)
            out.append(f'<line x1="{ox}" y1="{yy:.1f}" x2="{ox+plot_w}" y2="{yy:.1f}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
            out.append(f'<text x="{ox-6}" y="{yy+3.5:.1f}" text-anchor="end" font-size="9.5" fill="#555">10^{e}</text>')
        for i, rv in enumerate(r_vals):
            xx = sx(i)
            out.append(f'<line x1="{xx:.1f}" y1="{oy}" x2="{xx:.1f}" y2="{oy+plot_h}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
            out.append(f'<text x="{xx:.1f}" y="{oy+plot_h+15}" text-anchor="middle" font-size="10" fill="#333">{rv:.1f}</text>')
        out.append(f'<text x="{ox+plot_w/2:.1f}" y="{oy+plot_h+33}" text-anchor="middle" font-size="10.5" fill="#333">Search Depth Index r</text>')
        if idx == 0:
            out.append(f'<text x="16" y="{oy+plot_h/2:.1f}" text-anchor="middle" font-size="10.5" fill="#333" transform="rotate(-90 16 {oy+plot_h/2:.1f})">Runtime (s, log10)</text>')

        for ai, (aname, col) in enumerate(algos):
            pts = []
            for i, rv in enumerate(r_vals):
                m = [x for x in rows if x["k"] == k and abs(x["r"] - rv) < 1e-6 and x["algo"] == aname]
                if m:
                    pts.append((sx(i), sy(m[0]["py_est_sec"])))
            if pts:
                d = " ".join(f"{'M' if j==0 else 'L'}{x:.1f},{y:.1f}" for j, (x, y) in enumerate(pts))
                out.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="2.2"/>')
                for x, y in pts:
                    out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.2" fill="{col}"/>')
            lx = ox + 10 + ai * 78
            ly = oy + plot_h - 14
            out.append(f'<line x1="{lx}" y1="{ly}" x2="{lx+16}" y2="{ly}" stroke="{col}" stroke-width="2.2"/>')
            out.append(f'<text x="{lx+20}" y="{ly+3.5}" font-size="9.5" fill="#222">{aname}</text>')

    out.append("</svg>")
    svg_path.write_text("\n".join(out))
    print(f"Saved ETRS Fig. 20 SVG: {svg_path}")


def parse_turns_str(s: str) -> set[tuple[tuple[int, int], tuple[int, int]]]:
    prohib = set()
    if not s:
        return prohib
    for item in s.split(";"):
        item = item.strip()
        if not item:
            continue
        parts = item.split("->")
        a, b, c = parts[0], parts[1], parts[2]
        if a == "x":
            prohib.add(((-1, int(b)), (int(b), int(c))))
        elif c == "x":
            prohib.add(((int(a), int(b)), (int(b), -1)))
    return prohib


def build_table_from_exact_etrs_solution(brs: list[int], prohib: set, num_vcs: int = 4):
    """Build 4x(4x4) + 4x4 interposer AnyNet topology & exact routing table using the
    EXACT boundary routers & prohibited turns returned by Sym / ETRS / FTRA!
    """
    from collections import defaultdict, deque

    sys_info = build_chiplet_system_topo(4, [("mesh", 4, 4)] * 4, [brs] * 4, "mesh", 4, 4, 1, 1)
    n_c = 4
    offsets = sys_info["chiplet_offsets"]
    loc_adjs = sys_info["chiplet_local_adjs"]
    interp_base = sys_info["interp_base"]
    br_to_interp = sys_info["br_to_interp"]
    interp_paths, _ = build_local_routing_table_generic(sys_info["interp_adj"], 16, "mesh", nx=4)
    lpaths, lcdg = build_local_routing_table_generic(loc_adjs[0], 16, "mesh", nx=4)

    # Compute inbound reachability & balanced inbound assignment for this exact prohib set
    in_reach = {b: set() for b in brs}
    in_dist = {}
    for b in brs:
        in_reach[b].add(b)
        in_dist[(b, b)] = 0
        for v in range(16):
            if v != b:
                p = lpaths[(b, v)]
                if ((-1, b), (b, p[1])) not in prohib:
                    in_reach[b].add(v)
                    in_dist[(b, v)] = len(p) - 1

    # Balanced inbound assignment
    counts = {b: 0 for b in brs}
    in_assign = {}
    for v in range(16):
        cands = [b for b in brs if v in in_reach[b]]
        assert cands, f"Node {v} unreachable inbound for BR={brs}"
        best_b = min(cands, key=lambda b: (in_dist[(b, v)], counts[b], b))
        in_assign[v] = best_b
        counts[best_b] += 1

    # Outbound channel forest respecting exact prohib turns & local XY CDG
    rev_ch = defaultdict(list)
    for (u, v), nxts in lcdg.items():
        for (v2, w) in nxts:
            rev_ch[(v, w)].append((u, v))
    for u in range(16):
        for v in loc_adjs[0][u]:
            rev_ch[(u, v)].append((-1, u))

    dist_ch = {}
    out_next = {}
    q = deque()
    for b in brs:
        dist_ch[(-1, b)] = 0
        out_next[(-1, b)] = -1
        for u in loc_adjs[0][b]:
            if ((u, b), (b, -1)) not in prohib:
                dist_ch[(u, b)] = 1
                out_next[(u, b)] = -1
                q.append((u, b))
    while q:
        ch = q.popleft()
        v, w = ch
        for pch in rev_ch.get(ch, ()):
            if pch not in dist_ch:
                dist_ch[pch] = dist_ch[ch] + 1
                out_next[pch] = w
                if pch[0] != -1:
                    q.append(pch)

    lines = []
    for dc in range(n_c):
        d_off = offsets[dc]
        for dl in range(16):
            dn = d_off + dl
            in_br = in_assign[dl]
            target_ir = br_to_interp[dc][in_br]
            for cur_l in range(16):
                if cur_l == dl:
                    continue
                nxt_l = lpaths[(cur_l, dl)][1]
                lines.append(f"R {d_off + cur_l} {dn} -2 -1 : {d_off + nxt_l} 0 {num_vcs - 1}")
            for ir in range(16):
                if ir == target_ir:
                    lines.append(f"R {interp_base + ir} {dn} -2 -1 : {d_off + in_br} 0 {num_vcs - 1}")
                else:
                    nxt_ir = interp_paths[(ir, target_ir)][1]
                    lines.append(f"R {interp_base + ir} {dn} -2 -1 : {interp_base + nxt_ir} 0 {num_vcs - 1}")
            for sc in range(n_c):
                if sc == dc:
                    continue
                s_off = offsets[sc]
                for (prev_l, cur_l), nxt_l in out_next.items():
                    prev_g = -1 if prev_l == -1 else (s_off + prev_l)
                    nxt_g = (interp_base + br_to_interp[sc][cur_l]) if nxt_l == -1 else (s_off + nxt_l)
                    lines.append(f"R {s_off + cur_l} {dn} {prev_g} -1 : {nxt_g} 0 {num_vcs - 1}")
    return sys_info["topo"], lines


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    CFG_DIR.mkdir(parents=True, exist_ok=True)
    MTR_TMP.mkdir(parents=True, exist_ok=True)
    (MTR_TMP / "anynet_base.cfg").write_text("topology = anynet;\n")

    rows = load_etrs_csv(OUT_DIR / "etrs_results.csv")
    render_bars_figs17_19(rows, OUT_DIR / "etrs_figs17_19_metrics.svg")
    render_runtime_fig20(rows, OUT_DIR / "etrs_fig20_runtime.svg")

    # Print Figs. 14-16 exact 3x3 solutions
    print("\n=== ETRS Figs. 14, 15, 16 (3x3 Chiplet Turn Restriction Solutions) ===")
    for rv in [0.3, 0.5, 0.7]:
        print(f"  r = {rv}:")
        for aname in ["Sym", "FTRA", "ETRS"]:
            m = [x for x in rows if x["k"] == 3 and abs(x["r"] - rv) < 1e-6 and x["algo"] == aname][0]
            print(f"    {aname:4s} | min AD/AR={m['ad_over_ar']:.3f} | BR={m['br_ad_ar']:7s} | turns={m['turns_ad_ar']}")

    # BookSim 2.0 end-to-end validation of 4x4 Sym vs ETRS vs FTRA solutions at r = 0.3, 0.5, 0.7
    print("\n=== BookSim 2.0 End-to-End Validation of ETRS 4x4 Solutions (4x4x4 ChipletMesh, 4VCx4, pkt=8) ===")
    tasks = []
    rates_u = [0.002, 0.006, 0.010, 0.014, 0.016, 0.018, 0.020, 0.022]
    rates_b = [0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014]

    for rv in [0.3, 0.5, 0.7]:
        for aname in ["Sym", "ETRS", "FTRA"]:
            m = [x for x in rows if x["k"] == 4 and abs(x["r"] - rv) < 1e-6 and x["algo"] == aname][0]
            if not m["br_ad_ar"]:
                continue
            brs = [int(v) for v in m["br_ad_ar"].split("-")]
            prohib = parse_turns_str(m["turns_ad_ar"])
            topo, rt_lines = build_table_from_exact_etrs_solution(brs, prohib, num_vcs=4)
            nf = CFG_DIR / f"etrs_r{int(rv*10)}_{aname}.anynet"
            rf = CFG_DIR / f"etrs_r{int(rv*10)}_{aname}.rt"
            topo.write_anynet(nf)
            rf.write_text("\n".join(rt_lines) + "\n")
            lbl = f"{aname} (AD/AR={m['ad_over_ar']:.2f})"
            for rate in rates_u:
                tasks.append((f"Uniform_r{rv:.1f}", lbl, str(nf), str(rf), "uniform", rate, 4, 4, 8))
            for rate in rates_b:
                tasks.append((f"Bitcomp_r{rv:.1f}", lbl, str(nf), str(rf), "bitcomp", rate, 4, 4, 8))

    sim_rows = run_sweep_parallel(tasks, max_workers=16)
    sim_csv = OUT_DIR / "etrs_booksim_validation.csv"
    with sim_csv.open("w", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["group", "series", "traffic", "pir", "status", "pkt_latency", "accepted_flit_rate", "hops"]
        )
        writer.writeheader()
        writer.writerows(sim_rows)
    print(f"Saved BookSim Validation CSV: {sim_csv}")

    for gkey in dict.fromkeys(r["group"] for r in sim_rows):
        print(f"  [{gkey}]")
        for s_name in dict.fromkeys(r["series"] for r in sim_rows if r["group"] == gkey):
            pts = [r for r in sim_rows if r["group"] == gkey and r["series"] == s_name]
            ok = [p for p in pts if p["status"] == "OK" and p["pkt_latency"] is not None]
            z = f"{ok[0]['pkt_latency']:.1f}" if ok else "N/A"
            mp = ok[-1]["pir"] if ok else 0.0
            ma = max((p["accepted_flit_rate"] or 0.0) for p in pts)
            dl = sum(1 for p in pts if p["status"] == "DEADLOCK")
            print(f"    {s_name:24s} | zero_lat={z:>5s} | max_ok_PIR={mp:.4f} | max_acc={ma:.4f} | deadlocks={dl}")

    render_svg_grid(
        sim_rows,
        [("Uniform_r0.3", "Uniform (r=0.3)"), ("Uniform_r0.5", "Uniform (r=0.5)"), ("Uniform_r0.7", "Uniform (r=0.7)"),
         ("Bitcomp_r0.3", "Bitcomp (r=0.3)"), ("Bitcomp_r0.5", "Bitcomp (r=0.5)"), ("Bitcomp_r0.7", "Bitcomp (r=0.7)")],
        "ETRS (2024) Solutions Validated End-to-End in BookSim 2.0 (4x4x4 ChipletMesh, 4VCx4, pkt=8)",
        OUT_DIR / "etrs_booksim_validation.svg",
        cols=3,
    )


if __name__ == "__main__":
    main()
