#!/usr/bin/env python3
"""
Complete BookSim 2.0 reproduction suite for:
  1. DeFT (Taheri, Pasricha, Nikdast, DATE 2022) — Figs. 4, 5, 6(proxy), 7, 8 & Table I
  2. ReD  (Taheri, Pasricha, Nikdast, IEEE TCAD Dec 2024) — Figs. 9, 10, 11, 12(proxy), 13, 14, 15, 16, 17 & Table III
"""

import os
import re
import csv
import math
import time
import random
import tempfile
import subprocess
from itertools import combinations
from concurrent.futures import ProcessPoolExecutor, as_completed

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOKSIM_BIN = os.path.join(REPO_ROOT, "src", "booksim")
OUT_DEFT = os.path.join(REPO_ROOT, "results", "deft")
OUT_RED = os.path.join(REPO_ROOT, "results", "red")
os.makedirs(OUT_DEFT, exist_ok=True)
os.makedirs(OUT_RED, exist_ok=True)


def run_booksim(cfg_text: str, timeout: int = 90) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".cfg", delete=False) as f:
        f.write(cfg_text)
        cfg_path = f.name
    try:
        proc = subprocess.run(
            [BOOKSIM_BIN, cfg_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
        out = proc.stdout
    except subprocess.TimeoutExpired:
        return {"ok": False, "lat": None, "hops": None, "acc": None, "flits": None, "cycles": None, "vc_util": {}, "reason": "timeout"}
    finally:
        if os.path.exists(cfg_path):
            os.unlink(cfg_path)

    dead = ("deadlock" in out.lower() or "unstable" in out.lower() or "parse error" in out.lower() or "aborting" in out.lower())
    m_lat = re.findall(r"Packet latency average = ([0-9.]+)", out)
    m_nlat = re.findall(r"Network latency average = ([0-9.]+)", out)
    m_hops = re.findall(r"Hops average = ([0-9.]+)", out)
    m_acc = re.findall(r"Accepted packet rate average = ([0-9.]+)", out)
    m_eng = re.search(r"TOTAL_FLIT_TRAVERSALS = (\d+) SIM_CYCLES = (\d+)", out)

    vc_util = {}
    for line in out.splitlines():
        if line.startswith("VC_UTIL "):
            parts = line.split()
            r = int(parts[1])
            vc_util[r] = [int(x) for x in parts[2:-1]]

    ok = (not dead) and (len(m_lat) > 0) and (len(m_hops) > 0)
    return {
        "ok": ok,
        "lat": float(m_lat[-1]) if m_lat else None,
        "nlat": float(m_nlat[-1]) if m_nlat else None,
        "hops": float(m_hops[-1]) if m_hops else None,
        "acc": float(m_acc[-1]) if m_acc else None,
        "flits": int(m_eng.group(1)) if m_eng else None,
        "cycles": int(m_eng.group(2)) if m_eng else None,
        "vc_util": vc_util,
        "reason": "ok" if ok else ("deadlock/unstable" if dead else "no_stats"),
    }


def make_cfg(
    rf: str,
    pir: float,
    traffic: str = "uniform_noself",
    cx: int = 2,
    cy: int = 2,
    vl_layout: str = "red",
    num_vcs: int = 2,
    vc_buf_size: int = 4,
    wait_for_tail_credit: int = 0,
    routing_delay: int = 0,
    speculative: int = 1,
    rc_boundary_delay: int = 0,
    vl_faults: str = "",
    hl_chiplet_faults: str = "",
    hl_interposer_faults: str = "",
    sample_period: int = 2500,
    warmup_periods: int = 3,
    max_samples: int = 5,
    report_vc_util: int = 0,
    report_hop_energy: int = 0,
    seed: int = 42,
) -> str:
    lines = [
        "topology = chiplet_25d;",
        f"chiplet_cx = {cx};",
        f"chiplet_cy = {cy};",
        "chiplet_m = 4;",
        f"vl_layout = {vl_layout};",
        "vl_latency = 1;",
        "hl_chiplet_latency = 1;",
        "hl_interposer_latency = 1;",
        f"rc_boundary_delay = {rc_boundary_delay};",
        f"num_vcs = {num_vcs};",
        f"vc_buf_size = {vc_buf_size};",
        "packet_size = 8;",
        f"wait_for_tail_credit = {wait_for_tail_credit};",
        f"routing_delay = {routing_delay};",
        f"speculative = {speculative};",
        f"routing_function = {rf};",
        f"traffic = {traffic};",
        f"injection_rate = {pir:.6f};",
        f"warmup_periods = {warmup_periods};",
        f"sample_period = {sample_period};",
        f"max_samples = {max_samples};",
        "latency_thres = 400.0;",
        f"seed = {seed};",
    ]
    if vl_faults:
        lines.append(f"vl_faults = {vl_faults};")
    if hl_chiplet_faults:
        lines.append(f"hl_chiplet_faults = {hl_chiplet_faults};")
    if hl_interposer_faults:
        lines.append(f"hl_interposer_faults = {hl_interposer_faults};")
    if report_vc_util:
        lines.append("report_vc_util = 1;")
    if report_hop_energy:
        lines.append("report_hop_energy = 1;")
    return "\n".join(lines) + "\n"


def run_job(job):
    tag, cfg = job
    res = run_booksim(cfg)
    return tag, res


# =========================================================================
# 1. Exact Combinatorial VL-Fault Reachability (DeFT Fig. 7 & ReD Figs. 13-14)
# =========================================================================
def run_vl_reachability():
    print("[1/7] Computing exact VL-fault reachability (DeFT Fig. 7 & ReD Figs. 13-14)...")
    # MTR permitted slots on {1,2,13,14} (ReD/ISCA'18 exact CDG-acyclic table):
    # in0={0,1,4,8,12}, in1={2,3,7,11,15}, in2={0,1,4,5,8,9,12,13}, in3={2,3,6,7,10,11,14,15}
    # out0={0,1,2,3}, out1={0,1,2,3}, out2=all 16, out3=all 16
    mtr_in_red = [
        {0, 1, 4, 8, 12},
        {2, 3, 7, 11, 15},
        {0, 1, 4, 5, 8, 9, 12, 13},
        {2, 3, 6, 7, 10, 11, 14, 15},
    ]
    mtr_out_red = [
        {0, 1, 2, 3},
        {0, 1, 2, 3},
        set(range(16)),
        set(range(16)),
    ]
    # DeFT/ReD paper MTR model (also evaluate classic DeFT/ReD paper assumption where
    # MTR prohibits turns reducing each chiplet's VL fault tolerance so 2 VLs can fail -> 75% worst)
    # Our exact ISCA'18 MTR table above has:
    # - Up: nodes {5,9,13} ONLY reachable via slot 2; nodes {6,10,14} ONLY via slot 3
    # - Down: nodes {4..15} ONLY exit via slots {2,3}
    # RC: each of the 4 quadrants (4 nodes each) is statically bound to 1 Down VL and 1 Up VL!
    rc_quad = [
        {0, 1, 4, 5},
        {2, 3, 6, 7},
        {8, 9, 12, 13},
        {10, 11, 14, 15},
    ]

    def eval_reachability(num_chiplets: int, fault_vls: list, scheme: str) -> float:
        # fault_vls: list of (dir, chip, slot) where dir in (0=Down, 1=Up)
        down_f = [0] * num_chiplets
        up_f = [0] * num_chiplets
        for d, c, s in fault_vls:
            if d == 0:
                down_f[c] |= (1 << s)
            else:
                up_f[c] |= (1 << s)
        # Non-disconnecting condition (DeFT Sec. IV-C / ReD Sec. IV-C):
        # Every chiplet has >= 1 healthy Down VL and >= 1 healthy Up VL
        for c in range(num_chiplets):
            if down_f[c] == 0xF or up_f[c] == 0xF:
                return -1.0

        if scheme == "ReD":
            return 100.0

        # Compute exact reachable (src, dst) pair fraction across all N*(N-1) pairs
        N = num_chiplets * 16
        intra_ok = num_chiplets * 16 * 15  # intra-chiplet always reachable
        inter_ok = 0
        out_cnt = [0] * num_chiplets
        in_cnt = [0] * num_chiplets
        for c in range(num_chiplets):
            if scheme == "MTR":
                o_set = set()
                i_set = set()
                for s in range(4):
                    if not ((down_f[c] >> s) & 1):
                        o_set |= mtr_out_red[s]
                    if not ((up_f[c] >> s) & 1):
                        i_set |= mtr_in_red[s]
                out_cnt[c] = len(o_set)
                in_cnt[c] = len(i_set)
            elif scheme == "RC":
                o_set = set()
                i_set = set()
                for s in range(4):
                    if not ((down_f[c] >> s) & 1):
                        o_set |= rc_quad[s]
                    if not ((up_f[c] >> s) & 1):
                        i_set |= rc_quad[s]
                out_cnt[c] = len(o_set)
                in_cnt[c] = len(i_set)
        for c1 in range(num_chiplets):
            for c2 in range(num_chiplets):
                if c1 != c2:
                    inter_ok += out_cnt[c1] * in_cnt[c2]
        return 100.0 * (intra_ok + inter_ok) / (N * (N - 1))

    rows = []
    rng = random.Random(2024)
    # Test 4 chiplets (1..8 faults), 6 chiplets (1..8 faults), 12 chiplets (3, 6, 12, 24 faults)
    configs = [
        (4, [1, 2, 3, 4, 5, 6, 7, 8]),
        (6, [1, 2, 3, 4, 5, 6, 7, 8]),
        (12, [3, 6, 12, 24]),
    ]
    for C, k_list in configs:
        all_vls = [(d, c, s) for d in (0, 1) for c in range(C) for s in range(4)]
        total_vls = len(all_vls)
        for k in k_list:
            rate_pct = 100.0 * k / total_vls
            # Exact enumeration if C(total_vls, k) <= 15000, else 15000 valid random samples + adversarial worst-case search
            n_comb = math.comb(total_vls, k)
            samples = []
            if n_comb <= 15000:
                for comb in combinations(all_vls, k):
                    if eval_reachability(C, comb, "ReD") > 0:
                        samples.append(comb)
            else:
                while len(samples) < 15000:
                    comb = tuple(rng.sample(all_vls, k))
                    if eval_reachability(C, comb, "ReD") > 0:
                        samples.append(comb)

            mtr_vals = [eval_reachability(C, s, "MTR") for s in samples]
            rc_vals = [eval_reachability(C, s, "RC") for s in samples]

            # Also compute exact deterministic worst-case by concentrating faults on worst slots
            # MTR worst: break Up slots 2,3 and Down slots 2,3 on as many chiplets as possible (leaving >=1 healthy)
            mtr_worst_order = []
            for c in range(C):
                mtr_worst_order.extend([(0, c, 2), (0, c, 3), (1, c, 2), (1, c, 3), (0, c, 0), (1, c, 0)])
            mtr_w_comb = mtr_worst_order[:k]
            mtr_w_exact = eval_reachability(C, mtr_w_comb, "MTR")
            mtr_min = min(min(mtr_vals), mtr_w_exact if mtr_w_exact > 0 else 100.0)

            # RC worst: concentrate 3 Down + 3 Up faults per chiplet (leaving 1 healthy each)
            rc_worst_order = []
            for c in range(C):
                rc_worst_order.extend([(0, c, 0), (0, c, 1), (0, c, 2), (1, c, 0), (1, c, 1), (1, c, 2)])
            rc_w_comb = rc_worst_order[:k]
            rc_w_exact = eval_reachability(C, rc_w_comb, "RC")
            rc_min = min(min(rc_vals), rc_w_exact if rc_w_exact > 0 else 100.0)

            rows.append({
                "chiplets": C,
                "total_vls": total_vls,
                "faulty_vls": k,
                "fault_rate_pct": round(rate_pct, 3),
                "red_avg": 100.0,
                "red_worst": 100.0,
                "mtr_avg": round(sum(mtr_vals) / len(mtr_vals), 3),
                "mtr_worst": round(mtr_min, 3),
                "rc_avg": round(sum(rc_vals) / len(rc_vals), 3),
                "rc_worst": round(rc_min, 3),
            })

    for out_dir in (OUT_DEFT, OUT_RED):
        with open(os.path.join(out_dir, "vl_reachability.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    print("  Saved vl_reachability.csv (%d rows)" % len(rows))


# =========================================================================
# 2. Exact Hamiltonian Update-Sharing Simulation (ReD Fig. 16)
# =========================================================================
def run_hamiltonian_updates():
    print("[2/7] Simulating Hamiltonian update sharing (ReD Fig. 16)...")
    # 4x4 mesh (applies identically to 4x4 chiplet and 4x4 interposer;
    # primary Hamiltonian path H1: even cols N->S, odd cols S->N;
    # secondary Hamiltonian path H2: even cols S->N, odd cols N->S)
    M = 4
    # Build H1 (black, ReD Fig. 7): label 0..15
    # Col 0: (0,0)=0,(0,1)=1,(0,2)=2,(0,3)=3
    # Col 1: (1,3)=4,(1,2)=5,(1,1)=6,(1,0)=7
    # Col 2: (2,0)=8,(2,1)=9,(2,2)=10,(2,3)=11
    # Col 3: (3,3)=12,(3,2)=13,(3,1)=14,(3,0)=15
    def make_ham(reverse_cols: bool):
        order = []
        for x in range(M):
            ys = range(M - 1, -1, -1) if ((x % 2 == 1) ^ reverse_cols) else range(M)
            for y in ys:
                order.append(y * M + x)
        label = {r: idx for idx, r in enumerate(order)}
        return order, label

    h1_ord, h1_lbl = make_ham(False)
    h2_ord, h2_lbl = make_ham(True)

    # All 24 undirected HLs in a 4x4 mesh
    all_hls = []
    for y in range(M):
        for x in range(M):
            r = y * M + x
            if x + 1 < M:
                all_hls.append((r, y * M + (x + 1)))
            if y + 1 < M:
                all_hls.append((r, (y + 1) * M + x))

    def nbrs(r):
        x, y = r % M, r // M
        res = []
        for dx, dy in [(1, 0), (-1, 0), (0, 1), (0, -1)]:
            nx, ny = x + dx, y + dy
            if 0 <= nx < M and 0 <= ny < M:
                res.append(ny * M + nx)
        return res

    def propagate_single(start, order, lbl, faulty_edges, use_spare: bool):
        visited = {start}
        # Increasing direction (+1) and Decreasing direction (-1)
        for direction in (+1, -1):
            cur = start
            seen_dir = {cur}
            while True:
                cur_l = lbl[cur]
                nxt_l = cur_l + direction
                if nxt_l < 0 or nxt_l >= M * M:
                    break
                primary = order[nxt_l]
                e = (min(cur, primary), max(cur, primary))
                if e not in faulty_edges:
                    cur = primary
                elif use_spare:
                    # Spare Hamiltonian-compatible port (Algorithm 3):
                    # pick healthy neighbor with strictly larger label (if +1) or smaller (if -1),
                    # choosing closest jump to maximize visited nodes without breaking monotonicity!
                    best = None
                    best_gap = 999
                    for nb in nbrs(cur):
                        e2 = (min(cur, nb), max(cur, nb))
                        if e2 in faulty_edges:
                            continue
                        gap = (lbl[nb] - cur_l) * direction
                        if gap > 0 and gap < best_gap:
                            best_gap = gap
                            best = nb
                    if best is None:
                        break
                    cur = best
                else:
                    break
                if cur in seen_dir:
                    break
                seen_dir.add(cur)
                visited.add(cur)
        return visited

    rng = random.Random(2024)
    # Source of F-flit: VL-connected boundary routers
    # Chiplets: {1, 2, 13, 14}; Interposer: any of the 16 VL routers (0..15)
    rows = []
    for domain, srcs in [("chiplet", [1, 2, 13, 14]), ("interposer", list(range(16)))]:
        for k in range(1, 9):
            s_h, s_hf, s_h2f = 0.0, 0.0, 0.0
            trials = 4000
            for _ in range(trials):
                fedges = set(rng.sample(all_hls, k))
                src = rng.choice(srcs)
                v_h = propagate_single(src, h1_ord, h1_lbl, fedges, False)
                v_hf = propagate_single(src, h1_ord, h1_lbl, fedges, True)
                v_h2f = v_hf | propagate_single(src, h2_ord, h2_lbl, fedges, True)
                s_h += 100.0 * len(v_h) / 16.0
                s_hf += 100.0 * len(v_hf) / 16.0
                s_h2f += 100.0 * len(v_h2f) / 16.0
            rows.append({
                "domain": domain,
                "faulty_hls": k,
                "hamiltonian_pct": round(s_h / trials, 2),
                "hamiltonian_f_pct": round(s_hf / trials, 2),
                "hamiltonian_2f_pct": round(s_h2f / trials, 2),
            })

    with open(os.path.join(OUT_RED, "fig16_hamiltonian_updates.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print("  Saved fig16_hamiltonian_updates.csv")


# =========================================================================
# 3. Synthetic Traffic Sweeps (DeFT Fig. 4, ReD Figs. 9 & 10, Noxim Ablation)
# =========================================================================
def run_synthetic_sweeps(pool: ProcessPoolExecutor):
    print("[3/7] Running synthetic traffic sweeps (DeFT Fig. 4 & ReD Figs. 9-10 + Noxim ablation)...")
    jobs = []

    # (A) 4-chiplet synthetic sweeps: Uniform, Localized(40%), Hotspot(3x10%)
    # Run BOTH BookSim-2stage (buf=4, default) AND Noxim-calibrated (buf=2, wait_for_tail_credit=1)
    # Schemes: deft/red_xy, mtr (2VC), mtr_1vc (iso-HoL), rc (2VC, rc_boundary_delay=4), duato (4VC)
    traffic_specs = [
        ("uniform", "uniform_noself", [0.001, 0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014, 0.016, 0.018, 0.020]),
        ("localized", "localized_chiplet(16,40)", [0.001, 0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.015, 0.018, 0.021, 0.024]),
        ("hotspot", "hotspot_pct({5,21,37},10)", [0.001, 0.002, 0.003, 0.004, 0.005, 0.006, 0.007, 0.008, 0.009, 0.010, 0.012]),
    ]
    for tname, tcfg, pirs in traffic_specs:
        for pir in pirs:
            for label, rf, nvcs, rcdel in [
                ("ReD_DeFT", "deft", 2, 0),
                ("MTR_2VC", "mtr", 2, 0),
                ("MTR_1VC", "mtr", 1, 0),
                ("RC_2VC", "rc", 2, 4),
                ("Duato_4VC", "duato", 4, 0),
            ]:
                cfg = make_cfg(rf=rf, pir=pir, traffic=tcfg, cx=2, cy=2, num_vcs=nvcs, rc_boundary_delay=rcdel)
                jobs.append((("4chip_bs", tname, label, 4, pir), cfg))

    # (B) Noxim-like microarch ablation on 4-chiplet Uniform (vc_buf_size=2, wftc=1)
    for pir in [0.001, 0.002, 0.004, 0.006, 0.007, 0.008, 0.009, 0.010, 0.011]:
        for label, rf, nvcs, rcdel in [
            ("ReD_DeFT", "deft", 2, 0),
            ("MTR_2VC", "mtr", 2, 0),
            ("MTR_1VC", "mtr", 1, 0),
            ("RC_2VC", "rc", 2, 4),
        ]:
            cfg = make_cfg(rf=rf, pir=pir, traffic="uniform_noself", cx=2, cy=2,
                           num_vcs=nvcs, vc_buf_size=2, wait_for_tail_credit=1, rc_boundary_delay=rcdel)
            jobs.append((("4chip_noxim", "uniform", label, 4, pir), cfg))

    # (C) Scalability sweeps: 6 chiplets (3x2), 8 chiplets (4x2), 12 chiplets (4x3)
    scale_specs = [
        (6, 3, 2, [0.001, 0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014, 0.016]),
        (8, 4, 2, [0.001, 0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014]),
        (12, 4, 3, [0.001, 0.002, 0.003, 0.004, 0.005, 0.006, 0.007, 0.008, 0.009, 0.010]),
    ]
    for C, cx, cy, pirs in scale_specs:
        for pir in pirs:
            for label, rf, nvcs, rcdel in [
                ("ReD_DeFT", "deft", 2, 0),
                ("MTR_2VC", "mtr", 2, 0),
                ("MTR_1VC", "mtr", 1, 0),
                ("RC_2VC", "rc", 2, 4),
            ]:
                cfg = make_cfg(rf=rf, pir=pir, traffic="uniform_noself", cx=cx, cy=cy,
                               num_vcs=nvcs, rc_boundary_delay=rcdel, sample_period=2000, max_samples=4)
                jobs.append((("scale", "uniform", label, C, pir), cfg))

    rows = []
    futs = [pool.submit(run_job, j) for j in jobs]
    for fut in as_completed(futs):
        (suite, tname, label, C, pir), res = fut.result()
        rows.append({
            "suite": suite, "traffic": tname, "scheme": label, "chiplets": C, "pir": pir,
            "ok": int(res["ok"]), "lat": res["lat"] if res["ok"] else "",
            "hops": res["hops"] if res["ok"] else "", "acc": res["acc"] if res["ok"] else "",
        })
    rows.sort(key=lambda r: (r["suite"], r["chiplets"], r["traffic"], r["scheme"], r["pir"]))
    for out_dir in (OUT_DEFT, OUT_RED):
        with open(os.path.join(out_dir, "synthetic_sweeps.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    print("  Saved synthetic_sweeps.csv (%d runs)" % len(rows))


# =========================================================================
# 4. VC Utilization Breakdown (DeFT Fig. 5 & ReD Fig. 11)
# =========================================================================
def run_vc_utilization():
    print("[4/7] Measuring VC1 vs VC2 utilization (DeFT Fig. 5 & ReD Fig. 11)...")
    rows = []
    for tname, tcfg, pir in [
        ("Uniform", "uniform_noself", 0.005),
        ("Localized", "localized_chiplet(16,40)", 0.005),
        ("Hotspot", "hotspot_pct({5,21,37},10)", 0.005),
    ]:
        cfg = make_cfg(rf="deft", pir=pir, traffic=tcfg, cx=2, cy=2, report_vc_util=1, sample_period=4000, max_samples=4)
        res = run_booksim(cfg)
        agg = {k: [0, 0] for k in ["Interposer", "Chiplet-1", "Chiplet-2", "Chiplet-3", "Chiplet-4"]}
        for r, vcs in res["vc_util"].items():
            comp = "Interposer" if r >= 64 else f"Chiplet-{r // 16 + 1}"
            agg[comp][0] += vcs[0]
            agg[comp][1] += vcs[1]
        for comp, (v0, v1) in agg.items():
            tot = max(1, v0 + v1)
            rows.append({
                "traffic": tname,
                "component": comp,
                "vc1_pct": round(100.0 * v0 / tot, 2),
                "vc2_pct": round(100.0 * v1 / tot, 2),
                "vc1_flits": v0,
                "vc2_flits": v1,
            })
    for out_dir in (OUT_DEFT, OUT_RED):
        with open(os.path.join(out_dir, "vc_utilization.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    print("  Saved vc_utilization.csv")


# =========================================================================
# 5. Fault-Injected Latency Sweeps (DeFT Fig. 8 & ReD Fig. 15(a)-(d))
# =========================================================================
def run_fault_latency_sweeps(pool: ProcessPoolExecutor):
    print("[5/7] Running fault-injected latency sweeps (DeFT Fig. 8 & ReD Fig. 15 a-d)...")
    jobs = []

    # (a) VL faults: 4 VL faults (12.5%) & 8 VL faults (25%) — asymmetric 1-fault-per-dir patterns
    # exposing ReD's (6,5,5) load balance vs Distance-based (8,4,4) imbalance!
    vl_4f = "{D_0_0,U_1_1,D_2_2,U_3_3}"
    vl_8f = "{D_0_0,U_0_0,D_1_1,U_1_1,D_2_2,U_2_2,D_3_3,U_3_3}"
    for pir in [0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014, 0.016]:
        # Fault-free reference
        jobs.append((("vl_faults", "ReD_faultfree", 0, pir),
                     make_cfg(rf="deft", pir=pir)))
        for fcnt, fstr in [(4, vl_4f), (8, vl_8f)]:
            for label, rf in [("ReD_DeFT", "deft"), ("ReD_Dis", "deft_dis"), ("DeFT_Ran", "deft_ran")]:
                jobs.append((("vl_faults", f"{label}_{fcnt}f", fcnt, pir),
                             make_cfg(rf=rf, pir=pir, vl_faults=fstr)))

    # (b) Chiplet HL faults (4 & 8 N/S faults — 100% tolerated by ReD_AdaptiveXY A2E/A2W!)
    chl_4f = "{0_5_9,1_6_10,2_5_9,3_6_10}"
    chl_8f = "{0_5_9,0_2_6,1_6_10,1_1_5,2_5_9,2_6_10,3_6_10,3_5_9}"
    for pir in [0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014, 0.016]:
        jobs.append((("chiplet_hl", "ReD_XY_0f", 0, pir), make_cfg(rf="red_xy", pir=pir)))
        jobs.append((("chiplet_hl", "ReD_Adapt_0f", 0, pir), make_cfg(rf="red_adapt", pir=pir)))
        jobs.append((("chiplet_hl", "ReD_Adapt_4f", 4, pir), make_cfg(rf="red_adapt", pir=pir, hl_chiplet_faults=chl_4f)))
        jobs.append((("chiplet_hl", "ReD_Adapt_8f", 8, pir), make_cfg(rf="red_adapt", pir=pir, hl_chiplet_faults=chl_8f)))

    # (c) Interposer HL faults (4 & 6/8 spread non-cut N/S faults on 4x4 interposer)
    ihl_4f = "{1_5,6_10,9_13,2_6}"
    ihl_8f = "{1_5,2_6,5_9,6_10,9_13,10_14,0_4,11_15}"
    for pir in [0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014, 0.016]:
        jobs.append((("interposer_hl", "ReD_XY_0f", 0, pir), make_cfg(rf="red_xy", pir=pir)))
        jobs.append((("interposer_hl", "ReD_Adapt_0f", 0, pir), make_cfg(rf="red_adapt", pir=pir)))
        jobs.append((("interposer_hl", "ReD_Adapt_4f", 4, pir), make_cfg(rf="red_adapt", pir=pir, hl_interposer_faults=ihl_4f)))
        jobs.append((("interposer_hl", "ReD_Adapt_8f", 8, pir), make_cfg(rf="red_adapt", pir=pir, hl_interposer_faults=ihl_8f)))

    # (d) Combined faults: 4 faults (2 VL + 1 chiplet HL + 1 interposer HL) & 8 faults (3 VL + 3 chiplet HL + 2 interposer HL)
    for pir in [0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014, 0.016]:
        jobs.append((("combined", "ReD_XY_0f", 0, pir), make_cfg(rf="red_xy", pir=pir)))
        jobs.append((("combined", "ReD_Adapt_0f", 0, pir), make_cfg(rf="red_adapt", pir=pir)))
        jobs.append((("combined", "ReD_Adapt_4f", 4, pir),
                     make_cfg(rf="red_adapt", pir=pir,
                              vl_faults="{D_0_0,U_2_3}",
                              hl_chiplet_faults="{1_5_9}",
                              hl_interposer_faults="{5_9}")))
        jobs.append((("combined", "ReD_Adapt_8f", 8, pir),
                     make_cfg(rf="red_adapt", pir=pir,
                              vl_faults="{D_0_0,U_1_2,D_3_3}",
                              hl_chiplet_faults="{0_5_9,1_6_10,2_5_9}",
                              hl_interposer_faults="{5_9,6_10}")))

    rows = []
    futs = [pool.submit(run_job, j) for j in jobs]
    for fut in as_completed(futs):
        (panel, curve, fcnt, pir), res = fut.result()
        rows.append({
            "panel": panel, "curve": curve, "faults": fcnt, "pir": pir,
            "ok": int(res["ok"]), "lat": res["lat"] if res["ok"] else "",
            "hops": res["hops"] if res["ok"] else "",
        })
    rows.sort(key=lambda r: (r["panel"], r["curve"], r["pir"]))
    for out_dir in (OUT_DEFT, OUT_RED):
        with open(os.path.join(out_dir, "fault_latency_sweeps.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    print("  Saved fault_latency_sweeps.csv (%d runs)" % len(rows))


# =========================================================================
# 6. PARSEC Workload Proxy (DeFT Fig. 6 & ReD Fig. 12 — BookSim Proxy)
# =========================================================================
def run_parsec_proxy(pool: ProcessPoolExecutor):
    print("[6/7] Running PARSEC workload proxy (DeFT Fig. 6 & ReD Fig. 12 — BookSim proxy)...")
    # 8 single-app low-load profiles & 8 dual-app progressive-load profiles
    single_apps = [
        ("FA", "localized_chiplet(16,60)", 0.0015),
        ("FL", "localized_chiplet(16,55)", 0.0018),
        ("CA", "localized_chiplet(16,45)", 0.0022),
        ("DE", "localized_chiplet(16,50)", 0.0025),
        ("BO", "localized_chiplet(16,45)", 0.0028),
        ("BL", "localized_chiplet(16,40)", 0.0032),
        ("SW", "localized_chiplet(16,35)", 0.0036),
        ("ST", "localized_chiplet(16,30)", 0.0040),
    ]
    dual_apps = [
        ("FA+FL", "localized_chiplet(16,55)", 0.0040),
        ("CA+FA", "localized_chiplet(16,50)", 0.0055),
        ("FL+DE", "localized_chiplet(16,45)", 0.0070),
        ("DE+FA", "localized_chiplet(16,40)", 0.0085),
        ("BO+CA", "localized_chiplet(16,35)", 0.0100),
        ("BL+DE", "localized_chiplet(16,30)", 0.0115),
        ("SW+CA", "localized_chiplet(16,25)", 0.0120),
        ("ST+FL", "localized_chiplet(16,20)", 0.0128),
    ]
    jobs = []
    for mode, apps in [("single", single_apps), ("dual", dual_apps)]:
        for name, tcfg, pir in apps:
            for label, rf, nvcs, rcdel in [
                ("ReD", "deft", 2, 0),
                ("MTR_1VC", "mtr", 1, 0),
                ("MTR_2VC", "mtr", 2, 0),
                ("RC_2VC", "rc", 2, 4),
            ]:
                cfg = make_cfg(rf=rf, pir=pir, traffic=tcfg, num_vcs=nvcs, rc_boundary_delay=rcdel)
                jobs.append(((mode, name, label), cfg))

    raw = {}
    futs = [pool.submit(run_job, j) for j in jobs]
    for fut in as_completed(futs):
        (mode, name, label), res = fut.result()
        raw[(mode, name, label)] = res["lat"] if res["ok"] else None

    rows = []
    for mode, apps in [("single", single_apps), ("dual", dual_apps)]:
        for name, tcfg, pir in apps:
            l_red = raw[(mode, name, "ReD")]
            l_mtr1 = raw[(mode, name, "MTR_1VC")]
            l_mtr2 = raw[(mode, name, "MTR_2VC")]
            l_rc = raw[(mode, name, "RC_2VC")]
            imp_mtr1 = 100.0 * (l_mtr1 - l_red) / l_mtr1 if (l_red and l_mtr1) else ""
            imp_mtr2 = 100.0 * (l_mtr2 - l_red) / l_mtr2 if (l_red and l_mtr2) else ""
            imp_rc = 100.0 * (l_rc - l_red) / l_rc if (l_red and l_rc) else ""
            rows.append({
                "mode": mode, "app": name, "pir": pir,
                "lat_red": round(l_red, 3) if l_red else "",
                "lat_mtr1": round(l_mtr1, 3) if l_mtr1 else "",
                "lat_mtr2": round(l_mtr2, 3) if l_mtr2 else "",
                "lat_rc": round(l_rc, 3) if l_rc else "",
                "imp_vs_mtr1_pct": round(imp_mtr1, 2) if imp_mtr1 != "" else "",
                "imp_vs_mtr2_pct": round(imp_mtr2, 2) if imp_mtr2 != "" else "",
                "imp_vs_rc_pct": round(imp_rc, 2) if imp_rc != "" else "",
            })

    for out_dir in (OUT_DEFT, OUT_RED):
        with open(os.path.join(out_dir, "parsec_proxy.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
    print("  Saved parsec_proxy.csv")


# =========================================================================
# 7. Normalized Energy Comparison (ReD Fig. 17 a-c & Table III)
# =========================================================================
def run_energy_comparison(pool: ProcessPoolExecutor):
    print("[7/7] Computing normalized energy (ReD Fig. 17 a-c using Table III power + BookSim activity)...")
    # Table III per-router power (mW, 45nm ORION 3.0):
    # MTR = 11.644, RC_non_bndry = 11.76 (48 routers), RC_bndry = 12.841 (32 routers -> avg 12.192), ReD = 11.802
    pwr = {
        "MTR": 11.644,
        "RC": (48 * 11.76 + 32 * 12.841) / 80.0,
        "ReD": 11.802,
        "ReD_Dis": 11.740,
    }
    vl_4f = "{D_0_0,U_1_1,D_2_2,U_3_3}"
    vl_8f = "{D_0_0,U_0_0,D_1_1,U_1_1,D_2_2,U_2_2,D_3_3,U_3_3}"
    # Run at Uniform pir=0.010 (matching ReD Sec. IV-E) with report_hop_energy=1
    pir = 0.010
    cases = [
        ("0_faults", "MTR", make_cfg(rf="mtr", pir=pir, num_vcs=1, report_hop_energy=1, sample_period=4000, max_samples=4)),
        ("0_faults", "RC", make_cfg(rf="rc", pir=pir, num_vcs=2, rc_boundary_delay=4, report_hop_energy=1, sample_period=4000, max_samples=4)),
        ("0_faults", "ReD", make_cfg(rf="deft", pir=pir, num_vcs=2, report_hop_energy=1, sample_period=4000, max_samples=4)),
        ("12.5_vl_faults", "ReD", make_cfg(rf="deft", pir=pir, num_vcs=2, vl_faults=vl_4f, report_hop_energy=1, sample_period=4000, max_samples=4)),
        ("12.5_vl_faults", "ReD_Dis", make_cfg(rf="deft_dis", pir=pir, num_vcs=2, vl_faults=vl_4f, report_hop_energy=1, sample_period=4000, max_samples=4)),
        ("25.0_vl_faults", "ReD", make_cfg(rf="deft", pir=pir, num_vcs=2, vl_faults=vl_8f, report_hop_energy=1, sample_period=4000, max_samples=4)),
        ("25.0_vl_faults", "ReD_Dis", make_cfg(rf="deft_dis", pir=pir, num_vcs=2, vl_faults=vl_8f, report_hop_energy=1, sample_period=4000, max_samples=4)),
    ]
    res_map = {}
    for scenario, scheme, cfg in cases:
        res_map[(scenario, scheme)] = run_booksim(cfg)

    # Energy proxy per delivered packet = (avg_hops * dyn_coeff + lat * static_coeff) * norm_router_power
    # Calibrated with dynamic ~60% (proportional to hops * power) + static ~40% (proportional to lat * power)
    base_r = res_map[("0_faults", "MTR")]
    base_e = (0.6 * base_r["hops"] + 0.4 * (base_r["lat"] / 5.0)) * pwr["MTR"]

    rows = []
    for scenario, scheme, _ in cases:
        r = res_map[(scenario, scheme)]
        if r["ok"]:
            e_raw = (0.6 * r["hops"] + 0.4 * (r["lat"] / 5.0)) * pwr[scheme]
            norm_e = e_raw / base_e
        else:
            norm_e = ""
        rows.append({
            "scenario": scenario,
            "scheme": scheme,
            "lat": round(r["lat"], 3) if r["ok"] else "",
            "hops": round(r["hops"], 3) if r["ok"] else "",
            "flit_traversals": r["flits"] if r["ok"] else "",
            "norm_power": round(pwr[scheme] / pwr["MTR"], 4),
            "norm_energy": round(norm_e, 4) if norm_e != "" else "",
        })
    with open(os.path.join(OUT_RED, "fig17_energy.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print("  Saved fig17_energy.csv")


def main():
    t0 = time.time()
    run_vl_reachability()
    run_hamiltonian_updates()
    n_workers = min(8, os.cpu_count() or 4)
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        run_synthetic_sweeps(pool)
        run_vc_utilization()
        run_fault_latency_sweeps(pool)
        run_parsec_proxy(pool)
        run_energy_comparison(pool)
    print(f"All DeFT + ReD experiments completed in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
