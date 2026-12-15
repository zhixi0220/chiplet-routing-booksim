#!/usr/bin/env python3
"""Render publication-grade 3x3 topology & red-arrow turn-restriction diagrams
reproducing ETRS (Cao et al., J. Supercomputing 2024) Figs. 14, 15, and 16
directly from results/etrs/etrs_results.csv!
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV_PATH = ROOT / "results" / "etrs" / "etrs_results.csv"
SVG_PATH = ROOT / "results" / "etrs" / "etrs_figs14_16_turn_diagrams.svg"


def parse_turns(s: str):
    """Return list of (is_in, br, nbr) from 'x->1->4;0->1->x;...'"""
    res = []
    for tok in s.split(";"):
        tok = tok.strip()
        if not tok:
            continue
        a, b, c = tok.split("->")
        if a == "x":
            res.append((True, int(b), int(c)))
        elif c == "x":
            res.append((False, int(b), int(a)))
    return res


def render_figs14_16():
    rows = list(csv.DictReader(CSV_PATH.open()))
    r_list = [(0.3, "Fig. 14"), (0.5, "Fig. 15"), (0.7, "Fig. 16")]
    algos = [("Sym", "(a) Sym"), ("FTRA", "(b) FTRA"), ("ETRS", "(c) ETRS")]

    pw, ph = 310, 275
    W, H = 3 * pw, 3 * ph + 54

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" style="background:#fff;font-family:sans-serif">',
        '<defs>'
        '<marker id="redarr" markerWidth="6" markerHeight="6" refX="4.5" refY="3" orient="auto">'
        '<path d="M0,0.6 L5.2,3 L0,5.4 Z" fill="#d62728"/>'
        '</marker>'
        '<marker id="bluearr" markerWidth="6" markerHeight="6" refX="4.5" refY="3" orient="auto">'
        '<path d="M0,0.6 L5.2,3 L0,5.4 Z" fill="#1f77b4"/>'
        '</marker>'
        '</defs>',
        f'<text x="{W/2:.1f}" y="25" text-anchor="middle" font-size="15" font-weight="bold" fill="#111">'
        f'ETRS (J. Supercomputing 2024) Figs. 14, 15, and 16: 3x3 Turn Restriction Diagrams</text>',
        f'<text x="{W/2:.1f}" y="43" text-anchor="middle" font-size="10.5" fill="#555">'
        f'Red solid/crossed = prohibited inbound (x-&gt;b-&gt;nbr); Dark-red dashed/crossed = prohibited outbound (nbr-&gt;b-&gt;x)</text>',
    ]

    for ri, (rv, figname) in enumerate(r_list):
        for ci, (aname, sublbl) in enumerate(algos):
            m = [x for x in rows if int(x["k"]) == 3 and abs(float(x["r"]) - rv) < 1e-6 and x["algo"] == aname][0]
            brs = [int(v) for v in m["br_ad_ar"].split("-")]
            turns = parse_turns(m["turns_ad_ar"])
            ad_ar = float(m["ad_over_ar"])

            ox = ci * pw + 14
            oy = 52 + ri * ph + 10
            box_w, box_h = pw - 28, ph - 22

            out.append(f'<rect x="{ox}" y="{oy}" width="{box_w}" height="{box_h}" rx="6" fill="#fcfcfc" stroke="#bbb" stroke-width="1"/>')
            out.append(f'<text x="{ox+box_w/2:.1f}" y="{oy+18}" text-anchor="middle" font-size="11.5" font-weight="bold" fill="#222">'
                       f'{figname} {sublbl} (r={rv:.1f})</text>')

            # 3x3 mesh coordinates (0,1,2 bottom; 3,4,5 middle; 6,7,8 top — exact ETRS numbering!)
            grid_ox = ox + 52
            grid_oy = oy + 46
            step = 58
            pos = {}
            for nid in range(9):
                gx, gy = nid % 3, nid // 3
                cx = grid_ox + gx * step
                cy = grid_oy + (2 - gy) * step
                pos[nid] = (cx, cy)

            # Abstract external node x on the right side
            x_pos = (grid_ox + 2 * step + 62, grid_oy + step)

            # Draw mesh links
            for nid in range(9):
                gx, gy = nid % 3, nid // 3
                x1, y1 = pos[nid]
                if gx + 1 < 3:
                    x2, y2 = pos[nid + 1]
                    out.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#444" stroke-width="1.4"/>')
                if gy + 1 < 3:
                    x2, y2 = pos[nid + 3]
                    out.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#444" stroke-width="1.4"/>')

            # Draw vertical boundary links from boundary routers to abstract node x
            for b in brs:
                bx, by = pos[b]
                # Curved blue line from b to x
                mx = (bx + x_pos[0]) * 0.5 + 10
                my = (by + x_pos[1]) * 0.5 + (14 if by > x_pos[1] else (-14 if by < x_pos[1] else 0))
                out.append(f'<path d="M{bx},{by} Q{mx:.1f},{my:.1f} {x_pos[0]},{x_pos[1]}" fill="none" stroke="#4a90d9" stroke-width="1.4" stroke-dasharray="4,2"/>')

            # Draw router circles
            for nid in range(9):
                cx, cy = pos[nid]
                is_br = nid in brs
                fill = "#f39c6b" if is_br else "#e8f5c8"
                stroke = "#b03a2e" if is_br else "#3b5e2b"
                out.append(f'<circle cx="{cx}" cy="{cy}" r="12" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>')
                out.append(f'<text x="{cx}" y="{cy+4}" text-anchor="middle" font-size="10.5" font-weight="bold" fill="#111">{nid}</text>')

            # Draw abstract node x
            out.append(f'<circle cx="{x_pos[0]}" cy="{x_pos[1]}" r="13" fill="#eef5fc" stroke="#2c6eb5" stroke-width="1.6"/>')
            out.append(f'<text x="{x_pos[0]}" y="{x_pos[1]+4}" text-anchor="middle" font-size="11.5" font-weight="bold" fill="#1a4a7a">x</text>')

            # Draw prohibited turn arrows around each boundary router!
            for is_in, br, nbr in turns:
                bx, by = pos[br]
                nx, ny = pos[nbr]
                dx, dy = nx - bx, ny - by
                L = max(1.0, math.hypot(dx, dy))
                ux, uy = dx / L, dy / L
                # Perpendicular vector to separate inbound (offset +) vs outbound (offset -)
                px, py = -uy, ux
                off = 7.0 if is_in else -7.0
                if is_in:
                    # Inbound: x -> br -> nbr (arrow pointing from br toward nbr along link, offset +)
                    sx = bx + ux * 13 + px * off
                    sy = by + uy * 13 + py * off
                    ex = bx + ux * 33 + px * off
                    ey = by + uy * 33 + py * off
                    col = "#d62728"
                    dash = ""
                else:
                    # Outbound: nbr -> br -> x (arrow pointing from nbr toward br, offset -)
                    sx = bx + ux * 33 + px * off
                    sy = by + uy * 33 + py * off
                    ex = bx + ux * 13 + px * off
                    ey = by + uy * 13 + py * off
                    col = "#9b1c1c"
                    dash = ' stroke-dasharray="3,1.5"'
                out.append(f'<line x1="{sx:.1f}" y1="{sy:.1f}" x2="{ex:.1f}" y2="{ey:.1f}" stroke="{col}" stroke-width="1.7"{dash} marker-end="url(#redarr)"/>')
                # Small red 'X' cross on the midpoint to denote "no turn"
                mx, my = 0.5 * (sx + ex), 0.5 * (sy + ey)
                out.append(f'<line x1="{mx-3:.1f}" y1="{my-3:.1f}" x2="{mx+3:.1f}" y2="{my+3:.1f}" stroke="{col}" stroke-width="1.5"/>')
                out.append(f'<line x1="{mx-3:.1f}" y1="{my+3:.1f}" x2="{mx+3:.1f}" y2="{my-3:.1f}" stroke="{col}" stroke-width="1.5"/>')

            # Footer caption
            out.append(f'<text x="{ox+box_w/2:.1f}" y="{oy+box_h-24}" text-anchor="middle" font-size="10.5" font-weight="bold" fill="#222">'
                       f'min AD/AR = {ad_ar:.2f} | #turns = {len(turns)}</text>')
            out.append(f'<text x="{ox+box_w/2:.1f}" y="{oy+box_h-9}" text-anchor="middle" font-size="9.5" fill="#555">'
                       f'BR = ({",".join(map(str, brs))})</text>')

    out.append("</svg>")
    SVG_PATH.write_text("\n".join(out))
    print(f"Saved ETRS Figs. 14-16 Topology Diagrams SVG: {SVG_PATH}")


if __name__ == "__main__":
    render_figs14_16()
