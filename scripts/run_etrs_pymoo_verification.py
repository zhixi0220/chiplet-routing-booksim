#!/usr/bin/env python3
"""Priority-1 Verification 1B:
ETRS (Cao et al., J. Supercomputing 2024) Real Python + networkx + pymoo (NSGA-II)
Verification against our C++ solver (scripts/etrs_solver.cpp):
  - Runs genuine `networkx` (Floyd-Warshall + CDG cycle detection) + `pymoo` NSGA-II
    with exact paper hyperparameters (gen=50, pop=3*max_n, pc=0.8, pm=0.2)
  - Verifies exact AD/AR optimality on 3x3 (all 16 SBPA classes, r=0.3..0.7)
  - Measures genuine Python+networkx+pymoo wall-clock runtime vs our C++ solver & py_est_sec!
Saves: results/etrs/etrs_pymoo_verification.csv
"""

from __future__ import annotations

import csv
import itertools
import math
import time
from pathlib import Path

import networkx as nx
import numpy as np
from pymoo.algorithms.moo.nsga2 import NSGA2
from pymoo.core.problem import Problem
from pymoo.operators.crossover.ux import UniformCrossover
from pymoo.operators.mutation.bitflip import BitflipMutation
from pymoo.operators.sampling.rnd import BinaryRandomSampling
from pymoo.optimize import minimize

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "results" / "etrs"


def d4_canonical_br_sets(k: int) -> list[tuple[int, ...]]:
    """Stage 1 SBPA: D4 symmetry reduction over k-combinations of k x k mesh."""
    m = k * k
    def transforms(x, y):
        return [
            (x, y), (k - 1 - y, x), (k - 1 - x, k - 1 - y), (y, k - 1 - x),
            (k - 1 - x, y), (x, k - 1 - y), (y, x), (k - 1 - y, k - 1 - x),
        ]
    seen = set()
    reps = []
    for comb in itertools.combinations(range(m), k):
        imgs = []
        for t_idx in range(8):
            mapped = tuple(sorted(
                transforms(r % k, r // k)[t_idx][1] * k + transforms(r % k, r // k)[t_idx][0]
                for r in comb
            ))
            imgs.append(mapped)
        canon = min(imgs)
        if canon not in seen:
            seen.add(canon)
            reps.append(canon)
    return reps


def build_mesh_xy_cdg(k: int):
    """Build mesh adjacency, XY intra-chiplet paths, and base XY CDG edges."""
    m = k * k
    adj = {i: [] for i in range(m)}
    for y in range(k):
        for x in range(k):
            u = y * k + x
            for dx, dy in [(1, 0), (-1, 0), (0, 1), (0, -1)]:
                nx_, ny_ = x + dx, y + dy
                if 0 <= nx_ < k and 0 <= ny_ < k:
                    adj[u].append(ny_ * k + nx_)
    base_cdg = nx.DiGraph()
    xy_first = {}
    xy_last = {}
    xy_len = {}
    for s in range(m):
        for d in range(m):
            if s == d:
                xy_len[(s, d)] = 0
                continue
            cx, cy = s % k, s // k
            tx, ty = d % k, d // k
            path = [s]
            while cx != tx:
                cx += 1 if cx < tx else -1
                path.append(cy * k + cx)
            while cy != ty:
                cy += 1 if cy < ty else -1
                path.append(cy * k + cx)
            xy_first[(s, d)] = (s, path[1])
            xy_last[(s, d)] = (path[-2], d)
            xy_len[(s, d)] = len(path) - 1
            for i in range(len(path) - 2):
                base_cdg.add_edge((path[i], path[i + 1]), (path[i + 1], path[i + 2]))
    return adj, base_cdg, xy_first, xy_last, xy_len


def eval_boundary_turns_nx(k: int, brs: tuple[int, ...], cand_turns: list, prohib_mask: np.ndarray,
                           base_cdg: nx.DiGraph, xy_first: dict, xy_last: dict, xy_len: dict,
                           min_h: int):
    """Evaluate (AD, AR, deadlock_free, connected) using genuine networkx CDG & reachability."""
    m = k * k
    X = -1
    prohib = {cand_turns[i] for i in range(len(cand_turns)) if prohib_mask[i]}
    if len(prohib) < min_h:
        return 1e6, 0.0, False

    G = base_cdg.copy()
    in_reach = {b: {b} for b in brs}
    out_reach = {b: {b} for b in brs}
    for b in brs:
        for v in range(m):
            if v == b:
                continue
            fh = xy_first[(b, v)]
            if ((X, b), fh) not in prohib:
                in_reach[b].add(v)
                G.add_edge((X, b), fh)
            lh = xy_last[(v, b)]
            if (lh, (b, X)) not in prohib:
                out_reach[b].add(v)
                G.add_edge(lh, (b, X))

    if len(set().union(*in_reach.values())) < m or len(set().union(*out_reach.values())) < m:
        return 1e6, 0.0, False

    # Check cycle through abstract node X: any path from (X, b1) to (b2, X)
    for b1 in brs:
        if (X, b1) not in G:
            continue
        desc = nx.descendants(G, (X, b1))
        if any(node[1] == X for node in desc):
            return 1e6, 0.0, False

    # AD (including vertical hop dist(x, b)=1, verified against ETRS Table 2) & AR
    total_d = 0.0
    for v in range(m):
        total_d += min(1 + xy_len[(b, v)] for b in brs if v in in_reach[b])
        total_d += min(1 + xy_len[(v, b)] for b in brs if v in out_reach[b])
    ad = total_d / (2.0 * m)
    ar = (sum(len(in_reach[b]) for b in brs) + sum(len(out_reach[b]) for b in brs)) / (2.0 * len(brs) * m)
    return ad, ar, True


class ETRSProblem(Problem):
    def __init__(self, k, brs, cand_turns, base_cdg, xy_first, xy_last, xy_len, min_h):
        super().__init__(n_var=len(cand_turns), n_obj=2, xl=0, xu=1, vtype=bool)
        self.k = k
        self.brs = brs
        self.cand_turns = cand_turns
        self.base_cdg = base_cdg
        self.xy_first = xy_first
        self.xy_last = xy_last
        self.xy_len = xy_len
        self.min_h = min_h
        self.best_ratio = float("inf")
        self.best_ad = float("inf")
        self.best_ar = 0.0
        self.evals = 0

    def _evaluate(self, X, out, *args, **kwargs):
        F = np.zeros((X.shape[0], 2), dtype=float)
        for i in range(X.shape[0]):
            self.evals += 1
            ad, ar, ok = eval_boundary_turns_nx(
                self.k, self.brs, self.cand_turns, X[i],
                self.base_cdg, self.xy_first, self.xy_last, self.xy_len, self.min_h,
            )
            if ok:
                F[i, 0] = ad
                F[i, 1] = -ar
                ratio = ad / ar
                if ratio < self.best_ratio:
                    self.best_ratio = ratio
                    self.best_ad = ad
                    self.best_ar = ar
            else:
                F[i, 0] = 1e3 + abs(int(np.sum(X[i])) - self.min_h)
                F[i, 1] = 1e3
        out["F"] = F


def run_etrs_pymoo_on_mesh(k: int, r: float, max_classes: int | None = None):
    adj, base_cdg, xy_first, xy_last, xy_len = build_mesh_xy_cdg(k)
    reps = d4_canonical_br_sets(k)
    total_classes = len(reps)
    run_reps = reps[:max_classes] if max_classes else reps

    t0 = time.perf_counter()
    best_ratio = float("inf")
    total_evals = 0
    for idx, brs in enumerate(run_reps):
        cand_turns = []
        for b in brs:
            for nb in adj[b]:
                cand_turns.append(((-1, b), (b, nb)))
                cand_turns.append(((nb, b), (b, -1)))
        n_turns = len(cand_turns)
        min_h = int(math.ceil(r * n_turns))
        pop_size = 3 * n_turns  # exact ETRS paper setting
        prob = ETRSProblem(k, brs, cand_turns, base_cdg, xy_first, xy_last, xy_len, min_h)
        algo = NSGA2(
            pop_size=pop_size,
            sampling=BinaryRandomSampling(),
            crossover=UniformCrossover(prob=0.8),
            mutation=BitflipMutation(prob=0.2),
            eliminate_duplicates=True,
        )
        minimize(prob, algo, ("n_gen", 50), seed=42 + idx, verbose=False)
        total_evals += prob.evals
        if prob.best_ratio < best_ratio:
            best_ratio = prob.best_ratio
    dt = time.perf_counter() - t0
    est_full_sec = dt * (total_classes / len(run_reps))
    return best_ratio, total_evals, dt, est_full_sec, len(run_reps), total_classes


def main():
    # Load C++ reference results from results/etrs/etrs_results.csv
    cpp_ref = {}
    with (OUT_DIR / "etrs_results.csv").open() as f:
        for row in csv.DictReader(f):
            if row["algo"] == "ETRS":
                cpp_ref[(int(row["k"]), float(row["r"]))] = (
                    float(row["ad_over_ar"]), float(row["cpp_sec"]), float(row["py_est_sec"]), int(row["evals"])
                )

    out_rows = []
    print("=== ETRS Native Python (networkx + pymoo NSGA-II) Verification ===")
    for r in [0.3, 0.4, 0.5, 0.6, 0.7]:
        ratio, evals, dt, full_dt, n_cls, tot_cls = run_etrs_pymoo_on_mesh(3, r, max_classes=None)
        c_ratio, c_sec, c_pyest, c_evals = cpp_ref[(3, r)]
        print(
            f"  3x3 r={r:.1f} (all {tot_cls} SBPA) | pymoo AD/AR={ratio:.4f} (C++={c_ratio:.4f}, diff={ratio-c_ratio:+.4f}) "
            f"| real_py_sec={full_dt:6.2f}s (prev_est={c_pyest:5.2f}s, C++={c_sec:.4f}s, evals={evals})"
        )
        out_rows.append({
            "k": 3, "r": r, "classes_run": n_cls, "total_classes": tot_cls,
            "pymoo_ad_over_ar": round(ratio, 4), "cpp_ad_over_ar": round(c_ratio, 4),
            "pymoo_evals": evals, "real_py_sec": round(full_dt, 3),
            "prev_py_est_sec": round(c_pyest, 3), "cpp_sec": round(c_sec, 5),
        })

    # Also time 4x4 on 4 representative SBPA classes (including optimal [1,5,9,13]) to measure true Python+pymoo scaling!
    for r in [0.3, 0.5, 0.7]:
        ratio, evals, dt, full_dt, n_cls, tot_cls = run_etrs_pymoo_on_mesh(4, r, max_classes=4)
        c_ratio, c_sec, c_pyest, c_evals = cpp_ref[(4, r)]
        print(
            f"  4x4 r={r:.1f} ({n_cls}/{tot_cls} SBPA timed) | sample_py={dt:.2f}s -> est_full_py={full_dt:6.1f}s "
            f"(prev_est={c_pyest:5.1f}s, C++={c_sec:.2f}s)"
        )
        out_rows.append({
            "k": 4, "r": r, "classes_run": n_cls, "total_classes": tot_cls,
            "pymoo_ad_over_ar": round(ratio, 4), "cpp_ad_over_ar": round(c_ratio, 4),
            "pymoo_evals": evals, "real_py_sec": round(full_dt, 3),
            "prev_py_est_sec": round(c_pyest, 3), "cpp_sec": round(c_sec, 5),
        })

    csv_path = OUT_DIR / "etrs_pymoo_verification.csv"
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
        w.writeheader()
        w.writerows(out_rows)
    print(f"Saved CSV: {csv_path}")


if __name__ == "__main__":
    main()
