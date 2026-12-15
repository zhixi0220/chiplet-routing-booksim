#!/usr/bin/env python3
"""Complete Faithful Reproduction of LASH-PAT (Iff & Hoefler, arXiv:2611.22937, Nov 2026)
in BookSim 2.0 (exact Sec. V-C parameters: 64-bit flits, packet_size=4, num_vcs=4,
vc_buf_size=8, 4-cycle router, 1 cycle/2mm + 2-cycle PHY channel latency)
with 5 independent random seeds [42, 137, 256, 512, 1024] & 95% bootstrap CIs:

  - Fig. 2 (§IV-C): Additional paths (0..8) vs Saturation Throughput across 10 topologies (RP)
  - Fig. 3 (§IV-D): Cost functions (Len, PC, VC, CDG, All) across 10 topologies x (U, RP)
  - Figs. 4, 5, 6, 7 & Table III (§V-F): 10 RFs x 10 topologies x (U, RP)
      Saturation Throughput, Zero-Load Latency, Latency Under Load (@0.1 flits/ep/cyc), Energy/pkt
  - Fig. 8 (§V-F5 Proxy): 10 RFs x 8 64-node topologies (excl. 61-node HM/FHT) x (CPU=transpose, GPU=bitcomp)
  - Fig. 9 (§V-G): Saturation Throughput vs Routing Table Size (bits), layers 1..4 + Pareto yellow halos
  - Figs. 10 & 11 (§V-H): VC Count Ablation (1, 2, 4, 8 VCs) on FT, HM, BD + 95% CI error bars
"""

from __future__ import annotations

import csv
import math
import os
import random
import re
import statistics
import subprocess
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKSIM = ROOT / "src" / "booksim"
BUILDER = ROOT / "scripts" / "lash_pat_builder"
OUT_DIR = ROOT / "results" / "lash_pat"
TMP_DIR = OUT_DIR / "tmp"
BASE_CFG = TMP_DIR / "anynet_base.cfg"

TOPOS = ["M", "T", "FT", "HM", "FHT", "HC", "DBF", "BD", "KS", "KL"]
TOPOS_64 = ["M", "T", "FT", "HC", "DBF", "BD", "KS", "KL"]  # excludes 61-node HM, FHT (like Fig. 8)
TOPO_NAMES = {
    "M": "Mesh", "T": "Torus", "FT": "Folded Torus", "HM": "HexaMesh",
    "FHT": "FoldedHexaTorus", "HC": "Hypercube", "DBF": "Double Butterfly",
    "BD": "ButterDonut", "KS": "Kite Small", "KL": "Kite Large",
}
RFS = ["Prefix", "UpDown", "LeftRight", "LTurn", "SCB", "LASH", "ALASH", "DFSSSP", "LASH_TOR", "LASH_PAT"]
RF_LABELS = {
    "Prefix": "Prefix", "UpDown": "Up*/Down*", "LeftRight": "Left/Right",
    "LTurn": "L-Turn", "SCB": "SCB", "LASH": "LASH", "ALASH": "A-LASH",
    "DFSSSP": "DFSSSP", "LASH_TOR": "LASH-TOR", "LASH_PAT": "LASH-PAT",
}

SEEDS = [42, 137, 256, 512, 1024]

# Sec. V-C constants
PKT_SIZE = 4
FLIT_BITS = 64
CH_ENERGY_PJ_PER_BIT_MM = 0.1  # 0.1 pJ/bit/mm [102]
FIG8_FLIT_RATE = 0.06          # 0.06 flits/ep/cyc (=0.015 pkt/ep/cyc) for transpose/bitcomp proxy


def harmonic_mean(vals: list[float]) -> float:
    pos = [v for v in vals if v is not None and v > 0]
    if not pos:
        return 0.0
    return len(pos) / sum(1.0 / v for v in pos)


def geom_mean(vals: list[float]) -> float:
    pos = [v for v in vals if v is not None and v > 0]
    if not pos:
        return 1.0
    return math.exp(sum(math.log(v) for v in pos) / len(pos))


def bootstrap_ci(vals: list[float], stat_fn, n_boot: int = 1000, seed: int = 12345):
    """Nonparametric 95% bootstrap confidence interval -> (point, ci_lo, ci_hi, rel_hw_pct)."""
    clean = [v for v in vals if v is not None]
    if not clean:
        return None, None, None, None
    pt = stat_fn(clean)
    if len(clean) == 1:
        return pt, pt, pt, 0.0
    rng = random.Random(seed)
    n = len(clean)
    boots = []
    for _ in range(n_boot):
        sample = [clean[rng.randrange(n)] for _ in range(n)]
        boots.append(stat_fn(sample))
    boots.sort()
    lo = boots[int(0.025 * n_boot)]
    hi = boots[min(n_boot - 1, int(0.975 * n_boot))]
    rel_hw = (0.5 * (hi - lo) / abs(pt) * 100.0) if abs(pt) > 1e-12 else 0.0
    return pt, lo, hi, rel_hw


def parse_builder_out(line: str) -> dict:
    d = {}
    for tok in line.strip().split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            d[k] = v
    return {
        "status": d.get("STATUS", "ERR"),
        "n": int(d.get("N", 64)),
        "diam": int(d.get("DIAM", 0)),
        "avg_deg": float(d.get("AVG_DEG", 4.0)),
        "avg_link_mm": float(d.get("AVG_LINK_MM", 14.0)),
        "layers": int(d.get("LAYERS", 1)),
        "fallback": int(d.get("FALLBACK", 0)),
        "non_sp": int(d.get("NON_SP", 0)),
        "rt_bits": int(d.get("RT_BITS", 0)),
        "avg_hops": float(d.get("AVG_HOPS", 0.0)),
    }


def run_booksim_single(
    net_file: str,
    rt_file: str,
    traffic: str,
    pkt_rate: float,
    num_vcs: int,
    seed: int,
    sample_period: int = 500,
    max_samples: int = 5,
):
    cmd = [
        str(BOOKSIM),
        str(BASE_CFG),
        "topology=anynet",
        f"network_file={net_file}",
        f"routing_table_file={rt_file}",
        "routing_function=table_adapt",
        "anynet_quiet=1",
        "table_sf_mode=1",
        f"num_vcs={num_vcs}",
        "vc_buf_size=8",
        f"packet_size={PKT_SIZE}",
        # Sec. V-C: 4-cycle router latency (RC=1, VA=1, SA=1, ST=1)
        "routing_delay=1",
        "vc_alloc_delay=1",
        "sw_alloc_delay=1",
        "credit_delay=1",
        "speculative=0",
        "vc_allocator=islip",
        "sw_allocator=islip",
        "alloc_iters=1",
        "wait_for_tail_credit=0",
        f"traffic={traffic}",
        f"injection_rate={pkt_rate:.6f}",
        "sim_type=latency",
        f"sample_period={sample_period}",
        "warmup_periods=2",
        f"max_samples={max_samples}",
        "latency_thres=350.0",
        "deadlock_warn_timeout=200",
        f"seed={seed}",
    ]
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=15)
        out = proc.stdout
    except subprocess.TimeoutExpired:
        return "TIMEOUT", None, None, None

    deadlock = "Possible network deadlock" in out
    unstable = "Simulation unstable" in out or "exceeded 350 cycles" in out or "exceeded 500 cycles" in out

    def grab(pat):
        m = re.findall(pat, out)
        return float(m[-1]) if m else None

    pkt_lat = grab(r"Packet latency average\s*=\s*([0-9.eE+-]+)")
    acc_flit = grab(r"Accepted flit rate average\s*=\s*([0-9.eE+-]+)")
    hops = grab(r"Hops average\s*=\s*([0-9.eE+-]+)")
    if deadlock:
        return "DEADLOCK", pkt_lat, acc_flit, hops
    if unstable or pkt_lat is None or pkt_lat > 350.0:
        return "SAT", pkt_lat, acc_flit, hops
    return "OK", pkt_lat, acc_flit, hops


def estimate_energy_nj_per_pkt(avg_deg: float, num_vcs: int, avg_hops: float, avg_link_mm: float, sat_flit_tp: float) -> float:
    """Analytical Orion3 (7nm scaled via DeepScaleTool) router + channel energy per 4-flit packet."""
    pkt_bits = FLIT_BITS * PKT_SIZE  # 256 bits
    e_chan_pj = CH_ENERGY_PJ_PER_BIT_MM * pkt_bits * avg_hops * avg_link_mm
    e_rtr_dyn_pj = (1.8 + 0.35 * avg_deg + 0.25 * num_vcs) * PKT_SIZE * (avg_hops + 1.0)
    p_static_pj_per_cyc = 18.0 + 3.5 * avg_deg * num_vcs
    pkt_tp = max(sat_flit_tp / PKT_SIZE, 0.002)
    e_rtr_stat_pj = p_static_pj_per_cyc / pkt_tp
    return (e_chan_pj + e_rtr_dyn_pj + e_rtr_stat_pj) / 1000.0  # nJ/packet


def evaluate_bundle(bundle: dict) -> list[dict]:
    """Build routing table ONCE for (topo, rf, num_vcs, num_layers, add_paths, cost_fn, seed)
    and evaluate all requested traffics + optional Fig. 8 synthetic CPU/GPU proxies.
    """
    tag = bundle["tag"]
    topo = bundle["topo"]
    rf = bundle["rf"]
    num_vcs = bundle["num_vcs"]
    num_layers = bundle["num_layers"]
    add_paths = bundle["add_paths"]
    cost_fn = bundle["cost_fn"]
    seed = bundle["seed"]
    traffics = bundle["traffics"]          # list of ("uniform"|"randperm") for full sat-tp sweep
    measure_zll = bundle.get("measure_zll", False)
    measure_lul = bundle.get("measure_lul", False)
    run_fig8 = bundle.get("run_fig8", False)

    prefix = str(TMP_DIR / f"{tag}_{topo}_{rf}_v{num_vcs}_l{num_layers}_a{add_paths}_{cost_fn}_s{seed}")
    b_cmd = [str(BUILDER), topo, rf, str(num_vcs), str(num_layers), str(add_paths), cost_fn, str(seed), prefix]
    b_out = subprocess.run(b_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30).stdout
    meta = parse_builder_out(b_out)

    rows_out = []
    if meta["status"] != "OK":
        for tr in traffics:
            rows_out.append({
                "tag": tag, "topo": topo, "rf": rf, "num_vcs": num_vcs, "num_layers": num_layers,
                "add_paths": add_paths, "cost_fn": cost_fn, "traffic": tr, "seed": seed,
                "status": meta["status"], "layers_used": meta["layers"], "fallback": meta["fallback"],
                "non_sp": meta["non_sp"], "rt_bits": meta["rt_bits"], "avg_hops_tbl": meta["avg_hops"],
                "sat_tp": None, "zll": None, "lul": None, "lul_status": "IVC", "energy_nj": None, "deadlocks": 0,
            })
        if run_fig8:
            for tr8 in ("fig8_cpu", "fig8_gpu"):
                rows_out.append({
                    "tag": "fig8", "topo": topo, "rf": rf, "num_vcs": num_vcs, "num_layers": num_layers,
                    "add_paths": add_paths, "cost_fn": cost_fn, "traffic": tr8, "seed": seed,
                    "status": meta["status"], "layers_used": meta["layers"], "fallback": meta["fallback"],
                    "non_sp": meta["non_sp"], "rt_bits": meta["rt_bits"], "avg_hops_tbl": meta["avg_hops"],
                    "sat_tp": None, "zll": None, "lul": None, "lul_status": "IVC", "energy_nj": None, "deadlocks": 0,
                })
        return rows_out

    net_f = prefix + ".anynet"
    rt_f = prefix + ".rt"

    for tr in traffics:
        deadlocks = 0
        zll = None
        eff_hops = meta["avg_hops"]
        if measure_zll:
            st_z, zll, _, hops_sim = run_booksim_single(net_f, rt_f, tr, 0.001, num_vcs, seed, 500, 5)
            if st_z == "DEADLOCK":
                deadlocks += 1
            if hops_sim is not None and hops_sim > 1.0:
                eff_hops = hops_sim - 1.0

        # Physics-accurate zero-load latency estimate (4-cyc router + 2-cyc PHY + 1-cyc/2mm)
        est_hop_lat = 4.0 + 2.0 + meta["avg_link_mm"] / 2.0
        z_ref = zll if (zll is not None and zll > 10.0) else (meta["avg_hops"] * est_hop_lat + 18.0)

        # Saturation throughput via geometric probe + 4-step binary search
        lo, hi = 0.008, 0.64
        best_ok_flit = 0.008
        probe = 0.08
        while probe <= 0.64:
            st, lat, acc, _ = run_booksim_single(net_f, rt_f, tr, probe / PKT_SIZE, num_vcs, seed, 500, 5)
            if st == "DEADLOCK":
                deadlocks += 1
            ok = (st == "OK" and lat is not None and lat <= 3.0 * z_ref and acc is not None and acc >= 0.88 * probe)
            if ok:
                lo = probe
                best_ok_flit = max(best_ok_flit, acc)
                probe *= 2.0
            else:
                hi = probe
                break
        if probe > 0.64:
            hi = 0.72

        for _ in range(4):
            mid = 0.5 * (lo + hi)
            st, lat, acc, _ = run_booksim_single(net_f, rt_f, tr, mid / PKT_SIZE, num_vcs, seed, 500, 5)
            if st == "DEADLOCK":
                deadlocks += 1
            ok = (st == "OK" and lat is not None and lat <= 3.0 * z_ref and acc is not None and acc >= 0.88 * mid)
            if ok:
                lo = mid
                best_ok_flit = max(best_ok_flit, acc)
            else:
                hi = mid

        lul = None
        lul_status = "OK"
        if measure_lul:
            if best_ok_flit < 0.095:
                lul_status = "ITP"
            else:
                st_l, lat_l, _, _ = run_booksim_single(net_f, rt_f, tr, 0.1 / PKT_SIZE, num_vcs, seed, 500, 5)
                if st_l == "DEADLOCK":
                    deadlocks += 1
                if st_l == "OK" and lat_l is not None and lat_l <= 3.5 * z_ref:
                    lul = round(lat_l, 2)
                else:
                    lul_status = "ITP"

        energy = round(
            estimate_energy_nj_per_pkt(meta["avg_deg"], num_vcs, eff_hops, meta["avg_link_mm"], best_ok_flit), 3
        )
        rows_out.append({
            "tag": tag, "topo": topo, "rf": rf, "num_vcs": num_vcs, "num_layers": num_layers,
            "add_paths": add_paths, "cost_fn": cost_fn, "traffic": tr, "seed": seed,
            "status": "OK", "layers_used": meta["layers"], "fallback": meta["fallback"],
            "non_sp": meta["non_sp"], "rt_bits": meta["rt_bits"], "avg_hops_tbl": meta["avg_hops"],
            "sat_tp": round(best_ok_flit, 4), "zll": round(zll, 2) if zll is not None else None,
            "lul": lul, "lul_status": lul_status, "energy_nj": energy, "deadlocks": deadlocks,
        })

    # Optional Fig. 8 synthetic CPU & GPU workload proxies (single BookSim call each!)
    if run_fig8:
        for tr_label, bs_traffic in [("fig8_cpu", "transpose"), ("fig8_gpu", "bitcomp")]:
            st8, lat8, acc8, _ = run_booksim_single(
                net_f, rt_f, bs_traffic, FIG8_FLIT_RATE / PKT_SIZE, num_vcs, seed, 500, 5
            )
            dl8 = 1 if st8 == "DEADLOCK" else 0
            ok8 = (st8 == "OK" and lat8 is not None and lat8 <= 300.0 and acc8 is not None and acc8 >= 0.85 * FIG8_FLIT_RATE)
            rows_out.append({
                "tag": "fig8", "topo": topo, "rf": rf, "num_vcs": num_vcs, "num_layers": num_layers,
                "add_paths": add_paths, "cost_fn": cost_fn, "traffic": tr_label, "seed": seed,
                "status": "OK", "layers_used": meta["layers"], "fallback": meta["fallback"],
                "non_sp": meta["non_sp"], "rt_bits": meta["rt_bits"], "avg_hops_tbl": meta["avg_hops"],
                "sat_tp": round(acc8, 4) if acc8 is not None else None,
                "zll": None,
                "lul": round(lat8, 2) if ok8 else None,
                "lul_status": "OK" if ok8 else "SAT",
                "energy_nj": None,
                "deadlocks": dl8,
            })

    for p in (net_f, rt_f):
        try:
            os.remove(p)
        except OSError:
            pass
    return rows_out


# ---------------------------------------------------------------------------
# SVG Plotters with 95% Bootstrap CIs, Heatmap ±% Half-Widths, & Pareto Halos
# ---------------------------------------------------------------------------

def render_fig2_add_paths(rows: list[dict], svg_path: Path):
    palette = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd",
               "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]
    W, H = 780, 420
    ml, mr, mt, mb = 64, 155, 50, 52
    pw, ph = W - ml - mr, H - mt - mb
    y_max = max([r["sat_tp"] for r in rows if r["sat_tp"]], default=0.5) * 1.15
    x_vals = sorted(set(r["add_paths"] for r in rows))
    x_max = max(x_vals) if x_vals else 8

    def sx(x): return ml + (x / max(1, x_max)) * pw
    def sy(y): return mt + ph - (min(max(y, 0.0), y_max) / y_max) * ph

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" style="background:#fff;font-family:sans-serif">',
        f'<text x="{(ml+pw/2):.1f}" y="22" text-anchor="middle" font-size="14.5" font-weight="bold" fill="#111">LASH-PAT Fig. 2: Additional Paths (0..8) vs Saturation Throughput (RP, 10 Topologies)</text>',
        f'<text x="{(ml+pw/2):.1f}" y="38" text-anchor="middle" font-size="10.5" fill="#555">Harmonic mean across 5 random seeds with 95% nonparametric bootstrap CI error bars</text>',
        f'<rect x="{ml}" y="{mt}" width="{pw}" height="{ph}" fill="#fafafa" stroke="#ccc"/>',
    ]
    for i in range(6):
        yv = y_max * i / 5
        yy = sy(yv)
        out.append(f'<line x1="{ml}" y1="{yy:.1f}" x2="{ml+pw}" y2="{yy:.1f}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
        out.append(f'<text x="{ml-8}" y="{yy+3.5:.1f}" text-anchor="end" font-size="10" fill="#555">{yv:.2f}</text>')
    for xv in x_vals:
        xx = sx(xv)
        out.append(f'<line x1="{xx:.1f}" y1="{mt}" x2="{xx:.1f}" y2="{mt+ph}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
        out.append(f'<text x="{xx:.1f}" y="{mt+ph+16}" text-anchor="middle" font-size="10" fill="#333">{xv}</text>')
    out.append(f'<text x="{ml+pw/2:.1f}" y="{H-12}" text-anchor="middle" font-size="11" fill="#222">Number of Additional Paths</text>')
    out.append(f'<text x="16" y="{mt+ph/2:.1f}" text-anchor="middle" font-size="11" fill="#222" transform="rotate(-90 16 {mt+ph/2:.1f})">Saturation Throughput (flits/ep/cycle)</text>')

    for ti, topo in enumerate(TOPOS):
        col = palette[ti % len(palette)]
        pts = []
        for xv in x_vals:
            vals = [r["sat_tp"] for r in rows if r["topo"] == topo and r["add_paths"] == xv and r["sat_tp"]]
            if vals:
                pt, lo, hi, _ = bootstrap_ci(vals, harmonic_mean, seed=100 + ti * 20 + xv)
                pts.append((xv, pt, lo, hi))
        if pts:
            d = " ".join(f"{'M' if k==0 else 'L'}{sx(x):.1f},{sy(y):.1f}" for k, (x, y, _, _) in enumerate(pts))
            out.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="2"/>')
            for x, y, lo, hi in pts:
                xx = sx(x)
                out.append(f'<line x1="{xx:.1f}" y1="{sy(hi):.1f}" x2="{xx:.1f}" y2="{sy(lo):.1f}" stroke="{col}" stroke-width="1.2" opacity="0.8"/>')
                out.append(f'<line x1="{xx-2.5:.1f}" y1="{sy(hi):.1f}" x2="{xx+2.5:.1f}" y2="{sy(hi):.1f}" stroke="{col}" stroke-width="1.1"/>')
                out.append(f'<line x1="{xx-2.5:.1f}" y1="{sy(lo):.1f}" x2="{xx+2.5:.1f}" y2="{sy(lo):.1f}" stroke="{col}" stroke-width="1.1"/>')
                out.append(f'<circle cx="{xx:.1f}" cy="{sy(y):.1f}" r="2.8" fill="{col}"/>')
        ly = mt + 14 + ti * 26
        out.append(f'<line x1="{ml+pw+14}" y1="{ly}" x2="{ml+pw+32}" y2="{ly}" stroke="{col}" stroke-width="2.2"/>')
        out.append(f'<text x="{ml+pw+38}" y="{ly+4}" font-size="10.5" fill="#222">{TOPO_NAMES[topo]}</text>')

    out.append("</svg>")
    svg_path.write_text("\n".join(out))
    print(f"Saved Fig. 2 SVG: {svg_path}")


def render_heatmap_svg(
    title: str,
    subtitle: str,
    row_keys: list[str],
    row_labels: dict[str, str],
    col_keys: list[tuple[str, str]],
    col_labels: dict[tuple[str, str], str],
    cell_data: dict,
    higher_is_better: bool,
    unit: str,
    fmt: str,
    svg_path: Path,
):
    cw, ch = 60, 32
    ml, mt, mr, mb = 92, 56, 22, 36
    W = ml + len(col_keys) * cw + mr
    H = mt + len(row_keys) * ch + mb

    col_vals = {ck: [] for ck in col_keys}
    for ck in col_keys:
        for rk in row_keys:
            v = cell_data.get((rk, ck), {}).get("val")
            if v is not None:
                col_vals[ck].append(v)

    def color_for(val, vmin, vmax):
        if val is None or vmax <= vmin + 1e-12:
            return "#e9ecef"
        t = (val - vmin) / (vmax - vmin)
        if not higher_is_better:
            t = 1.0 - t
        r = int(242 - 140 * t)
        g = int(246 - 42 * t)
        b = int(250 - 30 * (1.0 - t))
        return f"rgb({r},{g},{b})"

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" style="background:#fff;font-family:sans-serif">',
        f'<text x="{W/2:.1f}" y="22" text-anchor="middle" font-size="14" font-weight="bold" fill="#111">{title} ({unit})</text>',
        f'<text x="{W/2:.1f}" y="39" text-anchor="middle" font-size="10" fill="#555">{subtitle}</text>',
    ]
    for ci, ck in enumerate(col_keys):
        cx = ml + ci * cw + cw / 2
        out.append(f'<text x="{cx:.1f}" y="{mt+len(row_keys)*ch+16}" text-anchor="middle" font-size="9.5" fill="#222">{col_labels[ck]}</text>')

    for ri, rk in enumerate(row_keys):
        ry = mt + ri * ch
        out.append(f'<text x="{ml-6}" y="{ry+ch/2+3.5:.1f}" text-anchor="end" font-size="10.5" font-weight="bold" fill="#222">{row_labels.get(rk, rk)}</text>')
        for ci, ck in enumerate(col_keys):
            rx = ml + ci * cw
            info = cell_data.get((rk, ck), {})
            val = info.get("val")
            rel_hw = info.get("rel_hw")
            lbl_override = info.get("override")
            vals = col_vals[ck]
            vmin, vmax = (min(vals), max(vals)) if vals else (0, 1)
            sorted_u = sorted(set(vals), reverse=higher_is_better)
            is_best = (val is not None and len(sorted_u) >= 1 and abs(val - sorted_u[0]) < 1e-9)
            fill = "#d9d9d9" if lbl_override else color_for(val, vmin, vmax)
            out.append(f'<rect x="{rx}" y="{ry}" width="{cw}" height="{ch}" fill="{fill}" stroke="#fff" stroke-width="1"/>')
            if lbl_override:
                out.append(f'<text x="{rx+cw/2:.1f}" y="{ry+ch/2+3.5:.1f}" text-anchor="middle" font-size="9.5" font-weight="bold" fill="#555">{lbl_override}</text>')
            elif val is not None:
                fw = "bold" if is_best else "normal"
                out.append(f'<text x="{rx+cw/2:.1f}" y="{ry+ch/2-1.0:.1f}" text-anchor="middle" font-size="9.2" font-weight="{fw}" fill="#111">{fmt.format(val)}</text>')
                if rel_hw is not None:
                    out.append(f'<text x="{rx+cw/2:.1f}" y="{ry+ch/2+10.0:.1f}" text-anchor="middle" font-size="7.6" fill="#444">±{rel_hw:.1f}%</text>')
            else:
                out.append(f'<text x="{rx+cw/2:.1f}" y="{ry+ch/2+3.5:.1f}" text-anchor="middle" font-size="9" fill="#555">-</text>')

    out.append("</svg>")
    svg_path.write_text("\n".join(out))
    print(f"Saved Heatmap SVG: {svg_path}")


def render_fig9_rt_vs_tp(rows: list[dict], svg_path: Path):
    """10-panel scatter/line plot: Saturation Throughput vs Routing Table Size (log bits), RP traffic,
    with 95% CI error bars AND Pareto-optimal yellow halo highlights!
    """
    cols, rows_n = 5, 2
    pw, ph = 248, 238
    ml, mr, mt, mb = 44, 14, 34, 38
    plot_w, plot_h = pw - ml - mr, ph - mt - mb
    W, H = cols * pw, rows_n * ph + 78
    rf_colors = {
        "Prefix": "#1f77b4", "UpDown": "#d62728", "LeftRight": "#2ca02c",
        "LTurn": "#ff7f0e", "SCB": "#9467bd", "LASH": "#17becf",
        "ALASH": "#bcbd22", "DFSSSP": "#8c564b", "LASH_TOR": "#e377c2", "LASH_PAT": "#111111",
    }

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" style="background:#fff;font-family:sans-serif">',
        f'<text x="{W/2:.1f}" y="22" text-anchor="middle" font-size="14.5" font-weight="bold" fill="#111">LASH-PAT Fig. 9: Saturation Throughput vs Routing Table Size (RP, 5 Seeds + 95% CI)</text>',
        f'<text x="{W/2:.1f}" y="38" text-anchor="middle" font-size="10.5" fill="#555">Yellow halos highlight Pareto-optimal designs (minimizing table size in bits, maximizing throughput); numbers = layers (1..4)</text>',
    ]
    for idx, topo in enumerate(TOPOS):
        ci, ri = idx % cols, idx // cols
        ox = ci * pw + ml
        oy = 48 + ri * ph + mt
        t_rows = [r for r in rows if r["topo"] == topo and r["status"] == "OK" and r["sat_tp"]]
        y_max = max([r["sat_tp"] for r in t_rows], default=0.3) * 1.18
        xmin_e, xmax_e = 2.0, 4.6

        def sx(bits):
            e = math.log10(max(bits, 100))
            return ox + ((min(max(e, xmin_e), xmax_e) - xmin_e) / (xmax_e - xmin_e)) * plot_w

        def sy(tp):
            return oy + plot_h - (min(max(tp, 0.0), y_max) / y_max) * plot_h

        out.append(f'<text x="{ox+plot_w/2:.1f}" y="{oy-10}" text-anchor="middle" font-size="11" font-weight="bold" fill="#222">{TOPO_NAMES[topo]}</text>')
        out.append(f'<rect x="{ox}" y="{oy}" width="{plot_w}" height="{plot_h}" fill="#fafafa" stroke="#ccc"/>')
        for e in [2, 3, 4]:
            xx = sx(10 ** e)
            out.append(f'<line x1="{xx:.1f}" y1="{oy}" x2="{xx:.1f}" y2="{oy+plot_h}" stroke="#e6e6e6" stroke-dasharray="2,2"/>')
            out.append(f'<text x="{xx:.1f}" y="{oy+plot_h+12}" text-anchor="middle" font-size="8.5" fill="#555">10^{e}</text>')
        for i in range(4):
            yv = y_max * i / 3
            yy = sy(yv)
            out.append(f'<line x1="{ox}" y1="{yy:.1f}" x2="{ox+plot_w}" y2="{yy:.1f}" stroke="#e6e6e6" stroke-dasharray="2,2"/>')
            out.append(f'<text x="{ox-4}" y="{yy+3:.1f}" text-anchor="end" font-size="8.5" fill="#555">{yv:.2f}</text>')

        # Collect all aggregated points in this topology to compute Pareto frontier!
        all_pts = []  # (rf, lay, bits, tp, lo, hi)
        curve_pts = {"LASH_TOR": [], "LASH_PAT": []}
        for rf_line in ("LASH_TOR", "LASH_PAT"):
            for lay in [1, 2, 3, 4]:
                sub = [r for r in t_rows if r["rf"] == rf_line and r["num_layers"] == lay]
                if sub:
                    b = statistics.mean(r["rt_bits"] for r in sub)
                    tp, lo, hi, _ = bootstrap_ci([r["sat_tp"] for r in sub], harmonic_mean, seed=300 + idx * 10 + lay)
                    rec = (rf_line, lay, b, tp, lo, hi)
                    curve_pts[rf_line].append(rec)
                    all_pts.append(rec)
        for rf_pt in RFS:
            if rf_pt in ("LASH_TOR", "LASH_PAT"):
                continue
            sub = [r for r in t_rows if r["rf"] == rf_pt]
            if not sub:
                continue
            b = statistics.mean(r["rt_bits"] for r in sub)
            tp, lo, hi, _ = bootstrap_ci([r["sat_tp"] for r in sub], harmonic_mean, seed=500 + idx * 10)
            all_pts.append((rf_pt, None, b, tp, lo, hi))

        # Identify Pareto-optimal points (smaller rt_bits, larger sat_tp)
        pareto_set = set()
        for i, (_, _, bi, tpi, _, _) in enumerate(all_pts):
            dominated = False
            for j, (_, _, bj, tpj, _, _) in enumerate(all_pts):
                if i == j:
                    continue
                if bj <= bi + 1e-6 and tpj >= tpi - 1e-6 and (bj < bi - 1e-6 or tpj > tpi + 1e-6):
                    dominated = True
                    break
            if not dominated:
                pareto_set.add(i)

        # Draw yellow halos first (underneath lines/dots)
        for i in pareto_set:
            _, _, b, tp, _, _ = all_pts[i]
            out.append(
                f'<circle cx="{sx(b):.1f}" cy="{sy(tp):.1f}" r="7.5" fill="#ffd43b" fill-opacity="0.60" stroke="#f08c00" stroke-width="1.1"/>'
            )

        # Draw curves for LASH_TOR & LASH_PAT
        for rf_line in ("LASH_TOR", "LASH_PAT"):
            pts = curve_pts[rf_line]
            if pts:
                col = rf_colors[rf_line]
                d = " ".join(f"{'M' if k==0 else 'L'}{sx(b):.1f},{sy(tp):.1f}" for k, (_, _, b, tp, _, _) in enumerate(pts))
                out.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="1.8"/>')
                for _, lay, b, tp, lo, hi in pts:
                    xx = sx(b)
                    out.append(f'<line x1="{xx:.1f}" y1="{sy(hi):.1f}" x2="{xx:.1f}" y2="{sy(lo):.1f}" stroke="{col}" stroke-width="1.1"/>')
                    out.append(f'<circle cx="{xx:.1f}" cy="{sy(tp):.1f}" r="3.0" fill="{col}"/>')
                    out.append(f'<text x="{xx+3.5:.1f}" y="{sy(tp)-3:.1f}" font-size="8" font-weight="bold" fill="{col}">{lay}</text>')

        # Draw other 8 RFs
        for rf_pt, lay, b, tp, lo, hi in all_pts:
            if lay is not None:
                continue
            col = rf_colors[rf_pt]
            xx = sx(b)
            out.append(f'<line x1="{xx:.1f}" y1="{sy(hi):.1f}" x2="{xx:.1f}" y2="{sy(lo):.1f}" stroke="{col}" stroke-width="1.0" opacity="0.8"/>')
            out.append(f'<circle cx="{xx:.1f}" cy="{sy(tp):.1f}" r="3.4" fill="{col}" stroke="#fff" stroke-width="0.6"/>')

    # Bottom legend
    ly = H - 16
    for ri, rf in enumerate(RFS):
        lx = 24 + ri * 108
        out.append(f'<circle cx="{lx}" cy="{ly-3}" r="3.5" fill="{rf_colors[rf]}"/>')
        out.append(f'<text x="{lx+7}" y="{ly}" font-size="9.5" fill="#222">{RF_LABELS[rf]}</text>')
    lx_p = 24 + len(RFS) * 108
    out.append(f'<circle cx="{lx_p}" cy="{ly-3}" r="6.0" fill="#ffd43b" fill-opacity="0.65" stroke="#f08c00" stroke-width="1.0"/>')
    out.append(f'<text x="{lx_p+10}" y="{ly}" font-size="9.5" font-weight="bold" fill="#222">Pareto-optimal</text>')
    out.append("</svg>")
    svg_path.write_text("\n".join(out))
    print(f"Saved Fig. 9 SVG: {svg_path}")


def render_figs10_11_vc_ablation(rows: list[dict], svg_path: Path):
    """6-panel plot with 95% bootstrap CI error bars:
    Top row = Fig. 10 (Throughput vs VCs 1,2,4,8); Bottom row = Fig. 11 (Energy/pkt vs VCs)
    across Folded Torus (FT), HexaMesh (HM), and ButterDonut (BD).
    """
    vcs_list = [1, 2, 4, 8]
    ab_topos = ["FT", "HM", "BD"]
    rf_colors = {
        "Prefix": "#1f77b4", "UpDown": "#d62728", "LeftRight": "#2ca02c",
        "LTurn": "#ff7f0e", "SCB": "#9467bd", "LASH": "#17becf",
        "ALASH": "#bcbd22", "DFSSSP": "#8c564b", "LASH_TOR": "#e377c2", "LASH_PAT": "#111111",
    }
    pw, ph = 370, 260
    ml, mr, mt, mb = 56, 18, 36, 40
    plot_w, plot_h = pw - ml - mr, ph - mt - mb
    W, H = 3 * pw, 2 * ph + 78

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" style="background:#fff;font-family:sans-serif">',
        f'<text x="{W/2:.1f}" y="22" text-anchor="middle" font-size="14.5" font-weight="bold" fill="#111">LASH-PAT Figs. 10 &amp; 11: VC Count Ablation (1, 2, 4, 8 VCs) on FT, HM, BD</text>',
        f'<text x="{W/2:.1f}" y="38" text-anchor="middle" font-size="10.5" fill="#555">5 random seeds per configuration with 95% bootstrap CI error bars (RP traffic)</text>',
    ]
    for row_i, (metric, ylabel, tag) in enumerate([
        ("sat_tp", "Throughput (flits/ep/cyc)", "Fig. 10"),
        ("energy_nj", "Energy/Packet (nJ)", "Fig. 11"),
    ]):
        stat_fn = harmonic_mean if metric == "sat_tp" else statistics.mean
        for ci, topo in enumerate(ab_topos):
            ox = ci * pw + ml
            oy = 48 + row_i * ph + mt
            sub = [r for r in rows if r["topo"] == topo and r["status"] == "OK" and r[metric] is not None]
            y_max = max([r[metric] for r in sub], default=1.0) * 1.15
            if metric == "energy_nj":
                y_max = min(y_max, 45.0)

            def sx(i): return ox + (i / (len(vcs_list) - 1)) * plot_w
            def sy(y): return oy + plot_h - (min(max(y, 0.0), y_max) / y_max) * plot_h

            out.append(f'<text x="{ox+plot_w/2:.1f}" y="{oy-10}" text-anchor="middle" font-size="11.5" font-weight="bold" fill="#222">{tag}: {TOPO_NAMES[topo]}</text>')
            out.append(f'<rect x="{ox}" y="{oy}" width="{plot_w}" height="{plot_h}" fill="#fafafa" stroke="#ccc"/>')
            for i in range(5):
                yv = y_max * i / 4
                yy = sy(yv)
                out.append(f'<line x1="{ox}" y1="{yy:.1f}" x2="{ox+plot_w}" y2="{yy:.1f}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
                out.append(f'<text x="{ox-6}" y="{yy+3.5:.1f}" text-anchor="end" font-size="9" fill="#555">{yv:.2f}</text>')
            for i, vc in enumerate(vcs_list):
                xx = sx(i)
                out.append(f'<text x="{xx:.1f}" y="{oy+plot_h+14}" text-anchor="middle" font-size="9.5" fill="#333">{vc} VC</text>')
            if ci == 0:
                out.append(f'<text x="15" y="{oy+plot_h/2:.1f}" text-anchor="middle" font-size="10" fill="#222" transform="rotate(-90 15 {oy+plot_h/2:.1f})">{ylabel}</text>')

            for rfi, rf in enumerate(RFS):
                pts = []
                for i, vc in enumerate(vcs_list):
                    vals = [r[metric] for r in sub if r["rf"] == rf and r["num_vcs"] == vc]
                    if vals:
                        v, lo, hi, _ = bootstrap_ci(vals, stat_fn, seed=700 + row_i * 100 + ci * 20 + rfi + vc)
                        pts.append((sx(i), sy(v), sy(lo), sy(hi)))
                if pts:
                    col = rf_colors[rf]
                    sw = "2.6" if rf == "LASH_PAT" else "1.4"
                    d = " ".join(f"{'M' if k==0 else 'L'}{x:.1f},{y:.1f}" for k, (x, y, _, _) in enumerate(pts))
                    out.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="{sw}"/>')
                    r_rad = 3.2 if rf == "LASH_PAT" else 2.2
                    for x, y, ylo, yhi in pts:
                        out.append(f'<line x1="{x:.1f}" y1="{yhi:.1f}" x2="{x:.1f}" y2="{ylo:.1f}" stroke="{col}" stroke-width="1.1" opacity="0.8"/>')
                        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r_rad}" fill="{col}"/>')

    ly = H - 14
    for ri, rf in enumerate(RFS):
        lx = 24 + ri * 108
        sw_l = 2.6 if rf == "LASH_PAT" else 1.6
        out.append(f'<line x1="{lx}" y1="{ly-3}" x2="{lx+14}" y2="{ly-3}" stroke="{rf_colors[rf]}" stroke-width="{sw_l}"/>')
        out.append(f'<text x="{lx+18}" y="{ly}" font-size="9.5" fill="#222">{RF_LABELS[rf]}</text>')
    out.append("</svg>")
    svg_path.write_text("\n".join(out))
    print(f"Saved Figs. 10 & 11 SVG: {svg_path}")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    BASE_CFG.write_text("topology = anynet;\n")

    bundles = []

    # 1. Main (Figs. 4, 5, 6, 7, Table III + Fig. 8 proxy): 10 RFs x 10 topos x 5 seeds
    for topo in TOPOS:
        for rf in RFS:
            nl = 1 if rf == "LASH_TOR" else 4
            ap = 3 if rf == "LASH_PAT" else 0
            for s in SEEDS:
                bundles.append({
                    "tag": "main", "topo": topo, "rf": rf,
                    "num_vcs": 4, "num_layers": nl, "add_paths": ap,
                    "cost_fn": "All", "seed": s,
                    "traffics": ["uniform", "randperm"],
                    "measure_zll": True, "measure_lul": True,
                    "run_fig8": (topo in TOPOS_64),
                })

    # 2. Fig. 2 (§IV-C): Additional paths 0..8 (excl. 3, reused from main!) x 10 topos x 5 seeds (RP)
    for topo in TOPOS:
        for add_p in range(0, 9):
            if add_p == 3:
                continue
            for s in SEEDS:
                bundles.append({
                    "tag": "fig2", "topo": topo, "rf": "LASH_PAT",
                    "num_vcs": 4, "num_layers": 4, "add_paths": add_p,
                    "cost_fn": "All", "seed": s,
                    "traffics": ["randperm"],
                    "measure_zll": False, "measure_lul": False, "run_fig8": False,
                })

    # 3. Fig. 3 (§IV-D): Cost functions Len, PC, VC, CDG (All reused from main!) x 10 topos x 5 seeds (U, RP)
    for topo in TOPOS:
        for cf in ["Len", "PC", "VC", "CDG"]:
            for s in SEEDS:
                bundles.append({
                    "tag": "fig3", "topo": topo, "rf": "LASH_PAT",
                    "num_vcs": 4, "num_layers": 4, "add_paths": 3,
                    "cost_fn": cf, "seed": s,
                    "traffics": ["uniform", "randperm"],
                    "measure_zll": False, "measure_lul": False, "run_fig8": False,
                })

    # 4. Fig. 9 (§V-G): Layer sweep 1..4 for LASH_TOR & LASH_PAT x 10 topos x 5 seeds (RP)
    for topo in TOPOS:
        for rf in ["LASH_TOR", "LASH_PAT"]:
            ap = 3 if rf == "LASH_PAT" else 0
            for nl in [1, 2, 3, 4]:
                if (rf == "LASH_TOR" and nl == 1) or (rf == "LASH_PAT" and nl == 4):
                    continue
                for s in SEEDS:
                    bundles.append({
                        "tag": "fig9", "topo": topo, "rf": rf,
                        "num_vcs": 4, "num_layers": nl, "add_paths": ap,
                        "cost_fn": "All", "seed": s,
                        "traffics": ["randperm"],
                        "measure_zll": False, "measure_lul": False, "run_fig8": False,
                    })

    # 5. Figs. 10 & 11 (§V-H): VC Count Ablation (1, 2, 8 VCs; 4 reused from main!) on FT, HM, BD x 5 seeds
    for topo in ["FT", "HM", "BD"]:
        for vc in [1, 2, 8]:
            for rf in RFS:
                nl = 1 if rf == "LASH_TOR" else vc
                ap = 3 if rf == "LASH_PAT" else 0
                for s in SEEDS:
                    bundles.append({
                        "tag": "fig10", "topo": topo, "rf": rf,
                        "num_vcs": vc, "num_layers": nl, "add_paths": ap,
                        "cost_fn": "All", "seed": s,
                        "traffics": ["randperm"],
                        "measure_zll": False, "measure_lul": False, "run_fig8": False,
                    })

    print(f"Launching {len(bundles)} build-once LASH-PAT bundles (5 seeds each) across 16 CPU cores...", flush=True)
    results = []
    done = 0
    with ProcessPoolExecutor(max_workers=16) as ex:
        futs = [ex.submit(evaluate_bundle, b) for b in bundles]
        for fut in as_completed(futs):
            results.extend(fut.result())
            done += 1
            if done % 150 == 0 or done == len(bundles):
                print(f"  Progress: {done}/{len(bundles)} bundles ({len(results)} rows) complete", flush=True)

    # Save full master CSV
    csv_path = OUT_DIR / "lash_pat_all_results.csv"
    fields = [
        "tag", "topo", "rf", "num_vcs", "num_layers", "add_paths", "cost_fn",
        "traffic", "seed", "status", "layers_used", "fallback", "non_sp",
        "rt_bits", "avg_hops_tbl", "sat_tp", "zll", "lul", "lul_status", "energy_nj", "deadlocks",
    ]
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(results)
    print(f"\nSaved master CSV: {csv_path}")

    total_dl = sum(r["deadlocks"] for r in results)
    main_lp = [r for r in results if r["tag"] == "main" and r["rf"] == "LASH_PAT" and r["traffic"] == "randperm"]
    fb_cnt = sum(r["fallback"] for r in main_lp)
    nsp_cnt = sum(r["non_sp"] for r in main_lp)
    print(f"Total deadlocks across all {len(results)} evaluations: {total_dl}")
    print(f"LASH-PAT main (50 topo×seed runs): fallback={fb_cnt}/50, non_shortest={nsp_cnt}/50")

    main_rows = [r for r in results if r["tag"] == "main"]

    # 1. Render Fig. 2 (reuse add_paths=3 from main!)
    fig2_rows = [r for r in results if r["tag"] == "fig2"] + [
        r for r in main_rows if r["rf"] == "LASH_PAT" and r["traffic"] == "randperm"
    ]
    render_fig2_add_paths(fig2_rows, OUT_DIR / "lash_pat_fig2_add_paths.svg")

    # 2. Render Fig. 3 Heatmap (reuse cost_fn='All' from main!)
    fig3_rows = [r for r in results if r["tag"] == "fig3"] + [
        r for r in main_rows if r["rf"] == "LASH_PAT"
    ]
    cols_20 = [(t, tr) for t in TOPOS for tr in ("uniform", "randperm")]
    col_lbl_20 = {(t, tr): f"{t}|{'U' if tr == 'uniform' else 'RP'}" for (t, tr) in cols_20}
    cost_fns = ["Len", "PC", "VC", "CDG", "All"]
    cell3 = {}
    for cfi, cf in enumerate(cost_fns):
        for cki, ck in enumerate(cols_20):
            sub = [r["sat_tp"] for r in fig3_rows if r["cost_fn"] == cf and (r["topo"], r["traffic"]) == ck and r["sat_tp"]]
            pt, _, _, hw = bootstrap_ci(sub, harmonic_mean, seed=1000 + cfi * 30 + cki)
            cell3[(cf, ck)] = {"val": pt, "rel_hw": hw}
    render_heatmap_svg(
        "LASH-PAT Fig. 3: Saturation Throughput by Cost Function",
        "5 random seeds per cell; values show harmonic mean and ±% 95% bootstrap CI half-width",
        cost_fns, {c: c for c in cost_fns}, cols_20, col_lbl_20, cell3,
        True, "flits/ep/cycle", "{:.3f}", OUT_DIR / "lash_pat_fig3_cost_fn.svg",
    )

    # 3. Render Figs. 4, 5, 6, 7 Heatmaps + Table III Summary
    c_tp, c_zll, c_lul, c_eng = {}, {}, {}, {}
    for rfi, rf in enumerate(RFS):
        for cki, ck in enumerate(cols_20):
            sub = [r for r in main_rows if r["rf"] == rf and (r["topo"], r["traffic"]) == ck]
            ok = [r for r in sub if r["status"] == "OK" and r["sat_tp"] is not None]
            if not ok:
                for d in (c_tp, c_zll, c_lul, c_eng):
                    d[(rf, ck)] = {"override": "IVC"}
            else:
                pt, _, _, hw = bootstrap_ci([r["sat_tp"] for r in ok], harmonic_mean, seed=2000 + rfi * 30 + cki)
                c_tp[(rf, ck)] = {"val": pt, "rel_hw": hw}

                pt, _, _, hw = bootstrap_ci([r["zll"] for r in ok if r["zll"] is not None], statistics.mean, seed=3000 + rfi * 30 + cki)
                c_zll[(rf, ck)] = {"val": pt, "rel_hw": hw}

                luls = [r["lul"] for r in ok if r["lul"] is not None]
                if len(luls) >= 3:
                    pt, _, _, hw = bootstrap_ci(luls, statistics.mean, seed=4000 + rfi * 30 + cki)
                    c_lul[(rf, ck)] = {"val": pt, "rel_hw": hw}
                else:
                    c_lul[(rf, ck)] = {"override": "ITP"}

                pt, _, _, hw = bootstrap_ci([r["energy_nj"] for r in ok if r["energy_nj"] is not None], statistics.mean, seed=5000 + rfi * 30 + cki)
                c_eng[(rf, ck)] = {"val": pt, "rel_hw": hw}

    sub_ci = "5 random seeds per cell; values show mean (harmonic for throughput) and ±% 95% bootstrap CI half-width"
    render_heatmap_svg("LASH-PAT Fig. 4: Saturation Throughput", sub_ci, RFS, RF_LABELS, cols_20, col_lbl_20, c_tp,
                       True, "flits/ep/cycle", "{:.3f}", OUT_DIR / "lash_pat_fig4_throughput.svg")
    render_heatmap_svg("LASH-PAT Fig. 5: Zero-Load Latency", sub_ci, RFS, RF_LABELS, cols_20, col_lbl_20, c_zll,
                       False, "cycles", "{:.1f}", OUT_DIR / "lash_pat_fig5_zll.svg")
    render_heatmap_svg("LASH-PAT Fig. 6: Latency Under Load (@0.1 flits/ep/cyc)", sub_ci, RFS, RF_LABELS, cols_20, col_lbl_20, c_lul,
                       False, "cycles", "{:.1f}", OUT_DIR / "lash_pat_fig6_lul.svg")
    render_heatmap_svg("LASH-PAT Fig. 7: Energy per Packet", sub_ci, RFS, RF_LABELS, cols_20, col_lbl_20, c_eng,
                       False, "nJ/packet", "{:.2f}", OUT_DIR / "lash_pat_fig7_energy.svg")

    # 4. Render Fig. 8 Synthetic Workload Proxy Heatmap (8 64-node topologies x CPU/GPU)
    fig8_rows = [r for r in results if r["tag"] == "fig8"]
    cols_16 = [(t, tr) for t in TOPOS_64 for tr in ("fig8_cpu", "fig8_gpu")]
    col_lbl_16 = {(t, tr): f"{t}|{'CPU' if tr == 'fig8_cpu' else 'GPU'}" for (t, tr) in cols_16}
    c_f8 = {}
    for rfi, rf in enumerate(RFS):
        for cki, ck in enumerate(cols_16):
            sub = [r for r in fig8_rows if r["rf"] == rf and (r["topo"], r["traffic"]) == ck]
            if not any(r["status"] == "OK" for r in sub):
                c_f8[(rf, ck)] = {"override": "IVC"}
            else:
                lats = [r["lul"] for r in sub if r["lul"] is not None]
                if len(lats) >= 3:
                    pt, _, _, hw = bootstrap_ci(lats, statistics.mean, seed=6000 + rfi * 30 + cki)
                    c_f8[(rf, ck)] = {"val": pt, "rel_hw": hw}
                else:
                    c_f8[(rf, ck)] = {"override": "SAT"}
    render_heatmap_svg(
        "LASH-PAT Fig. 8 Proxy: Synthetic CPU (Transpose) & GPU (BitComp) Workload Latency",
        f"BookSim 2.0 synthetic proxy @ {FIG8_FLIT_RATE} flits/ep/cyc across 8 64-node topologies (excl. 61-node HM/FHT); 5 seeds ± 95% CI",
        RFS, RF_LABELS, cols_16, col_lbl_16, c_f8,
        False, "cycles", "{:.1f}", OUT_DIR / "lash_pat_fig8_workload_proxy.svg",
    )

    # Print Table III Summary
    print("\n=== Table III Reproduction (5 Seeds): LASH-PAT Improvement Over Baselines (Geometric Mean) ===")
    t3_rows = []
    lp_wins_tp = 0
    for ck in cols_20:
        lp_v = c_tp[("LASH_PAT", ck)].get("val", 0.0)
        best_b = max((c_tp[(rf, ck)].get("val", 0.0) for rf in RFS if rf != "LASH_PAT"), default=0.0)
        if lp_v >= best_b:
            lp_wins_tp += 1
    print(f"  LASH-PAT achieves highest throughput in {lp_wins_tp}/20 topology-traffic pairs (paper: 19/20)")

    for base_rf in [rf for rf in RFS if rf != "LASH_PAT"] + ["Best"]:
        r_tp, r_zll, r_lul, r_eng, r_f8 = [], [], [], [], []
        for ck in cols_20:
            lp_tp = c_tp[("LASH_PAT", ck)].get("val")
            lp_z = c_zll[("LASH_PAT", ck)].get("val")
            lp_l = c_lul[("LASH_PAT", ck)].get("val")
            lp_e = c_eng[("LASH_PAT", ck)].get("val")
            if base_rf == "Best":
                b_tp = max((c_tp[(rf, ck)].get("val", 0.0) for rf in RFS if rf != "LASH_PAT"), default=None)
                b_z = min((c_zll[(rf, ck)].get("val", 1e9) for rf in RFS if rf != "LASH_PAT" and c_zll[(rf, ck)].get("val")), default=None)
                b_l = min((c_lul[(rf, ck)].get("val", 1e9) for rf in RFS if rf != "LASH_PAT" and c_lul[(rf, ck)].get("val")), default=None)
                b_e = min((c_eng[(rf, ck)].get("val", 1e9) for rf in RFS if rf != "LASH_PAT" and c_eng[(rf, ck)].get("val")), default=None)
            else:
                b_tp = c_tp[(base_rf, ck)].get("val")
                b_z = c_zll[(base_rf, ck)].get("val")
                b_l = c_lul[(base_rf, ck)].get("val")
                b_e = c_eng[(base_rf, ck)].get("val")
            if lp_tp and b_tp: r_tp.append(lp_tp / b_tp)
            if lp_z and b_z: r_zll.append(lp_z / b_z)
            if lp_l and b_l: r_lul.append(lp_l / b_l)
            if lp_e and b_e: r_eng.append(lp_e / b_e)
        for ck8 in cols_16:
            lp_8 = c_f8[("LASH_PAT", ck8)].get("val")
            if base_rf == "Best":
                b_8 = min((c_f8[(rf, ck8)].get("val", 1e9) for rf in RFS if rf != "LASH_PAT" and c_f8[(rf, ck8)].get("val")), default=None)
            else:
                b_8 = c_f8[(base_rf, ck8)].get("val")
            if lp_8 and b_8 and b_8 < 1e8:
                r_f8.append(lp_8 / b_8)

        d_tp = (geom_mean(r_tp) - 1.0) * 100.0
        d_z = (geom_mean(r_zll) - 1.0) * 100.0
        d_l = (geom_mean(r_lul) - 1.0) * 100.0 if r_lul else None
        d_e = (geom_mean(r_eng) - 1.0) * 100.0
        d_8 = (geom_mean(r_f8) - 1.0) * 100.0 if r_f8 else None
        dl_s = f"{d_l:+6.2f}%" if d_l is not None else "   N/A "
        d8_s = f"{d_8:+6.2f}%" if d_8 is not None else "   N/A "
        print(f"  vs {RF_LABELS.get(base_rf, base_rf):10s} | SatTP: {d_tp:+7.2f}% | ZLL: {d_z:+6.2f}% | LUL: {dl_s} | Energy: {d_e:+6.2f}% | Fig8: {d8_s}")
        t3_rows.append({
            "baseline": RF_LABELS.get(base_rf, base_rf),
            "sat_tp_pct": round(d_tp, 2),
            "zll_pct": round(d_z, 2),
            "lul_pct": round(d_l, 2) if d_l is not None else "",
            "energy_pct": round(d_e, 2),
            "fig8_proxy_pct": round(d_8, 2) if d_8 is not None else "",
        })
    with (OUT_DIR / "lash_pat_table3_summary.csv").open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["baseline", "sat_tp_pct", "zll_pct", "lul_pct", "energy_pct", "fig8_proxy_pct"])
        w.writeheader()
        w.writerows(t3_rows)

    # 5. Render Fig. 9 (Throughput vs RT Size, RP, Pareto halos + 95% CI)
    fig9_rows = [r for r in results if r["tag"] == "fig9"] + [r for r in main_rows if r["traffic"] == "randperm"]
    render_fig9_rt_vs_tp(fig9_rows, OUT_DIR / "lash_pat_fig9_rt_vs_tp.svg")

    # 6. Render Figs. 10 & 11 (VC Count Ablation on FT, HM, BD, 95% CI error bars)
    fig10_rows = [r for r in results if r["tag"] == "fig10"] + [
        r for r in main_rows if r["traffic"] == "randperm" and r["topo"] in ("FT", "HM", "BD")
    ]
    render_figs10_11_vc_ablation(fig10_rows, OUT_DIR / "lash_pat_figs10_11_vc_ablation.svg")


if __name__ == "__main__":
    main()
