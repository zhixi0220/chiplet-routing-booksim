#!/usr/bin/env python3
"""Strict reproduction of Tree-Model (RCT) TRA vs Presort-TRA
from Chen, Yin et al., 'Design Challenges of Intrachiplet and Interchiplet
Interconnection', IEEE Design & Test, Dec 2022 (Section 'Deadlock-free design', Fig. 4).

Compares:
  - Standard TRA: random turn labeling & random sibling traversal on the RCT
    (averaged over multiple random seeds).
  - Presort-TRA:
      1. Presorting: label N candidate turns 1..N in descending order of individual phi.
      2. Searching: DFS on RCT visiting sibling nodes in descending label order.
"""

from __future__ import annotations

import csv
import random
import time
from pathlib import Path

from mtr_turn_restrictions import (
    build_intra_cdg,
    candidate_turns,
    full_node_reachable,
    has_cycle_through_abstract,
    reachability_and_cdg,
)

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "results" / "presort_tra"


def compute_phi(boundaries: tuple[int, ...], k: int, prohibited: set[tuple], intra_edges) -> tuple[float, bool, bool]:
    """Return (phi, reachable, acyclic).
    phi = AverageDistance / AverageReachability (lower is better; inf if unreachable).
    """
    n = k * k
    graph, in_r, out_r, in_d, out_d = reachability_and_cdg(boundaries, k, prohibited, intra_edges)
    if not full_node_reachable(in_r, out_r, n):
        return float("inf"), False, False

    avg_reach = (sum(len(s) for s in in_r) + sum(len(s) for s in out_r)) / (2.0 * len(boundaries) * n)
    total_dist = 0
    for node in range(n):
        best_in = min(in_d[(b, node)] for b in range(len(boundaries)) if node in in_r[b])
        best_out = min(out_d[(b, node)] for b in range(len(boundaries)) if node in out_r[b])
        total_dist += best_in + best_out
    avg_dist = total_dist / (2.0 * n)
    phi = avg_dist / avg_reach if avg_reach > 0 else float("inf")
    acyclic = not has_cycle_through_abstract(graph, boundaries)
    return phi, True, acyclic


def run_rct_dfs(
    boundaries: tuple[int, ...],
    k: int,
    ordered_turns: list[tuple],
    max_turns: int,
    descending_siblings: bool,
    intra_edges,
):
    """Run DFS on the Recursive Combinatorial Tree (RCT) of ordered_turns.

    In the RCT (Fig. 4b):
      - A node with label idx (0..N-1) has children idx+1 .. N-1.
      - Prunes whenever the current combination violates reachability OR its
        monotonic phi >= best_phi (since adding more restrictions can only
        decrease reachability and increase distance, thus increasing phi).
    """
    n_turns = len(ordered_turns)
    best_phi = float("inf")
    best_set: tuple[tuple, ...] = ()
    iterations = 0
    prohibited: set[tuple] = set()

    def dfs(start_idx: int, depth: int):
        nonlocal best_phi, best_set, iterations
        if depth > max_turns:
            return

        # Sibling indices in RCT
        siblings = range(n_turns - 1, start_idx - 1, -1) if descending_siblings else range(start_idx, n_turns)
        for i in siblings:
            t = ordered_turns[i]
            prohibited.add(t)
            iterations += 1
            phi, reachable, acyclic = compute_phi(boundaries, k, prohibited, intra_edges)
            if reachable and phi < best_phi:
                if acyclic:
                    best_phi = phi
                    best_set = tuple(sorted(prohibited))
                elif depth < max_turns:
                    dfs(i + 1, depth + 1)
            prohibited.remove(t)

    t0 = time.perf_counter()
    dfs(0, 1)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return best_phi, iterations, elapsed_ms, best_set


def benchmark_case(name: str, k: int, boundaries: tuple[int, ...], max_turns: int, seeds: int = 10):
    intra_edges = build_intra_cdg(k)
    turns = candidate_turns(boundaries, k)

    # 1. Standard TRA: random labeling & sibling order across `seeds` trials
    tra_iters = []
    tra_times = []
    tra_phi = float("inf")
    for s in range(seeds):
        rng = random.Random(1000 + s)
        shuffled = list(turns)
        rng.shuffle(shuffled)
        phi, iters, ms, _ = run_rct_dfs(
            boundaries, k, shuffled, max_turns, descending_siblings=False, intra_edges=intra_edges
        )
        tra_iters.append(iters)
        tra_times.append(ms)
        tra_phi = min(tra_phi, phi)

    avg_tra_iters = sum(tra_iters) / len(tra_iters)
    avg_tra_ms = sum(tra_times) / len(tra_times)

    # 2. Presort-TRA (IEEE D&T 2022, p. 104):
    #    Step 1: Label 1..N in descending order of individual phi values.
    #    Step 2: Visit sibling nodes in RCT in descending order of their labels.
    t_pre0 = time.perf_counter()
    scored = []
    for t in turns:
        phi, _, _ = compute_phi(boundaries, k, {t}, intra_edges)
        scored.append((phi, t))
    scored.sort(key=lambda x: x[0], reverse=True)
    presorted_turns = [t for _, t in scored]
    pre_ms = (time.perf_counter() - t_pre0) * 1000.0

    p_phi, p_iters, p_ms, _ = run_rct_dfs(
        boundaries, k, presorted_turns, max_turns, descending_siblings=True, intra_edges=intra_edges
    )
    total_p_ms = pre_ms + p_ms
    reduction_pct = (1.0 - p_iters / avg_tra_iters) * 100.0 if avg_tra_iters > 0 else 0.0

    print(
        f"{name:26s} | N={len(turns):2d}, L={max_turns} | "
        f"TRA iters={avg_tra_iters:8.1f} ({avg_tra_ms:6.1f} ms) | "
        f"Presort-TRA iters={p_iters:6d} ({total_p_ms:6.1f} ms) | "
        f"Reduction={reduction_pct:5.1f}% | opt_phi={p_phi:.4f}"
    )
    return {
        "case": name,
        "k": k,
        "boundaries": str(list(boundaries)),
        "num_candidate_turns": len(turns),
        "max_turns": max_turns,
        "tra_avg_iters": round(avg_tra_iters, 2),
        "tra_avg_ms": round(avg_tra_ms, 2),
        "presort_iters": p_iters,
        "presort_total_ms": round(total_p_ms, 2),
        "iter_reduction_pct": round(reduction_pct, 2),
        "tra_opt_phi": round(tra_phi, 6),
        "presort_opt_phi": round(p_phi, 6),
    }


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    cases = [
        ("3x3_3BR_edge_L3 (Fig.4a)", 3, (0, 1, 2), 3),
        ("3x3_3BR_corners_L4", 3, (0, 2, 6), 4),
        ("3x3_3BR_mixed_L4", 3, (0, 2, 7), 4),
        ("4x4_3BR_top_L4", 4, (0, 1, 2), 4),
        ("4x4_4BR_top_L6", 4, (0, 1, 2, 3), 6),
    ]
    rows = []
    print("=== Strict Reproduction: Standard TRA vs Presort-TRA (IEEE Design & Test 2022) ===")
    for name, k, b, lmax in cases:
        rows.append(benchmark_case(name, k, b, lmax, seeds=10))

    csv_path = OUT_DIR / "presort_tra_results.csv"
    with csv_path.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nSaved CSV: {csv_path}")


if __name__ == "__main__":
    main()
