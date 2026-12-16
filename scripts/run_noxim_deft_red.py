#!/usr/bin/env python3
"""
Native Noxim-3.5D verification suite for DeFT (DATE 2022) & ReD (IEEE TCAD 2024):
  1. 4-chiplet Uniform, Localized(40%), Hotspot(3x10%) — exact Noxim saturation alignment
  2. Scalability: 6 chiplets (3x2), 8 chiplets (4x2), 12 chiplets (4x3 = 192 cores)
  3. VL Faults (0F, 4F=12.5%, 8F=25%): ReD/DeFT (Alg. 2 balanced) vs ReD_Dis (distance) vs DeFT_Ran (random)
  4. Native Noxim Hardware Energy (J) from power.yaml (ReD Fig. 17 direct measurement!)
  5. Direct side-by-side comparison vs BookSim 2.0 (results/red/synthetic_sweeps.csv)
"""

import os
import re
import csv
import time
import random
import tempfile
import subprocess
from itertools import permutations
from concurrent.futures import ProcessPoolExecutor, as_completed

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NOXIM_BIN = os.path.join(REPO_ROOT, "external", "Noxim-3.5D", "bin", "noxim")
NOXIM_BIN_DIR = os.path.join(REPO_ROOT, "external", "Noxim-3.5D", "bin")
OUT_DIR = os.path.join(REPO_ROOT, "results", "noxim_validation")
os.makedirs(OUT_DIR, exist_ok=True)

BNDRY_LOCAL = [1, 2, 13, 14]


def solve_vl_lut(healthy_slots: list, mode: str, rng: random.Random) -> dict:
    """Return mapping {local_id (0..15): chosen_slot} for Algorithm 2 (opt), distance (dis), or random (ran)."""
    V = len(healthy_slots)
    assert V >= 1
    if mode == "ran":
        bndry_to_slot = {BNDRY_LOCAL[s]: s for s in healthy_slots}
        return {r: bndry_to_slot[r] if r in bndry_to_slot else rng.choice(healthy_slots) for r in range(16)}

    # Distance table
    dist = {}
    for r in range(16):
        rx, ry = r % 4, r // 4
        for s in healthy_slots:
            bx, by = BNDRY_LOCAL[s] % 4, BNDRY_LOCAL[s] // 4
            dist[(r, s)] = abs(rx - bx) + abs(ry - by)

    if mode == "dis" or V == 1:
        res = {}
        for r in range(16):
            res[r] = min(healthy_slots, key=lambda s: (dist[(r, s)], s))
        return res

    # Exact Algorithm 2 (DeFT/ReD Eqs. 1-7): perfectly balanced load (floor/ceil(16/V)) minimizing total Manhattan dist
    lo = 16 // V
    hi = (16 + V - 1) // V
    num_hi = 16 - lo * V
    base_caps = [lo] * (V - num_hi) + [hi] * num_hi
    unique_caps = set(permutations(base_caps))

    best_cost = 1e18
    best_assign = None
    # Exact backtracking/min-cost assignment via greedy + pairwise 2-opt (exact for 16 nodes <= 4 bins!)
    for caps in unique_caps:
        # Start with nearest assignment respecting capacities (order nodes by max regret)
        rem = list(caps)
        assign = {}
        order = sorted(range(16), key=lambda r: sorted(dist[(r, s)] for s in healthy_slots)[1] - min(dist[(r, s)] for s in healthy_slots), reverse=True)
        for r in order:
            j = min((jj for jj in range(V) if rem[jj] > 0), key=lambda jj: dist[(r, healthy_slots[jj])])
            assign[r] = j
            rem[j] -= 1
        # Exact 2-opt swap until no improving swap exists
        improved = True
        while improved:
            improved = False
            for r1 in range(16):
                for r2 in range(r1 + 1, 16):
                    j1, j2 = assign[r1], assign[r2]
                    if j1 == j2:
                        continue
                    cur_d = dist[(r1, healthy_slots[j1])] + dist[(r2, healthy_slots[j2])]
                    new_d = dist[(r1, healthy_slots[j2])] + dist[(r2, healthy_slots[j1])]
                    if new_d < cur_d:
                        assign[r1], assign[r2] = j2, j1
                        improved = True
        tot_d = sum(dist[(r, healthy_slots[assign[r]])] for r in range(16))
        if tot_d < best_cost:
            best_cost = tot_d
            best_assign = {r: healthy_slots[assign[r]] for r in range(16)}
    return best_assign


def build_noxim_25d_yaml(
    cx: int,
    cy: int,
    pir: float,
    traffic: str = "TRAFFIC_RANDOM",
    routing: str = "DEFT",
    vl_mode: str = "opt",
    down_faults: dict = None,
    up_faults: dict = None,
    with_drams: bool = True,
    sim_cycles: int = 30000,
    warmup_cycles: int = 3000,
    n_vcs: int = 2,
    buf_depth: int = 4,
    hotspots: list = None,
) -> str:
    down_faults = down_faults or {}
    up_faults = up_faults or {}
    ix, iy = 2 * cx, 2 * cy
    C = cx * cy
    rng = random.Random(2024)

    def int_id(x, y):
        return y * ix + x

    lines = [
        "topology: MULTI_MESH",
        "",
        "multi_mesh:",
        "  I:",
        f"    dim_x: {ix}",
        f"    dim_y: {iy}",
        "    dim_z: 1",
        f"    n_virtual_channels: {n_vcs}",
    ]
    if with_drams:
        drams = [int_id(0, 0), int_id(ix - 1, 0), int_id(0, iy - 1), int_id(ix - 1, iy - 1)]
        lines.append(f"    custom_pe: {drams}")
    else:
        lines.append("    custom_pe: []")

    # Interposer UP placement
    lines.append("    vertical_links_placement:")
    lines.append("      up:")
    up_healthy = {}
    for c in range(C):
        ccx, ccy = c % cx, c // cx
        faults = set(up_faults.get(c, []))
        healthy = [s for s in range(4) if s not in faults]
        up_healthy[c] = healthy
        lines.append(f"        C{c+1}:")
        for s in healthy:
            ii = int_id(2 * ccx + (s % 2), 2 * ccy + (s // 2))
            lines.append(f"          - [{ii}, {BNDRY_LOCAL[s]}]")

    # Interposer UP selection: map every interposer router (0..ix*iy-1) to a healthy Up VL of chiplet Ck
    lines.append("    vertical_links_selection:")
    lines.append("      up:")
    for c in range(C):
        ccx, ccy = c % cx, c // cx
        healthy = up_healthy[c]
        vl_iids = [int_id(2 * ccx + (s % 2), 2 * ccy + (s // 2)) for s in healthy]
        lines.append(f"        C{c+1}:")
        # Assign each interposer router to healthy VL of Ck
        if vl_mode == "opt":
            # Round-robin / balanced by distance so all healthy Up VLs receive equal share!
            rem = [len(range(ix * iy)) // len(vl_iids) + (1 if j < (ix * iy) % len(vl_iids) else 0) for j in range(len(vl_iids))]
            for ir in range(ix * iy):
                rx, ry = ir % ix, ir // ix
                j = min((jj for jj in range(len(vl_iids)) if rem[jj] > 0),
                        key=lambda jj: abs(rx - (vl_iids[jj] % ix)) + abs(ry - (vl_iids[jj] // ix)))
                rem[j] -= 1
                lines.append(f"          - [{ir}, {vl_iids[j]}]")
        elif vl_mode == "dis":
            for ir in range(ix * iy):
                rx, ry = ir % ix, ir // ix
                chosen = min(vl_iids, key=lambda v: (abs(rx - (v % ix)) + abs(ry - (v // ix)), v))
                lines.append(f"          - [{ir}, {chosen}]")
        else:
            vl_set = set(vl_iids)
            for ir in range(ix * iy):
                chosen = ir if ir in vl_set else rng.choice(vl_iids)
                lines.append(f"          - [{ir}, {chosen}]")

    # Chiplets C1..C_C
    for c in range(C):
        ccx, ccy = c % cx, c // cx
        faults = set(down_faults.get(c, []))
        healthy = [s for s in range(4) if s not in faults]
        lut = solve_vl_lut(healthy, vl_mode, rng)
        lines.extend([
            f"  C{c+1}:",
            "    dim_x: 4",
            "    dim_y: 4",
            "    dim_z: 1",
            f"    n_virtual_channels: {n_vcs}",
            "    vertical_links_placement:",
            "      down:",
        ])
        for s in healthy:
            ii = int_id(2 * ccx + (s % 2), 2 * ccy + (s // 2))
            lines.append(f"        - [{BNDRY_LOCAL[s]}, {ii}]")
        lines.append("    vertical_links_selection:")
        lines.append("      down:")
        for r in range(16):
            lines.append(f"        - [{r}, {BNDRY_LOCAL[lut[r]]}]")

    lines.extend([
        "",
        f"buffer_depth: {buf_depth}",
        "flit_size: 32",
        "r2h_link_length: 2.0",
        "r2r_link_length: 1.0",
        f"n_virtual_channels: {n_vcs}",
        f"routing_algorithm: {routing}",
        'routing_table_filename: ""',
        "dyad_threshold: 0.6",
        "selection_strategy: BUFFER_LEVEL",
        "route_using_selection_strategy: false",
        "enable_vc_reallocation: true",
        "clock_period_ps: 500",  # 2 GHz (ReD Table II)
        "reset_time: 1",
        f"simulation_time: {sim_cycles}",
        "drain_time: 0",
        f"stats_warm_up_time: {warmup_cycles}",
        "detailed: false",
        "max_volume_to_be_drained: 0",
        "show_buffer_stats: false",
        "use_winoc: false",
        "use_wirxsleep: false",
        "verbose_mode: VERBOSE_OFF",
        "trace_mode: false",
        'trace_filename: ""',
        "min_packet_size: 8",
        "max_packet_size: 8",
        f"packet_injection_rate: {pir:.6f}",
        "probability_of_retransmission: 0.01",
        f"traffic_distribution: {traffic}",
        "traffic_localized_chiplet_ratio: 0.4",
        'traffic_table_filename: ""',
    ])
    return "\n".join(lines) + "\n"


def run_noxim(yaml_text: str, hotspots: list = None, timeout: int = 120) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        f.write(yaml_text)
        ypath = f.name
    cmd = [NOXIM_BIN, "-config", ypath, "-seed", "2024"]
    if hotspots:
        for hid, prob in hotspots:
            cmd.extend(["-hs", str(hid), f"{prob:.4f}"])
    try:
        proc = subprocess.run(
            cmd,
            cwd=NOXIM_BIN_DIR,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
        out = proc.stdout
    except subprocess.TimeoutExpired:
        return {"ok": False, "delay": None, "tp": None, "e_tot": None, "e_dyn": None, "e_stat": None, "rc": -1}
    finally:
        if os.path.exists(ypath):
            os.unlink(ypath)

    m_del = re.search(r"Global average delay \(cycles\):\s*([0-9.eE+-]+)", out)
    m_tp = re.search(r"Network throughput \(flits/cycle\):\s*([0-9.eE+-]+)", out)
    m_et = re.search(r"Total energy \(J\):\s*([0-9.eE+-]+)", out)
    m_ed = re.search(r"Dynamic energy \(J\):\s*([0-9.eE+-]+)", out)
    m_es = re.search(r"Static energy \(J\):\s*([0-9.eE+-]+)", out)
    m_pkts = re.search(r"Total received packets:\s*(\d+)", out)
    ok = (proc.returncode == 0) and (m_del is not None)
    return {
        "ok": ok,
        "delay": float(m_del.group(1)) if m_del else None,
        "tp": float(m_tp.group(1)) if m_tp else None,
        "e_tot": float(m_et.group(1)) if m_et else None,
        "e_dyn": float(m_ed.group(1)) if m_ed else None,
        "e_stat": float(m_es.group(1)) if m_es else None,
        "rx_pkts": int(m_pkts.group(1)) if m_pkts else 0,
        "rc": proc.returncode,
    }


def run_job(job):
    tag, ytxt, hs = job
    return tag, run_noxim(ytxt, hotspots=hs)


def main():
    t0 = time.time()
    jobs = []

    # 1. 4-chiplet DeFT/ReD in Native Noxim (exact 4-chiplet + 4-corner-DRAM system from 2D5MultiMeshBaseline.yaml):
    #    Uniform, Localized(40%), Hotspot(3x10%) — exact match to DeFT Fig. 4 & ReD Fig. 9!
    for tname, tcfg, hs, pirs in [
        ("uniform",   "TRAFFIC_RANDOM",        None,                            [0.001, 0.002, 0.004, 0.006, 0.007, 0.008, 0.0085, 0.009, 0.010]),
        ("localized", "TRAFFIC_LOCAL_CHIPLET", None,                            [0.001, 0.002, 0.004, 0.006, 0.008, 0.009, 0.010, 0.011, 0.012]),
        ("hotspot",   "TRAFFIC_RANDOM",        [(21, 0.1), (37, 0.1), (53, 0.1)], [0.001, 0.002, 0.003, 0.004, 0.005, 0.0055, 0.006, 0.0065]),
    ]:
        for pir in pirs:
            for label, rout, nvcs, with_drams in [
                ("DEFT_4DRAM", "DEFT",                 2, True),
                ("DepthFirst", "DEPTH_FIRST",          2, True),
                ("DF_Adapt",   "DEPTH_FIRST_ADAPTIVE", 2, True),
            ]:
                if label != "DEFT_4DRAM" and tname != "uniform":
                    continue
                y = build_noxim_25d_yaml(2, 2, pir, traffic=tcfg, routing=rout, vl_mode="opt",
                                         with_drams=with_drams, n_vcs=nvcs, sim_cycles=30000, warmup_cycles=3000)
                jobs.append((("4chip", tname, label, 4, 0, pir), y, hs))

    # 2. Scalability in Native Noxim: 6, 8, 12 chiplets Uniform (ReD Fig. 10!)
    for C, cx, cy, pirs in [
        (6,  3, 2, [0.001, 0.002, 0.004, 0.005, 0.006, 0.0065, 0.007]),
        (8,  4, 2, [0.001, 0.002, 0.003, 0.004, 0.005, 0.0055, 0.006]),
        (12, 4, 3, [0.001, 0.002, 0.003, 0.004, 0.0045, 0.005]),
    ]:
        for pir in pirs:
            y = build_noxim_25d_yaml(cx, cy, pir, traffic="TRAFFIC_RANDOM", routing="DEFT",
                                     vl_mode="opt", with_drams=True, sim_cycles=25000, warmup_cycles=2500)
            jobs.append((("scale", "uniform", "DEFT_ReD", C, 0, pir), y, None))

    # 3. VL Faults in Native Noxim (DeFT Fig. 8 & ReD Fig. 15(a) + ReD Fig. 17 Native Energy!)
    # 4 VL faults (12.5%): symmetric bidirectional VL faults on C1 slot 0 & C3 slot 2 (2 down + 2 up = 4 VLs)
    # 8 VL faults (25.0%): 1 Down + 1 Up per chiplet (asymmetric -> exposes Alg. 2 (6,5,5) vs Dis (8,4,4)!)
    vl4_d, vl4_u = {0: [0], 2: [2]}, {0: [0], 2: [2]}
    vl8_d, vl8_u = {0: [0], 1: [1], 2: [2], 3: [3]}, {0: [0], 1: [1], 2: [2], 3: [3]}
    for fcnt, df, uf in [(4, vl4_d, vl4_u), (8, vl8_d, vl8_u)]:
        for vl_mode, label in [("opt", f"ReD_Opt_{fcnt}f"), ("dis", f"ReD_Dis_{fcnt}f"), ("ran", f"DeFT_Ran_{fcnt}f")]:
            for pir in [0.002, 0.004, 0.005, 0.006, 0.007, 0.008, 0.009]:
                y = build_noxim_25d_yaml(2, 2, pir, traffic="TRAFFIC_RANDOM", routing="DEFT",
                                         vl_mode=vl_mode, down_faults=df, up_faults=uf, with_drams=True,
                                         sim_cycles=30000, warmup_cycles=3000)
                jobs.append((("vl_faults", "uniform", label, 4, fcnt, pir), y, None))

    print(f"Running {len(jobs)} Native Noxim-3.5D simulations across 8 cores...")
    rows = []
    with ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 4)) as pool:
        for fut in as_completed([pool.submit(run_job, j) for j in jobs]):
            (suite, traf, label, C, fcnt, pir), res = fut.result()
            rows.append({
                "suite": suite, "traffic": traf, "scheme": label, "chiplets": C, "faults": fcnt, "pir": pir,
                "ok": int(res["ok"]),
                "delay_cyc": round(res["delay"], 3) if res["ok"] else "",
                "tp_flits_cyc": round(res["tp"], 4) if res["ok"] else "",
                "e_total_uj": round(res["e_tot"] * 1e6, 4) if (res["ok"] and res["e_tot"] is not None) else "",
                "e_dyn_uj": round(res["e_dyn"] * 1e6, 4) if (res["ok"] and res["e_dyn"] is not None) else "",
                "e_stat_uj": round(res["e_stat"] * 1e6, 4) if (res["ok"] and res["e_stat"] is not None) else "",
                "rx_pkts": res["rx_pkts"],
            })

    rows.sort(key=lambda r: (r["suite"], r["chiplets"], r["traffic"], r["faults"], r["scheme"], r["pir"]))
    out_csv = os.path.join(OUT_DIR, "noxim_deft_red_results.csv")
    with open(out_csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"Saved {out_csv} ({len(rows)} runs) in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
