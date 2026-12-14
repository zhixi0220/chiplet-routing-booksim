#!/usr/bin/env python3
"""Faithful offline boundary-turn & Ai/Ci solver for MTR (Yin et al., ISCA 2018).

Upgrades over the initial prototype:
1. Includes intra-chiplet XY channel dependencies in the CDG (catches indirect
   inbound -> intra-chiplet -> outbound -> ABSTRACT cycles).
2. Enforces 100% node reachability: every local node must have at least one legal
   inbound boundary router AND at least one legal outbound boundary router.
3. Exports exact Ai (exclusive reachable nodes), Ci (closest reachable nodes),
   and per-node legal boundary tables for direct C++ integration in BookSim.
"""

from __future__ import annotations

import argparse
import json
from collections import defaultdict


ABSTRACT = -1


def xy_path(start: int, goal: int, k: int) -> list[int]:
    """Return deterministic X-then-Y mesh path (inclusive)."""
    if start == goal:
        return [start]
    x, y = start % k, start // k
    gx, gy = goal % k, goal // k
    path = [start]
    while x != gx:
        x += 1 if x < gx else -1
        path.append(y * k + x)
    while y != gy:
        y += 1 if y < gy else -1
        path.append(y * k + x)
    return path


def build_intra_cdg(k: int) -> dict[tuple, set[tuple]]:
    """Precompute intra-chiplet XY channel dependency edges."""
    edges: dict[tuple, set[tuple]] = defaultdict(set)
    n = k * k
    for src in range(n):
        for dst in range(n):
            if src == dst:
                continue
            p = xy_path(src, dst, k)
            chans = list(zip(p, p[1:]))
            for c1, c2 in zip(chans, chans[1:]):
                edges[c1].add(c2)
    return edges


def candidate_turns(boundaries: tuple[int, ...], k: int) -> list[tuple]:
    """Enumerate all candidate unilateral inbound/outbound boundary turns."""
    turns = []
    for b, router in enumerate(boundaries):
        x, y = router % k, router // k
        for nxt in (router - 1, router + 1, router - k, router + k):
            if 0 <= nxt < k * k and abs((nxt % k) - x) + abs((nxt // k) - y) == 1:
                turns.append(("inbound", b, router, nxt))
        for prev in (router - 1, router + 1, router - k, router + k):
            if 0 <= prev < k * k and abs((prev % k) - x) + abs((prev // k) - y) == 1:
                turns.append(("outbound", b, prev, router))
    return turns


def reachability_and_cdg(
    boundaries: tuple[int, ...],
    k: int,
    prohibited: set[tuple],
    intra_edges: dict[tuple, set[tuple]],
):
    n = k * k
    graph: dict[tuple, set[tuple]] = defaultdict(set)
    for u, vs in intra_edges.items():
        graph[u].update(vs)

    in_reach: list[set[int]] = [set() for _ in boundaries]
    out_reach: list[set[int]] = [set() for _ in boundaries]
    in_dist: dict[tuple[int, int], int] = {}
    out_dist: dict[tuple[int, int], int] = {}

    for b, router in enumerate(boundaries):
        # Inbound paths: ABSTRACT -> router -> ... -> dst
        for dst in range(n):
            p = xy_path(router, dst, k)
            if len(p) > 1 and ("inbound", b, router, p[1]) in prohibited:
                continue
            in_reach[b].add(dst)
            in_dist[(b, dst)] = len(p) - 1
            if len(p) > 1:
                graph[(ABSTRACT, router)].add((router, p[1]))

        # Outbound paths: src -> ... -> router -> ABSTRACT
        for src in range(n):
            p = xy_path(src, router, k)
            if len(p) > 1 and ("outbound", b, p[-2], router) in prohibited:
                continue
            out_reach[b].add(src)
            out_dist[(b, src)] = len(p) - 1
            if len(p) > 1:
                graph[(p[-2], router)].add((router, ABSTRACT))

    # Abstract interposer connects every outbound boundary channel to every inbound
    # boundary channel (conservative composable assumption from MTR Section III).
    for r_out in boundaries:
        for r_in in boundaries:
            graph[(r_out, ABSTRACT)].add((ABSTRACT, r_in))

    return graph, in_reach, out_reach, in_dist, out_dist


def has_cycle_through_abstract(graph: dict[tuple, set[tuple]], boundaries: tuple[int, ...]) -> bool:
    """Since intra-chiplet XY is acyclic, any global cycle must pass through ABSTRACT.
    Check if any (ABSTRACT, r_in) can reach any (r_out, ABSTRACT)."""
    outbound_chans = {(r, ABSTRACT) for r in boundaries}
    visited = set()
    stack = [(ABSTRACT, r) for r in boundaries]
    while stack:
        node = stack.pop()
        if node in visited:
            continue
        visited.add(node)
        for nxt in graph.get(node, ()):
            if nxt in outbound_chans:
                return True
            if nxt not in visited:
                stack.append(nxt)
    return False


def full_node_reachable(in_reach: list[set[int]], out_reach: list[set[int]], n: int) -> bool:
    all_in = set().union(*in_reach) if in_reach else set()
    all_out = set().union(*out_reach) if out_reach else set()
    return len(all_in) == n and len(all_out) == n


def evaluate_solution(boundaries, k, prohibited, in_reach, out_reach, in_dist, out_dist):
    n = k * k
    in_r = [len(s) / n for s in in_reach]
    out_r = [len(s) / n for s in out_reach]
    avg_reach = sum(in_r + out_r) / (2 * len(boundaries))

    # Compute Ai (nodes reachable ONLY via boundary b) and Ci (nodes whose
    # closest legal boundary is b) for inbound and outbound.
    in_best_b = []
    out_best_b = []
    in_Ai = [[] for _ in boundaries]
    in_Ci = [[] for _ in boundaries]
    out_Ai = [[] for _ in boundaries]
    out_Ci = [[] for _ in boundaries]

    total_dist = 0
    for node in range(n):
        legal_in = [b for b in range(len(boundaries)) if node in in_reach[b]]
        legal_out = [b for b in range(len(boundaries)) if node in out_reach[b]]
        if len(legal_in) == 1:
            in_Ai[legal_in[0]].append(node)
        if len(legal_out) == 1:
            out_Ai[legal_out[0]].append(node)

        best_in = min(legal_in, key=lambda b: (in_dist[(b, node)], b))
        best_out = min(legal_out, key=lambda b: (out_dist[(b, node)], b))
        in_best_b.append(best_in)
        out_best_b.append(best_out)
        in_Ci[best_in].append(node)
        out_Ci[best_out].append(node)
        total_dist += in_dist[(best_in, node)] + out_dist[(best_out, node)]

    avg_dist = total_dist / (2 * n)
    score = avg_dist / avg_reach if avg_reach > 0 else float("inf")
    return {
        "boundary_routers": list(boundaries),
        "score": round(score, 6),
        "avg_distance": round(avg_dist, 4),
        "avg_reachability": round(avg_reach, 4),
        "InR": [round(x, 4) for x in in_r],
        "OutR": [round(x, 4) for x in out_r],
        "num_prohibited": len(prohibited),
        "prohibited": sorted(prohibited),
        "inbound_Ai": in_Ai,
        "inbound_Ci": in_Ci,
        "outbound_Ai": out_Ai,
        "outbound_Ci": out_Ci,
        "in_boundary_table": in_best_b,
        "out_boundary_table": out_best_b,
    }


def solve_placement(boundaries: tuple[int, ...], k: int, max_turns: int):
    """Find optimal acyclic unilateral turn restrictions with 100% node reachability.

    Uses branch-and-bound: only considers turns that lie on an active
    (ABSTRACT, r_in) -> ... -> (r_out, ABSTRACT) path, dramatically pruning the
    search space compared to blind enumeration.
    """
    intra_edges = build_intra_cdg(k)
    candidates = candidate_turns(boundaries, k)
    n = k * k
    best = {"score": float("inf")}

    # Greedy + branch-and-bound: find minimal-cost cut of all abstract cycles.
    def active_boundary_turns(graph):
        """Return candidate turns currently participating in an abstract cycle."""
        # Forward reachability from (ABSTRACT, r)
        fwd = set()
        stack = [(ABSTRACT, r) for r in boundaries]
        while stack:
            u = stack.pop()
            if u in fwd:
                continue
            fwd.add(u)
            for v in graph.get(u, ()):
                if v not in fwd:
                    stack.append(v)

        # Reverse reachability to (r, ABSTRACT)
        rev_graph = defaultdict(set)
        for u, vs in graph.items():
            for v in vs:
                rev_graph[v].add(u)
        bwd = set()
        stack = [(r, ABSTRACT) for r in boundaries]
        while stack:
            u = stack.pop()
            if u in bwd:
                continue
            bwd.add(u)
            for v in rev_graph.get(u, ()):
                if v not in bwd:
                    stack.append(v)

        active = []
        for t in candidates:
            kind, b, u, v = t
            if kind == "inbound":
                # Edge (ABSTRACT, u) -> (u, v)
                if (ABSTRACT, u) in fwd and (u, v) in bwd:
                    active.append(t)
            else:
                # Edge (u, v) -> (v, ABSTRACT)
                if (u, v) in fwd and (v, ABSTRACT) in bwd:
                    active.append(t)
        return active

    seen_states = set()

    def dfs(prohibited: frozenset[tuple]):
        if prohibited in seen_states:
            return
        seen_states.add(prohibited)

        graph, in_r, out_r, in_d, out_d = reachability_and_cdg(
            boundaries, k, prohibited, intra_edges
        )
        if not full_node_reachable(in_r, out_r, n):
            return

        if not has_cycle_through_abstract(graph, boundaries):
            res = evaluate_solution(boundaries, k, prohibited, in_r, out_r, in_d, out_d)
            if res["score"] < best["score"]:
                best.clear()
                best.update(res)
            return

        if len(prohibited) >= max_turns:
            return

        # Only branch on turns actually participating in a cycle!
        active = active_boundary_turns(graph)
        # Prioritize turns that remove the most cycle edges first
        for t in active:
            if t not in prohibited:
                dfs(prohibited | {t})

    dfs(frozenset())
    return best


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--k", type=int, default=4)
    parser.add_argument("--placement", type=int, nargs="+", default=[0, 3, 12, 15])
    parser.add_argument("--max-turns", type=int, default=10)
    args = parser.parse_args()

    res = solve_placement(tuple(args.placement), args.k, args.max_turns)
    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
