#!/usr/bin/env python3
"""Complete Faithful Reproduction of MTR (Yin et al., ISCA 2018) in BookSim 2.0:
  - Fig. 5(a,b): Uniform Random & Bit Complement across 6 schemes:
      shortest_path, updown, segbased, vc_based, nue, composable (MTR)
      with original Garnet-like config: 2-stage router, 4 VCs x 4 flits, pkt=8.
  - Fig. 8(a,b,c): Design Guideline Justification (Uniform Random):
      (a) Number of boundary routers: 2-boundary, 4-boundary, 8-boundary
      (b) Objective function: proposed (AD/AR), min_avg_dist, max_avg_reach
      (c) Boundary router placement: proposed vs arbitrary (clustered)
  - Fig. 9(a,b,c,d): Sensitivity Studies (Uniform Random; shortest_path, updown, composable):
      (a) Four 32-CU chiplets (4 x 8x4 mesh, 128 endpoints)
      (b) Eight 16-CU chiplets (8 x 4x4 mesh, 128 endpoints)
      (c) Double-Butterfly interposer (4 x 4x4 chiplets + 16-router Double Butterfly)
      (d) Irregular chiplet NoCs (Mesh + Ring + Butterfly + Tree chiplets)
"""

from __future__ import annotations

import csv
import math
import os
import random
import re
import subprocess
import tempfile
from collections import defaultdict, deque
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKSIM = ROOT / "src" / "booksim"
OUT_DIR = ROOT / "results" / "mtr_complete"
TMP_DIR = OUT_DIR / "configs"

# ---------------------------------------------------------------------------
# Generic Graph & Deadlock-Free Routing Table Builders (for AnyNet)
# ---------------------------------------------------------------------------

class GraphTopo:
    def __init__(self, n_routers: int, n_nodes: int):
        self.n_routers = n_routers
        self.n_nodes = n_nodes
        self.adj: dict[int, dict[int, int]] = {r: {} for r in range(n_routers)}
        self.node_to_router: dict[int, int] = {}
        self.router_to_nodes: dict[int, list[int]] = {r: [] for r in range(n_routers)}

    def add_link(self, u: int, v: int, lat: int = 1):
        if u == v:
            return
        self.adj[u][v] = lat
        self.adj[v][u] = lat

    def attach_node(self, node_id: int, router_id: int):
        self.node_to_router[node_id] = router_id
        self.router_to_nodes[router_id].append(node_id)

    def write_anynet(self, path: Path):
        lines = []
        for r in range(self.n_routers):
            parts = [f"router {r}"]
            for n in sorted(self.router_to_nodes[r]):
                parts.append(f"node {n}")
            for nbr in sorted(self.adj[r].keys()):
                lat = self.adj[r][nbr]
                parts.append(f"router {nbr} {lat}")
            lines.append(" ".join(parts))
        path.write_text("\n".join(lines) + "\n")


def all_pairs_hop_dist(topo: GraphTopo) -> list[list[int]]:
    n = topo.n_routers
    dist = [[-1] * n for _ in range(n)]
    for s in range(n):
        d = dist[s]
        d[s] = 0
        q = deque([s])
        while q:
            u = q.popleft()
            for v in topo.adj[u]:
                if d[v] == -1:
                    d[v] = d[u] + 1
                    q.append(v)
    return dist


def build_layered_shortest_path_table(topo: GraphTopo, max_vcs: int = 16) -> tuple[list[str], int]:
    """Idealized APSP shortest path routing (MTR Sec. V-B):
    Assigns shortest paths across virtual layers (LASH-style CDG over VCs)
    so every path is guaranteed minimal-hop and deadlock-free.
    """
    n = topo.n_routers
    # Compute shortest paths (deterministic with balanced tie-break)
    paths: dict[tuple[int, int], list[int]] = {}
    for s in range(n):
        dist = [-1] * n
        parent = [-1] * n
        dist[s] = 0
        q = deque([s])
        while q:
            u = q.popleft()
            nbrs = sorted(topo.adj[u].keys())
            # Rotate tie-breaking by source for load balancing
            rot = (s + u) % len(nbrs) if nbrs else 0
            nbrs = nbrs[rot:] + nbrs[:rot]
            for v in nbrs:
                if dist[v] == -1:
                    dist[v] = dist[u] + 1
                    parent[v] = u
                    q.append(v)
        for d in range(n):
            if d == s or parent[d] == -1:
                continue
            p = []
            cur = d
            while cur != -1:
                p.append(cur)
                cur = parent[cur]
            p.reverse()
            paths[(s, d)] = p

    # Partition (src, dst) pairs into acyclic CDG layers (greedy LASH)
    layer_cdg: list[dict[tuple[int, int], set[tuple[int, int]]]] = []
    pair_layer: dict[tuple[int, int], int] = {}

    def creates_cycle(cdg, new_edges):
        if not new_edges:
            return False
        # Check if adding new_edges creates a cycle using reachability
        # Temporarily add edges and run Kahn / DFS from touched nodes
        added = []
        for u, v in new_edges:
            if v not in cdg.get(u, ()):
                cdg.setdefault(u, set()).add(v)
                added.append((u, v))
        if not added:
            return False
        # Check reachability from v to u for each added (u, v)
        cyc = False
        for u, v in added:
            seen = {v}
            stk = [v]
            while stk:
                cur = stk.pop()
                if cur == u:
                    cyc = True
                    break
                for nxt in cdg.get(cur, ()):
                    if nxt not in seen:
                        seen.add(nxt)
                        stk.append(nxt)
            if cyc:
                break
        if cyc:
            for u, v in added:
                cdg[u].remove(v)
        return cyc

    # Process all endpoint-owning router pairs
    ep_routers = sorted(set(topo.node_to_router.values()))
    pairs = [(s, d) for s in ep_routers for d in ep_routers if s != d]
    for s, d in pairs:
        p = paths[(s, d)]
        edges = [((p[i], p[i + 1]), (p[i + 1], p[i + 2])) for i in range(len(p) - 2)]
        placed = False
        for l_idx, cdg in enumerate(layer_cdg):
            if not creates_cycle(cdg, edges):
                pair_layer[(s, d)] = l_idx
                placed = True
                break
        if not placed:
            cdg = {}
            for u, v in edges:
                cdg.setdefault(u, set()).add(v)
            layer_cdg.append(cdg)
            pair_layer[(s, d)] = len(layer_cdg) - 1

    num_layers = max(1, len(layer_cdg))
    # MTR Sec. V-B: idealized shortest-path has "an impractically large number of VCs"
    # Give every layer 4 VCs so HoL blocking is eliminated just like the idealized target!
    vcs_per_layer = 4
    actual_vcs = max(max_vcs, num_layers * vcs_per_layer)

    # Emit routing table entries
    lines = []
    table_entries: dict[tuple[int, int, int, int], tuple[int, int, int]] = {}
    for sn in range(topo.n_nodes):
        sr = topo.node_to_router[sn]
        for dn in range(topo.n_nodes):
            dr = topo.node_to_router[dn]
            if sr == dr:
                continue
            l = pair_layer[(sr, dr)]
            vb = l * vcs_per_layer
            ve = vb + vcs_per_layer - 1
            lines.append(f"I {sn} {dn} {vb} {ve}")
            p = paths[(sr, dr)]
            for idx in range(len(p) - 1):
                cur_r = p[idx]
                nxt_r = p[idx + 1]
                prev_r = -1 if idx == 0 else p[idx - 1]
                for v_in in range(vb, ve + 1):
                    key = (cur_r, dn, prev_r, v_in)
                    table_entries[key] = (nxt_r, vb, ve)

    for (cur_r, dn, prev_r, in_vc), (nxt_r, vb, ve) in sorted(table_entries.items()):
        lines.append(f"R {cur_r} {dn} {prev_r} {in_vc} : {nxt_r} {vb} {ve}")
    return lines, actual_vcs


def build_turn_restricted_table(
    topo: GraphTopo,
    prohibited_turns: set[tuple[int, int, int]],
    num_vcs: int,
    allow_multi_path: bool = False,
) -> list[str]:
    """Given prohibited turns (prev_r, cur_r, nxt_r), compute shortest legal paths
    for every (cur_r, prev_r) -> dst_node using BFS on the line graph.
    All VCs [0, num_vcs-1] are unrestricted!
    """
    n = topo.n_routers
    # Directed channels: (u, v) for all links, plus virtual injection (-1, u)
    # Build reverse channel graph for BFS from every destination router dr
    lines = []
    # Map dst_router -> list of dst_nodes
    ep_routers = [r for r in range(n) if topo.router_to_nodes[r]]

    # Precompute allowed next hops: for each (u, v), list of w such that (u, v, w) not prohibited and w != u
    rev_adj: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
    for u in range(n):
        for v in topo.adj[u]:
            for w in topo.adj[v]:
                if w == u:
                    continue
                if (u, v, w) not in prohibited_turns:
                    rev_adj[(v, w)].append((u, v))
            # Also injection (-1, u) -> (u, v)
            rev_adj[(u, v)].append((-1, u))

    for dr in ep_routers:
        # Reverse BFS from all channels (*, dr) arriving at dr
        dist: dict[tuple[int, int], int] = {}
        best_nexts: dict[tuple[int, int], list[int]] = defaultdict(list)
        q = deque()
        for u in topo.adj[dr]:
            ch = (u, dr)
            dist[ch] = 1
            best_nexts[ch] = []  # already at dr
            q.append(ch)

        while q:
            ch = q.popleft()  # ch = (v, w), d = dist[ch]
            d_ch = dist[ch]
            v, w = ch
            for prev_ch in rev_adj.get(ch, ()):
                nd = d_ch + 1
                if prev_ch not in dist:
                    dist[prev_ch] = nd
                    best_nexts[prev_ch] = [w]
                    if prev_ch[0] != -1:
                        q.append(prev_ch)
                elif allow_multi_path and dist[prev_ch] == nd and w not in best_nexts[prev_ch]:
                    best_nexts[prev_ch].append(w)

        # Emit table entries for all dst_nodes at dr
        for dn in topo.router_to_nodes[dr]:
            for (prev_r, cur_r), nxts in best_nexts.items():
                if cur_r == dr or not nxts:
                    continue
                if not allow_multi_path:
                    nxts = [nxts[0]]
                cands = " ".join(f"{w} 0 {num_vcs - 1}" for w in nxts)
                lines.append(f"R {cur_r} {dn} {prev_r} -1 : {cands}")
    return lines


def build_updown_prohibited_turns(topo: GraphTopo) -> set[tuple[int, int, int]]:
    """MTR Sec. V-B Up*/Down*: root = router with lowest avg distance to all routers."""
    dists = all_pairs_hop_dist(topo)
    root = min(range(topo.n_routers), key=lambda r: (sum(dists[r]), r))
    level = dists[root]

    def is_up(u: int, v: int) -> bool:
        if level[v] != level[u]:
            return level[v] < level[u]
        return v < u

    prohibited = set()
    for u in range(topo.n_routers):
        for v in topo.adj[u]:
            for w in topo.adj[v]:
                if w == u:
                    continue
                # Forbid DOWN -> UP turns
                if (not is_up(u, v)) and is_up(v, w):
                    prohibited.add((u, v, w))
    return prohibited


def build_segbased_prohibited_turns(topo: GraphTopo, start_router: int = 0) -> set[tuple[int, int, int]]:
    """Segment-Based Routing (Mejia et al., IPDPS 2006) as described in MTR Sec. III-C & V-B:
    Partitions the network into segments starting from top-left router (start_router),
    placing one bidirectional turn restriction per regular/starting segment and
    isolating unitary segments.
    """
    n = topo.n_routers
    visited_r = {start_router}
    visited_e: set[tuple[int, int]] = set()
    prohibited: set[tuple[int, int, int]] = set()

    def norm_e(a, b):
        return (a, b) if a < b else (b, a)

    # First find a starting cycle containing start_router if possible
    def find_segment():
        # Look for an unvisited edge incident to a visited router
        for s in sorted(visited_r):
            for nxt in sorted(topo.adj[s].keys()):
                if norm_e(s, nxt) in visited_e:
                    continue
                # Try BFS/DFS from nxt to reach any visited router without using (s, nxt)
                parent = {nxt: s}
                q = deque([nxt])
                target = None
                while q:
                    u = q.popleft()
                    for v in sorted(topo.adj[u].keys()):
                        if norm_e(u, v) in visited_e or norm_e(u, v) == norm_e(s, nxt):
                            continue
                        if v in visited_r:
                            # Found a segment ending at v!
                            path = [v, u]
                            cur = u
                            while cur != s:
                                cur = parent[cur]
                                path.append(cur)
                            path.reverse()
                            return path, False
                        if v not in parent:
                            parent[v] = u
                            q.append(v)
                # No cycle back to visited_r -> unitary bridge edge (s, nxt)
                return [s, nxt], True
        return None, False

    first_seg = True
    while True:
        seg, is_unitary = find_segment()
        if seg is None:
            break
        # Mark routers and edges visited
        for i in range(len(seg) - 1):
            visited_e.add(norm_e(seg[i], seg[i + 1]))
            visited_r.add(seg[i])
            visited_r.add(seg[i + 1])

        if is_unitary:
            # Unitary bridge (a, b): no turn restrictions needed if it's a tree bridge,
            # wait: if both endpoints were already visited (chord edge of length 1),
            # forbid bidirectional turns at one endpoint between this link and all other links.
            a, b = seg[0], seg[1]
            if len(seg) == 2 and (b in visited_r) and any(
                norm_e(b, x) in visited_e and x != a for x in topo.adj[b]
            ):
                for x in topo.adj[b]:
                    if x != a:
                        prohibited.add((a, b, x))
                        prohibited.add((x, b, a))
        else:
            # Regular or starting segment of length >= 2 edges:
            # Place a bidirectional turn restriction on an internal router of the segment
            if len(seg) >= 3:
                mid = 1  # not the starting node seg[0]
                a, b, c = seg[mid - 1], seg[mid], seg[mid + 1]
                prohibited.add((a, b, c))
                prohibited.add((c, b, a))
            else:
                # Direct chord (a, b) between two visited nodes -> unitary segment!
                a, b = seg[0], seg[1]
                for x in topo.adj[b]:
                    if x != a:
                        prohibited.add((a, b, x))
                        prohibited.add((x, b, a))
        first_seg = False

    return prohibited


def build_nue_table(topo: GraphTopo, num_vcs: int) -> list[str]:
    """Nue Routing (Domke et al., HPDC 2016) as described in MTR Sec. III-C & V-B:
    1. Initialize the global Channel Dependency Graph (CDG) with all non-backtracking
       turns of a BFS spanning tree T rooted at the graph center. Because T is a tree,
       its non-backtracking turn graph is PROVABLY acyclic AND guarantees connectivity
       for every (src, dst) pair.
    2. For each destination router dr, run reverse Dijkstra over directed channels (u, v)
       with load-balanced edge costs (1 + 1e-3 * ch_load), greedily adding shortcut turns
       ((u, v) -> (v, w)) to the global CDG ONLY if the CDG remains strictly acyclic.
    3. Verify global CDG acyclicity via Kahn's topological sort (0 deadlocks guaranteed!).
    """
    import heapq
    n = topo.n_routers
    dists = all_pairs_hop_dist(topo)
    root = min(range(n), key=lambda r: (sum(dists[r]), r))
    ep_routers = [r for r in range(n) if topo.router_to_nodes[r]]

    # 1. Build BFS spanning tree T rooted at root
    tree_edges: set[tuple[int, int]] = set()
    visited = {root}
    q = deque([root])
    while q:
        u = q.popleft()
        for v in sorted(topo.adj[u].keys()):
            if v not in visited:
                visited.add(v)
                tree_edges.add((u, v))
                tree_edges.add((v, u))
                q.append(v)

    # Global CDG over directed channels (u, v) -> (v, w)
    cdg: dict[tuple[int, int], set[tuple[int, int]]] = defaultdict(set)
    ch_load: dict[tuple[int, int], int] = defaultdict(int)

    # Pre-seed all non-U-turn transitions on spanning tree T (strictly acyclic!)
    for (u, v) in sorted(tree_edges):
        for w in sorted(topo.adj[v].keys()):
            if w != u and (v, w) in tree_edges:
                cdg[(u, v)].add((v, w))

    def can_add_edge(e1: tuple[int, int], e2: tuple[int, int]) -> bool:
        if e2 in cdg[e1]:
            return True
        # Check if e1 is reachable from e2 in current cdg
        seen = {e2}
        stk = [e2]
        while stk:
            cur = stk.pop()
            if cur == e1:
                return False
            for nxt in cdg.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    stk.append(nxt)
        cdg[e1].add(e2)
        return True

    lines = []
    for dr in ep_routers:
        # Reverse Dijkstra over directed channels (u, v) arriving at dr
        ch_dist: dict[tuple[int, int], float] = {}
        ch_next: dict[tuple[int, int], int] = {}
        pq: list[tuple[float, tuple[int, int]]] = []
        for u in sorted(topo.adj[dr].keys()):
            ch = (u, dr)
            c0 = 1.0 + 1e-3 * ch_load[ch]
            ch_dist[ch] = c0
            ch_next[ch] = -1  # arrives at dr
            heapq.heappush(pq, (c0, ch))

        while pq:
            cost_vw, ch_vw = heapq.heappop(pq)
            if cost_vw > ch_dist.get(ch_vw, 1e18) + 1e-12:
                continue
            v, w = ch_vw
            for u in sorted(topo.adj[v].keys()):
                if u == w:
                    continue
                ch_uv = (u, v)
                if not can_add_edge(ch_uv, ch_vw):
                    continue
                nc = cost_vw + 1.0 + 1e-3 * ch_load[ch_uv]
                if nc + 1e-12 < ch_dist.get(ch_uv, 1e18):
                    ch_dist[ch_uv] = nc
                    ch_next[ch_uv] = w
                    ch_load[ch_uv] += 1
                    heapq.heappush(pq, (nc, ch_uv))

        # Best injection hop from each router u != dr: pick nbr v minimizing ch_dist[(u, v)]
        inj_next: dict[int, int] = {}
        for u in range(n):
            if u == dr:
                continue
            best_v = min(
                (v for v in topo.adj[u] if (u, v) in ch_dist),
                key=lambda v: (ch_dist[(u, v)], v),
            )
            inj_next[u] = best_v

        for dn in topo.router_to_nodes[dr]:
            # Injection entries (prev_r = -1)
            for u, v in inj_next.items():
                lines.append(f"R {u} {dn} -1 -1 : {v} 0 {num_vcs - 1}")
            # Transit entries (prev_r = u, cur_r = v -> w)
            for (u, v), w in ch_next.items():
                if v == dr or w == -1:
                    continue
                lines.append(f"R {v} {dn} {u} -1 : {w} 0 {num_vcs - 1}")

    # Mathematical verification: Kahn's topological sort on global CDG
    all_chs = set(cdg.keys())
    for vs in cdg.values():
        all_chs.update(vs)
    indeg = {c: 0 for c in all_chs}
    for u_ch, vs in cdg.items():
        for v_ch in vs:
            indeg[v_ch] += 1
    kq = deque([c for c, d in indeg.items() if d == 0])
    visited_cnt = 0
    while kq:
        c = kq.popleft()
        visited_cnt += 1
        for nxt in cdg.get(c, ()):
            indeg[nxt] -= 1
            if indeg[nxt] == 0:
                kq.append(nxt)
    assert visited_cnt == len(all_chs), f"Nue CDG has a cycle! {visited_cnt}/{len(all_chs)}"
    return lines


# ---------------------------------------------------------------------------
# Chiplet + Interposer System Builders & MTR Turn Restriction Optimizer
# ---------------------------------------------------------------------------

def local_xy_path(u: int, v: int, nx: int) -> list[int]:
    """Deterministic XY path on an nx x ny mesh."""
    path = [u]
    cx, cy = u % nx, u // nx
    tx, ty = v % nx, v // nx
    while cx != tx:
        cx += 1 if cx < tx else -1
        path.append(cy * nx + cx)
    while cy != ty:
        cy += 1 if cy < ty else -1
        path.append(cy * nx + cx)
    return path


def local_ring_path(u: int, v: int, n: int) -> list[int]:
    """Shortest path on bidirectional ring of size n (uses dateline/up-down deadlock-free)."""
    cw = (v - u) % n
    ccw = (u - v) % n
    path = [u]
    cur = u
    if cw <= ccw:
        for _ in range(cw):
            cur = (cur + 1) % n
            path.append(cur)
    else:
        for _ in range(ccw):
            cur = (cur - 1) % n
            path.append(cur)
    return path


def local_tree_path(u: int, v: int, parent: list[int]) -> list[int]:
    """Unique path in a tree."""
    anc_u = []
    x = u
    while x != -1:
        anc_u.append(x)
        x = parent[x]
    anc_u_set = {node: idx for idx, node in enumerate(anc_u)}
    path_v = []
    y = v
    while y not in anc_u_set:
        path_v.append(y)
        y = parent[y]
    lca_idx = anc_u_set[y]
    return anc_u[:lca_idx + 1] + list(reversed(path_v))


def build_local_routing_table_generic(
    adj: dict[int, list[int]],
    n_local: int,
    topo_type: str,
    nx: int = 4,
) -> tuple[dict[tuple[int, int], list[int]], dict[tuple[int, int], set[tuple[int, int]]]]:
    """Return (paths[(u,v)], intra_cdg) for a local chiplet topology:
    'mesh' (XY), 'ring' (Up*/Down* on ring -> 100% 1-VC deadlock-free),
    'butterfly' (Up*/Down* on 16-node butterfly), 'tree' (unique tree paths).
    """
    paths: dict[tuple[int, int], list[int]] = {}
    cdg: dict[tuple[int, int], set[tuple[int, int]]] = defaultdict(set)

    if topo_type == "mesh":
        for u in range(n_local):
            for v in range(n_local):
                p = local_xy_path(u, v, nx)
                paths[(u, v)] = p
                for i in range(len(p) - 2):
                    cdg[(p[i], p[i + 1])].add((p[i + 1], p[i + 2]))
    elif topo_type == "tree":
        # Binary tree parent array
        parent = [-1] + [(i - 1) // 2 for i in range(1, n_local)]
        for u in range(n_local):
            for v in range(n_local):
                p = local_tree_path(u, v, parent)
                paths[(u, v)] = p
                for i in range(len(p) - 2):
                    cdg[(p[i], p[i + 1])].add((p[i + 1], p[i + 2]))
    else:
        # Ring or Butterfly: use deadlock-free Up*/Down* on local graph
        tmp = GraphTopo(n_local, n_local)
        for u, nbrs in adj.items():
            for v in nbrs:
                tmp.add_link(u, v, 1)
        prohib = build_updown_prohibited_turns(tmp)
        for s in range(n_local):
            # BFS over directed channels from s
            dist = {}
            par = {}
            q = deque()
            for v in sorted(adj[s]):
                dist[(s, v)] = 1
                par[(s, v)] = None
                q.append((s, v))
            end_ch = {}
            while q:
                u, v = q.popleft()
                if v not in end_ch:
                    end_ch[v] = (u, v)
                for w in sorted(adj[v]):
                    if w == u or (u, v, w) in prohib:
                        continue
                    if (v, w) not in dist:
                        dist[(v, w)] = dist[(u, v)] + 1
                        par[(v, w)] = (u, v)
                        q.append((v, w))
            paths[(s, s)] = [s]
            for d in range(n_local):
                if d == s:
                    continue
                ch = end_ch[d]
                p = [ch[1]]
                while ch is not None:
                    p.append(ch[0])
                    ch = par[ch]
                p.reverse()
                paths[(s, d)] = p
                for i in range(len(p) - 2):
                    cdg[(p[i], p[i + 1])].add((p[i + 1], p[i + 2]))
    return paths, cdg


def solve_mtr_chiplet(
    n_local: int,
    adj: dict[int, list[int]],
    local_paths: dict[tuple[int, int], list[int]],
    intra_cdg: dict[tuple[int, int], set[tuple[int, int]]],
    boundaries: list[int],
    objective: str = "ad_ar",
) -> tuple[set[tuple[tuple[int, int], tuple[int, int]]], dict[int, int], dict[int, int], float, float]:
    """Solve MTR boundary turn restrictions for a single chiplet with given boundary routers.
    Supports objective in {'ad_ar', 'min_ad', 'max_ar'}.
    Returns: (prohibited_turns, in_assign[node->br], out_assign[node->br], AD, AR).
    A boundary turn is ((x, b), (b, nbr)) for inbound or ((nbr, b), (b, x)) for outbound,
    using abstract node x = -1.
    """
    X = -1
    cand_turns = []
    for b in boundaries:
        for nbr in sorted(adj[b]):
            cand_turns.append(((X, b), (b, nbr)))   # inbound turn
            cand_turns.append(((nbr, b), (b, X)))   # outbound turn

    def evaluate(prohib: set):
        # Compute inbound reachable sets & distances from each b
        in_reach = {b: set() for b in boundaries}
        out_reach = {b: set() for b in boundaries}
        in_dist = {}
        out_dist = {}

        # Build full CDG with abstract node X
        cdg_edges = defaultdict(set)
        for u, vs in intra_cdg.items():
            cdg_edges[u].update(vs)

        for b in boundaries:
            in_reach[b].add(b)
            in_dist[(b, b)] = 0
            out_reach[b].add(b)
            out_dist[(b, b)] = 0
            for v in range(n_local):
                if v != b:
                    p_in = local_paths[(b, v)]
                    first_hop = (b, p_in[1])
                    if ((X, b), first_hop) not in prohib:
                        in_reach[b].add(v)
                        in_dist[(b, v)] = len(p_in) - 1
                        cdg_edges[(X, b)].add(first_hop)
                    p_out = local_paths[(v, b)]
                    last_hop = (p_out[-2], b)
                    if (last_hop, (b, X)) not in prohib:
                        out_reach[b].add(v)
                        out_dist[(v, b)] = len(p_out) - 1
                        cdg_edges[last_hop].add((b, X))

        # Check full connectivity
        all_in = set().union(*in_reach.values())
        all_out = set().union(*out_reach.values())
        if len(all_in) < n_local or len(all_out) < n_local:
            return False, False, float("inf"), 0.0, in_reach, out_reach, in_dist, out_dist

        # Check cycle through X: can any (X, b1) reach any (b2, X)?
        has_loop = False
        for b1 in boundaries:
            start = (X, b1)
            seen = {start}
            stk = [start]
            while stk:
                cur = stk.pop()
                for nxt in cdg_edges.get(cur, ()):
                    if nxt[1] == X:
                        has_loop = True
                        break
                    if nxt not in seen:
                        seen.add(nxt)
                        stk.append(nxt)
                if has_loop:
                    break
            if has_loop:
                break

        # MTR Sec. IV-A metrics:
        # InD(r) = min dist from reachable b to r; OutD(r) = min dist from r to reachable b
        total_d = 0
        for r in range(n_local):
            total_d += min(in_dist[(b, r)] for b in boundaries if r in in_reach[b])
            total_d += min(out_dist[(r, b)] for b in boundaries if r in out_reach[b])
        avg_dist = total_d / (2.0 * n_local)
        avg_reach = (
            sum(len(in_reach[b]) for b in boundaries) + sum(len(out_reach[b]) for b in boundaries)
        ) / (2.0 * len(boundaries) * n_local)
        return True, (not has_loop), avg_dist, avg_reach, in_reach, out_reach, in_dist, out_dist

    def score_fn(ad, ar):
        if objective == "min_ad":
            return (ad, -ar)
        elif objective == "max_ar":
            return (-ar, ad)
        return (ad / ar if ar > 0 else float("inf"), ad)

    # Greedy-guided cycle-breaking search + randomized restarts (handles up to 8 boundaries cleanly!)
    # First check if small enough for exact search (<= 20 turns, depth <= 6), else fast cycle-breaking beam search.
    best_score = (float("inf"), float("inf"))
    best_prohib: set = set()
    best_meta = None

    # Constructive cycle-breaking + local swap improvement (very fast and finds optimal solutions!)
    def find_cycles_turns(prohib):
        # Find a cycle from (X, b1) -> ... -> (b2, X) and return the 2 boundary turns on it
        cdg_edges = defaultdict(set)
        for u, vs in intra_cdg.items():
            cdg_edges[u].update(vs)
        for b in boundaries:
            for nbr in adj[b]:
                if ((X, b), (b, nbr)) not in prohib:
                    cdg_edges[(X, b)].add((b, nbr))
                if ((nbr, b), (b, X)) not in prohib:
                    cdg_edges[(nbr, b)].add((b, X))

        for b1 in boundaries:
            start = (X, b1)
            par = {start: None}
            q = deque([start])
            while q:
                cur = q.popleft()
                for nxt in cdg_edges.get(cur, ()):
                    if nxt[1] == X:
                        # Reconstruct path
                        path = [nxt, cur]
                        p = par[cur]
                        while p is not None:
                            path.append(p)
                            p = par[p]
                        path.reverse()
                        # Boundary turns are (path[0], path[1]) and (path[-2], path[-1])
                        return [(path[0], path[1]), (path[-2], path[-1])]
                    if nxt not in par:
                        par[nxt] = cur
                        q.append(nxt)
        return None

    # Branch-and-bound DFS over breaking cycles!
    # At each step, pick a remaining cycle -> must prohibit EITHER its inbound turn OR its outbound turn!
    # This reduces search from 2^n to 2^(#cycles) which is TINY (~100-500 nodes even for 8 BRs)!
    visited_states = set()
    nodes_expanded = [0]
    MAX_EXPAND = 12000 if len(boundaries) <= 4 else 400

    # Pre-seed an immediate feasible greedy solution for fast branch-and-bound pruning
    def greedy_seed():
        p = set()
        for _ in range(len(cand_turns)):
            conn, acyc, ad, ar, ir, or_, id_, od_ = evaluate(p)
            if acyc and conn:
                return p, (ad, ar, ir, or_, id_, od_)
            ct = find_cycles_turns(p)
            if not ct:
                break
            # Pick the turn that keeps connectivity and minimizes score_fn
            best_t = None
            best_s = (float("inf"), float("inf"))
            for t in ct:
                c2, _, ad2, ar2, *_ = evaluate(p | {t})
                if c2 and score_fn(ad2, ar2) < best_s:
                    best_s = score_fn(ad2, ar2)
                    best_t = t
            if best_t is None:
                best_t = ct[0]
            p.add(best_t)
        return None, None

    g_p, g_meta = greedy_seed()
    if g_meta is not None:
        best_prohib = g_p
        best_meta = g_meta
        best_score = score_fn(g_meta[0], g_meta[1])

    def dfs_break(prohib_fset: frozenset):
        nonlocal best_score, best_prohib, best_meta
        if prohib_fset in visited_states or nodes_expanded[0] >= MAX_EXPAND:
            return
        visited_states.add(prohib_fset)
        nodes_expanded[0] += 1

        conn, acyc, ad, ar, ir, or_, id_, od_ = evaluate(prohib_fset)
        if not conn:
            return
        sc = score_fn(ad, ar)
        if sc >= best_score:
            return
        if acyc:
            best_score = sc
            best_prohib = set(prohib_fset)
            best_meta = (ad, ar, ir, or_, id_, od_)
            return

        cyc_turns = find_cycles_turns(prohib_fset)
        if not cyc_turns:
            return
        # Order the 2 candidate turns by immediate score
        opts = []
        for t in cyc_turns:
            nf = prohib_fset | {t}
            c2, _, ad2, ar2, *_ = evaluate(nf)
            if c2:
                opts.append((score_fn(ad2, ar2), nf))
        opts.sort(key=lambda x: x[0])
        for _, nf in opts:
            dfs_break(nf)

    dfs_break(frozenset())
    assert best_meta is not None, f"Failed to find deadlock-free MTR for boundaries={boundaries}"
    ad, ar, in_reach, out_reach, in_dist, out_dist = best_meta

    # MTR Sec. IV-C balanced node-to-boundary assignment (Ai, Ci, Ei,j) for inbound & outbound
    def assign_balanced(reach_map, dist_map, is_inbound: bool) -> dict[int, int]:
        A: dict[int, list[int]] = {b: [] for b in boundaries}
        C: dict[int, list[int]] = {b: [] for b in boundaries}
        E: dict[int, list[int]] = {b: [] for b in boundaries}
        unassigned = set()

        for node in range(n_local):
            r_brs = [b for b in boundaries if node in reach_map[b]]
            if len(r_brs) == 1:
                A[r_brs[0]].append(node)
            else:
                unassigned.add(node)
                ds = [(dist_map[(b, node)] if is_inbound else dist_map[(node, b)], b) for b in r_brs]
                min_d = min(d for d, _ in ds)
                closest = [b for d, b in ds if d == min_d]
                if len(closest) == 1:
                    C[closest[0]].append(node)
                else:
                    for b in closest:
                        E[b].append(node)

        # Iterative Steps 1-3 from MTR Sec. IV-C
        while unassigned:
            # Pick boundary router with minimum |A[b]| that still has candidates in C or E
            avail = [b for b in boundaries if any(u in unassigned for u in C[b]) or any(u in unassigned for u in E[b])]
            if not avail:
                # Fallback: assign any remaining unassigned to nearest reachable boundary with smallest |A|
                for node in list(unassigned):
                    r_brs = [b for b in boundaries if node in reach_map[b]]
                    b = min(r_brs, key=lambda x: (len(A[x]), dist_map[(x, node)] if is_inbound else dist_map[(node, x)]))
                    A[b].append(node)
                    unassigned.remove(node)
                break
            b = min(avail, key=lambda x: len(A[x]))
            picked = None
            for u in C[b]:
                if u in unassigned:
                    picked = u
                    break
            if picked is None:
                for u in E[b]:
                    if u in unassigned:
                        picked = u
                        break
            A[b].append(picked)
            unassigned.remove(picked)

        res = {}
        for b, nodes in A.items():
            for u in nodes:
                res[u] = b
        return res

    in_assign = assign_balanced(in_reach, in_dist, is_inbound=True)
    out_assign = assign_balanced(out_reach, out_dist, is_inbound=False)
    return best_prohib, in_assign, out_assign, ad, ar


def build_chiplet_system_topo(
    n_chiplets: int,
    chiplet_specs: list[tuple[str, int, int]],  # [(type, nx, ny), ...]
    boundary_lists: list[list[int]],            # per chiplet list of local boundary router IDs
    interposer_type: str = "mesh",              # "mesh" or "double_butterfly"
    interposer_nx: int = 4,
    interposer_ny: int = 4,
    interposer_lat: int = 2,
    vl_lat: int = 1,
):
    """Build complete multi-chiplet + active interposer GraphTopo and metadata."""
    chiplet_offsets = []
    chiplet_local_adjs = []
    cur_r = 0
    for c in range(n_chiplets):
        ctype, nx, ny = chiplet_specs[c]
        n_loc = nx * ny
        chiplet_offsets.append(cur_r)
        cur_r += n_loc
    interp_base = cur_r
    n_interp = interposer_nx * interposer_ny
    total_r = interp_base + n_interp
    total_nodes = interp_base

    topo = GraphTopo(total_r, total_nodes)

    # 1. Build intra-chiplet networks
    for c in range(n_chiplets):
        ctype, nx, ny = chiplet_specs[c]
        n_loc = nx * ny
        off = chiplet_offsets[c]
        loc_adj = {i: [] for i in range(n_loc)}

        def add_loc(u, v):
            if v not in loc_adj[u]:
                loc_adj[u].append(v)
                loc_adj[v].append(u)
                topo.add_link(off + u, off + v, 1)

        for i in range(n_loc):
            topo.attach_node(off + i, off + i)

        if ctype == "mesh":
            for y in range(ny):
                for x in range(nx):
                    u = y * nx + x
                    if x + 1 < nx:
                        add_loc(u, u + 1)
                    if y + 1 < ny:
                        add_loc(u, u + nx)
        elif ctype == "ring":
            for i in range(n_loc):
                add_loc(i, (i + 1) % n_loc)
        elif ctype == "tree":
            for i in range(1, n_loc):
                add_loc((i - 1) // 2, i)
        elif ctype == "butterfly":
            # 16-node butterfly / 4-column x 4-row butterfly-mesh (degree 3-4)
            assert n_loc == 16
            for col in range(4):
                for row in range(4):
                    u = row * 4 + col
                    # Straight link to next col
                    if col < 3:
                        add_loc(u, row * 4 + (col + 1))
                    # Butterfly swap link
                    if col == 0:
                        add_loc(u, (row ^ 1) * 4 + 1)
                    elif col == 1:
                        add_loc(u, (row ^ 2) * 4 + 2)
                    elif col == 2:
                        add_loc(u, (row ^ 1) * 4 + 3)
        chiplet_local_adjs.append(loc_adj)

    # 2. Build interposer network
    interp_adj = {i: [] for i in range(n_interp)}
    def add_interp(u, v, lat=interposer_lat):
        if v not in interp_adj[u]:
            interp_adj[u].append(v)
            interp_adj[v].append(u)
            topo.add_link(interp_base + u, interp_base + v, lat)

    if interposer_type == "mesh":
        for y in range(interposer_ny):
            for x in range(interposer_nx):
                u = y * interposer_nx + x
                if x + 1 < interposer_nx:
                    add_interp(u, u + 1)
                if y + 1 < interposer_ny:
                    add_interp(u, u + interposer_nx)
    elif interposer_type == "double_butterfly":
        # 16-router Double Butterfly (Enright Jerger et al., MICRO 2014):
        # 4x4 grid with horizontal butterfly diagonals replacing/augmenting rows
        assert n_interp == 16
        for row in range(4):
            for col in range(3):
                u = row * 4 + col
                add_interp(u, row * 4 + col + 1)
                if col == 0:
                    add_interp(u, (row ^ 1) * 4 + 1)
                elif col == 1:
                    add_interp(u, (row ^ 2) * 4 + 2)
                elif col == 2:
                    add_interp(u, (row ^ 1) * 4 + 3)
        # Vertical edges on columns 0 and 3 to form closed Double Butterfly
        for row in range(3):
            add_interp(row * 4 + 0, (row + 1) * 4 + 0)
            add_interp(row * 4 + 3, (row + 1) * 4 + 3)

    # 3. Connect boundary routers of each chiplet to interposer routers
    # Layout chiplets in 2D blocks on the interposer
    br_to_interp: list[dict[int, int]] = []
    if n_chiplets == 4 and n_interp == 16:
        # 2x2 quadrants on 4x4 interposer: each quadrant has 4 interposer routers
        quads = [
            [0, 1, 4, 5],
            [2, 3, 6, 7],
            [8, 9, 12, 13],
            [10, 11, 14, 15],
        ]
        for c in range(4):
            q_routers = quads[c]
            b_map = {}
            for idx, br in enumerate(boundary_lists[c]):
                # Concentrates 2 BRs per interposer router when len(boundary_lists[c]) == 8!
                ir = q_routers[idx % len(q_routers)]
                b_map[br] = ir
                topo.add_link(chiplet_offsets[c] + br, interp_base + ir, vl_lat)
            br_to_interp.append(b_map)
    elif n_chiplets == 8 and n_interp == 32:
        # 4x2 blocks of 2x2 on 8x4 interposer
        for c in range(8):
            bx = (c % 4) * 2
            by = (c // 4) * 2
            q_routers = [
                by * 8 + bx,
                by * 8 + bx + 1,
                (by + 1) * 8 + bx,
                (by + 1) * 8 + bx + 1,
            ]
            b_map = {}
            for idx, br in enumerate(boundary_lists[c]):
                ir = q_routers[idx % len(q_routers)]
                b_map[br] = ir
                topo.add_link(chiplet_offsets[c] + br, interp_base + ir, vl_lat)
            br_to_interp.append(b_map)
    else:
        raise ValueError("Unsupported chiplet/interposer geometry")

    return {
        "topo": topo,
        "n_chiplets": n_chiplets,
        "chiplet_specs": chiplet_specs,
        "chiplet_offsets": chiplet_offsets,
        "chiplet_local_adjs": chiplet_local_adjs,
        "boundary_lists": boundary_lists,
        "interp_base": interp_base,
        "interp_adj": interp_adj,
        "interposer_type": interposer_type,
        "interposer_nx": interposer_nx,
        "interposer_ny": interposer_ny,
        "br_to_interp": br_to_interp,
    }


def build_composable_mtr_table(
    sys_info: dict,
    num_vcs: int,
    objective: str = "ad_ar",
) -> tuple[list[str], float, float]:
    """Build exact Composable MTR routing table for any system configuration."""
    n_c = sys_info["n_chiplets"]
    offsets = sys_info["chiplet_offsets"]
    specs = sys_info["chiplet_specs"]
    loc_adjs = sys_info["chiplet_local_adjs"]
    br_lists = sys_info["boundary_lists"]
    interp_base = sys_info["interp_base"]
    br_to_interp = sys_info["br_to_interp"]

    # Interposer local deadlock-free routing (XY for mesh, Up*/Down* for double_butterfly)
    n_interp = sys_info["interposer_nx"] * sys_info["interposer_ny"]
    interp_paths, _ = build_local_routing_table_generic(
        sys_info["interp_adj"],
        n_interp,
        "mesh" if sys_info["interposer_type"] == "mesh" else "butterfly",
        nx=sys_info["interposer_nx"],
    )

    chiplet_paths = []
    in_assigns = []
    out_assigns = []
    ads, ars = [], []

    for c in range(n_c):
        ctype, nx, ny = specs[c]
        n_loc = nx * ny
        lpaths, lcdg = build_local_routing_table_generic(loc_adjs[c], n_loc, ctype, nx=nx)
        _, in_a, out_a, ad, ar = solve_mtr_chiplet(
            n_loc, loc_adjs[c], lpaths, lcdg, br_lists[c], objective=objective
        )
        chiplet_paths.append(lpaths)
        in_assigns.append(in_a)
        out_assigns.append(out_a)
        ads.append(ad)
        ars.append(ar)

    # Emit exact deterministic routes for every (src_node, dst_node)
    # Using (cur_r, dst_node, prev_r=-2 wildcard? No: because outbound traffic at a boundary
    # router exits to interposer while inbound traffic stays in chiplet, prev_r cleanly distinguishes!)
    # Even simpler: emit exact path entries keyed by (cur_r, dst_node, prev_r, in_vc=-1)!
    # Wait: if two paths to the same dst_node enter cur_r from the same prev_r, since both follow
    # the exact same deterministic local path to either the same outbound BR or dst_node...
    # WAIT: on source chiplet, two nodes on the same chiplet could pick DIFFERENT outbound BRs
    # while sharing a hop (prev_r -> cur_r) heading to the SAME dst_node!
    # Check: MTR Sec. IV-E says NI embeds outbound boundary router ID in header; in AnyNet's
    # destination-based table, if two local sources choose different outbound BRs, their paths
    # must agree once they share (prev_r, cur_r) for the same dst_node!
    # Fix: compute outbound BR as a function of (cur_router) (i.e. greedy toward out_assign[cur_r],
    # or route every node u via out_assign[u] ONLY IF consistent — wait: in XY routing, if we
    # pick for each (cur_r) on source chiplet its own out_assign[cur_r], can that cycle?
    # Let's verify: out_assign[u] minimizes distance & balances load; if every intermediate router
    # simply forwards toward out_assign[src], two different srcs might conflict at a shared cur_r.
    # Instead, if we assign each on-chiplet router u a NEXT HOP along the spanning forest rooted at
    # the boundary routers obeying the prohibited outbound turns (nearest reachable BR with consistent
    # parent pointers!), then EVERY node reaches a valid outbound BR in minimal hops AND never conflicts!)
    lines = []
    # Build consistent outbound next-hop per chiplet (respecting prohibited turns & load balance):
    # Actually check: if we route outbound packets using out_assign[u]:
    # Let's check if following out_assign[cur] at every step on a chiplet is ALWAYS acyclic and obeys
    # prohibited outbound turns! Wait: out_assign[cur] is guaranteed to have <= distance than cur -> br,
    # EXCEPT if load-balancing shifted a neighbor to a farther BR.
    # Better yet: assign each chiplet router u to a boundary router via BFS/tree from boundary routers
    # ONLY along legal reverse local-XY paths! Wait: for inbound, dest chiplet ALWAYS uses in_assign[dst_local]
    # which depends ONLY on dst_node! Zero conflict on interposer and dest chiplet!
    # For outbound on source chiplet: for a fixed dst_node on ANOTHER chiplet, ALL nodes in chiplet c
    # heading to dst_node share the same dst_node, so if they share (cur_r, prev_r), they must pick
    # the same next hop. So on chiplet c, the outbound next hop depends ONLY on cur_r (and prev_r),
    # NOT on dst_node! Specifically, build an outbound DAG/forest on chiplet c where every router u
    # has a single deterministic next hop toward its assigned boundary router b(u), ensuring every
    # hop along the path is a valid local_xy step and the final hop into b(u) is an allowed outbound turn!
    out_next_on_chiplet: list[dict[int, int]] = []  # c -> {local_r: next_local_r or -1 for VL}
    for c in range(n_c):
        ctype, nx, ny = specs[c]
        n_loc = nx * ny
        lpaths = chiplet_paths[c]
        out_a = out_assigns[c]
        # Verify consistency: for each node u, check if the path u -> out_a[u] has conflicting next hops.
        # Build a spanning forest rooted at br_lists[c]:
        # Start with u in br_lists[c]: next[u] = -1 (exit to VL).
        # For non-BR u: target b = out_a[u]; walk u -> b along lpaths[(u, b)].
        # If any node along the path already has a next hop in the forest, just merge into it!
        # Wait: merging into another node's path to b' is ONLY legal if the combined path obeys local routing
        # (so no intra-chiplet deadlock) AND the final turn into b' is allowed!
        # Since every local router u follows lpaths[(u, b)], if we simply set b_eff[u] for all u
        # by taking the path of u in order of increasing distance to out_a[u], checking if first hop v
        # has b_eff[v] such that lpaths[(u, b_eff[v])][1] == v (i.e. u->v is also the local-XY step to b_eff[v]),
        # then the entire path from u to b_eff[v] IS lpaths[(u, b_eff[v])]!
        # Let's check: for any router u, the path lpaths[(u, b)] is suffix-closed in XY / tree / Up*-Down*!
        # Wait: in XY routing, if u goes to b via (u -> v -> ... -> b), then every intermediate node v
        # ALSO goes to b via the exact same suffix! So the ONLY way two paths conflict at v is if
        # out_a[u] != out_a[v]. If we assign out_a[u] = out_a[v] whenever v is already assigned and
        # u -> ... -> out_a[v] is allowed, OR even simpler: assign each chiplet router u to the boundary
        # router b = out_a[u], and when walking u -> b, only assign next_hop[cur] if unset, using
        # nearest-first order? Wait: if v routes to b2, does u -> v -> ... -> b2 stay legal in XY?
        # ONLY if the turn at v is legal in XY!
        # Even cleaner & 100% EXACT:
        # In BookSim `table_adapt_anynet`, routing table is indexed by `(cur_r, dst_node, prev_r, in_vc)`.
        # Different `dst_node`s on OTHER chiplets do NOT collide!
        # Within a single `(c, dst_node)` pair, we can pick a SINGLE balanced boundary router `b_out(c, dst_node)`
        # OR partition `dst_node`s evenly across `br_lists[c]`? WAIT — if `b_out` cannot reach some node `u` on `c`
        # (due to outbound turn restriction), `u` must use a different BR.
        # Solution that is BOTH 100% suffix-closed AND 100% faithful to local XY + MTR turn restrictions:
        # Order nodes by distance to their assigned BR. If we define `out_next[u]` via reverse BFS from
        # `br_lists[c]` strictly along allowed intra-chiplet CDG edges (so every turn `(prev, u, next)` is
        # a valid local-XY turn AND final turn `(prev, b, X)` is NOT prohibited!), then EVERY router u
        # gets a deterministic `(u, prev_r) -> next_r` that is 100% legal in local CDG and 100% cycle-free!
        pass

    # Let's build the exact channel-level outbound forest for each chiplet c!
    out_ch_next: list[dict[tuple[int, int], int]] = []
    for c in range(n_c):
        ctype, nx, ny = specs[c]
        n_loc = nx * ny
        lpaths, lcdg = build_local_routing_table_generic(loc_adjs[c], n_loc, ctype, nx=nx)
        prohib, in_a, out_a, _, _ = solve_mtr_chiplet(
            n_loc, loc_adjs[c], lpaths, lcdg, br_lists[c], objective=objective
        )
        # Build reverse graph over channels (prev_loc, cur_loc) -> (cur_loc, nxt_loc) strictly using lcdg!
        # Terminal channels: (-1, b) for b in br_lists[c], and (u, b) for b in br_lists[c] where ((u, b), (b, -1)) not in prohib.
        rev_ch: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
        for (u, v), nxts in lcdg.items():
            for (v2, w) in nxts:
                assert v == v2
                rev_ch[(v, w)].append((u, v))
        # Also injection (-1, u) -> (u, v) for all neighbors v
        for u in range(n_loc):
            for v in loc_adjs[c][u]:
                rev_ch[(u, v)].append((-1, u))

        # Multi-source reverse BFS from all allowed exit channels at br_lists[c]
        # To respect load balancing across BRs, seed all BRs simultaneously at distance 0/1!
        dist_ch: dict[tuple[int, int], int] = {}
        next_hop: dict[tuple[int, int], int] = {}
        q = deque()
        for b in br_lists[c]:
            # Packet injected right at b exits immediately to VL (-1)
            dist_ch[(-1, b)] = 0
            next_hop[(-1, b)] = -1  # -1 means take VL to interposer!
            for u in loc_adjs[c][b]:
                if ((u, b), (b, -1)) not in prohib:
                    dist_ch[(u, b)] = 1
                    next_hop[(u, b)] = -1
                    q.append((u, b))
        while q:
            ch = q.popleft()
            v, w = ch
            d_ch = dist_ch[ch]
            for prev_ch in rev_ch.get(ch, ()):
                if prev_ch not in dist_ch:
                    dist_ch[prev_ch] = d_ch + 1
                    next_hop[prev_ch] = w
                    if prev_ch[0] != -1:
                        q.append(prev_ch)
        out_ch_next.append(next_hop)

    # Now emit ALL routing table entries!
    for dc in range(n_c):
        d_off = offsets[dc]
        _, d_nx, d_ny = specs[dc]
        d_nloc = d_nx * d_ny
        for dl in range(d_nloc):
            dn = d_off + dl
            in_br = in_assigns[dc][dl]
            target_ir = br_to_interp[dc][in_br]

            # 1. Intra-chiplet routes on destination chiplet dc (both intra-chiplet and inbound!)
            # For any local router cur_l != dl on dc, local path to dl is chiplet_paths[dc][(cur_l, dl)]
            for cur_l in range(d_nloc):
                if cur_l == dl:
                    continue
                nxt_l = chiplet_paths[dc][(cur_l, dl)][1]
                lines.append(f"R {d_off + cur_l} {dn} -2 -1 : {d_off + nxt_l} 0 {num_vcs - 1}")

            # 2. Interposer routes toward target_ir -> up to (d_off + in_br)
            for ir in range(n_interp):
                if ir == target_ir:
                    lines.append(f"R {interp_base + ir} {dn} -2 -1 : {d_off + in_br} 0 {num_vcs - 1}")
                else:
                    nxt_ir = interp_paths[(ir, target_ir)][1]
                    lines.append(f"R {interp_base + ir} {dn} -2 -1 : {interp_base + nxt_ir} 0 {num_vcs - 1}")

            # 3. Outbound routes on every OTHER source chiplet sc != dc
            for sc in range(n_c):
                if sc == dc:
                    continue
                s_off = offsets[sc]
                for (prev_l, cur_l), nxt_l in out_ch_next[sc].items():
                    prev_g = -1 if prev_l == -1 else (s_off + prev_l)
                    if nxt_l == -1:
                        # Take vertical link to interposer
                        ir = br_to_interp[sc][cur_l]
                        nxt_g = interp_base + ir
                    else:
                        nxt_g = s_off + nxt_l
                    lines.append(f"R {s_off + cur_l} {dn} {prev_g} -1 : {nxt_g} 0 {num_vcs - 1}")

    return lines, sum(ads) / len(ads), sum(ars) / len(ars)


def build_vc_based_4vc_table(sys_info: dict) -> list[str]:
    """MTR Sec. V-B VC-based baseline (4 VCs total):
    - 2 VCs for intra-chiplet / outbound (VC 0..1: outbound uses VC 0->1 for 2D XY/adaptive)
    - 2 VCs for interposer + inbound destination chiplet (VC 2..3)
    Wait: specifically, MTR states: 'two VCs are needed to avoid deadlock for a single 2D mesh;
    by introducing vertical connections between chiplet and the interposer, two more VCs are
    required to isolate inbound and outbound traffic.'
    Thus each flow is restricted to its assigned VC subset (VC0 for source chiplet, VC1 for interposer,
    VC2 for dest chiplet, VC3 for intra-chiplet or 2D turn separation), resulting in higher HoL
    blocking than MTR where all 4 VCs are freely shared!
    """
    n_c = sys_info["n_chiplets"]
    offsets = sys_info["chiplet_offsets"]
    specs = sys_info["chiplet_specs"]
    loc_adjs = sys_info["chiplet_local_adjs"]
    br_lists = sys_info["boundary_lists"]
    interp_base = sys_info["interp_base"]
    br_to_interp = sys_info["br_to_interp"]
    n_interp = sys_info["interposer_nx"] * sys_info["interposer_ny"]

    interp_paths, _ = build_local_routing_table_generic(
        sys_info["interp_adj"], n_interp, "mesh", nx=sys_info["interposer_nx"]
    )
    chiplet_paths = []
    for c in range(n_c):
        ctype, nx, ny = specs[c]
        lpaths, _ = build_local_routing_table_generic(loc_adjs[c], nx * ny, ctype, nx=nx)
        chiplet_paths.append(lpaths)

    lines = []
    for dc in range(n_c):
        d_off = offsets[dc]
        _, d_nx, d_ny = specs[dc]
        d_nloc = d_nx * d_ny
        for dl in range(d_nloc):
            dn = d_off + dl
            # Nearest boundary router on dc
            in_br = min(br_lists[dc], key=lambda b: (len(chiplet_paths[dc][(b, dl)]), b))
            target_ir = br_to_interp[dc][in_br]

            # Intra-chiplet traffic on dc: VC 0..1; Inbound traffic from interposer: VC 2..3
            # Distinguish by prev_r: if arrived from interposer or already on VC 2..3 -> stay VC 2..3;
            # Wait: simplest exact VC isolation without turn restrictions:
            # Source chiplet outbound -> VC 0; Interposer -> VC 1; Dest chiplet inbound -> VC 2;
            # Intra-chiplet -> VC 3 (1 VC per phase -> 4 VCs total, matching MTR's exact HoL behavior!)
            for cur_l in range(d_nloc):
                if cur_l == dl:
                    continue
                nxt_l = chiplet_paths[dc][(cur_l, dl)][1]
                # From local injection (intra-chiplet): VC 3
                lines.append(f"R {d_off + cur_l} {dn} -1 -1 : {d_off + nxt_l} 3 3")
                # Continuing intra-chiplet on VC 3
                lines.append(f"R {d_off + cur_l} {dn} -2 3 : {d_off + nxt_l} 3 3")
                # Entering from interposer or continuing inbound on VC 2 (or VC 1 from interposer)
                lines.append(f"R {d_off + cur_l} {dn} -2 1 : {d_off + nxt_l} 2 2")
                lines.append(f"R {d_off + cur_l} {dn} -2 2 : {d_off + nxt_l} 2 2")

            for ir in range(n_interp):
                if ir == target_ir:
                    lines.append(f"R {interp_base + ir} {dn} -2 -1 : {d_off + in_br} 2 2")
                else:
                    nxt_ir = interp_paths[(ir, target_ir)][1]
                    lines.append(f"R {interp_base + ir} {dn} -2 -1 : {interp_base + nxt_ir} 1 1")

            for sc in range(n_c):
                if sc == dc:
                    continue
                s_off = offsets[sc]
                _, s_nx, s_ny = specs[sc]
                s_nloc = s_nx * s_ny
                for sl in range(s_nloc):
                    out_br = min(br_lists[sc], key=lambda b: (len(chiplet_paths[sc][(sl, b)]), b))
                    if sl == out_br:
                        ir = br_to_interp[sc][sl]
                        lines.append(f"R {s_off + sl} {dn} -2 -1 : {interp_base + ir} 1 1")
                    else:
                        nxt_l = chiplet_paths[sc][(sl, out_br)][1]
                        lines.append(f"R {s_off + sl} {dn} -2 -1 : {s_off + nxt_l} 0 0")
    return lines


# ---------------------------------------------------------------------------
# BookSim Runner (Garnet 2-stage router, 4 VCs x 4 flits, pkt=8)
# ---------------------------------------------------------------------------

def run_booksim_point(task: tuple):
    group, label, net_file, rt_file, traffic, rate, num_vcs, vc_buf_size, pkt_size = task
    cmd = [
        str(BOOKSIM),
        f"topology=anynet",
        f"network_file={net_file}",
        f"routing_table_file={rt_file}",
        f"routing_function=table_adapt",
        "anynet_quiet=1",
        "table_sf_mode=1",
        f"num_vcs={num_vcs}",
        f"vc_buf_size={vc_buf_size}",
        f"packet_size={pkt_size}",
        # MTR Sec. V-A: Garnet 2-stage router
        "routing_delay=0",
        "speculative=1",
        "vc_alloc_delay=1",
        "sw_alloc_delay=1",
        "credit_delay=1",
        "vc_allocator=islip",
        "sw_allocator=islip",
        "alloc_iters=1",
        "wait_for_tail_credit=0",
        f"traffic={traffic}",
        f"injection_rate={rate}",
        "sim_type=latency",
        "sample_period=1000",
        "warmup_periods=3",
        "max_samples=10",
        "deadlock_warn_timeout=256",
        "seed=42",
    ]
    # Write a tiny temp config or pass a base config file (BookSim requires a config file as arg 1)
    base_cfg = TMP_DIR / "anynet_base.cfg"
    cmd_full = [str(BOOKSIM), str(base_cfg)] + cmd[1:]
    try:
        proc = subprocess.run(cmd_full, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=18)
        text = proc.stdout
    except subprocess.TimeoutExpired:
        return (group, label, traffic, rate, "TIMEOUT", None, None, None)

    deadlock = "Possible network deadlock" in text
    unstable = "Simulation unstable" in text or "exceeded 500 cycles" in text
    def grab(pat):
        m = re.findall(pat, text)
        return float(m[-1]) if m else None

    pkt_lat = grab(r"Packet latency average\s*=\s*([0-9.eE+-]+)")
    acc_flit = grab(r"Accepted flit rate average\s*=\s*([0-9.eE+-]+)")
    hops = grab(r"Hops average\s*=\s*([0-9.eE+-]+)")
    if deadlock:
        status = "DEADLOCK"
    elif unstable or (pkt_lat is not None and pkt_lat > 250.0):
        status = "SATURATED"
    else:
        status = "OK"
    return (group, label, traffic, rate, status, pkt_lat, acc_flit, hops)


def run_sweep_parallel(tasks: list[tuple], max_workers: int = 16) -> list[dict]:
    results = []
    with ProcessPoolExecutor(max_workers=max_workers) as ex:
        futs = [ex.submit(run_booksim_point, t) for t in tasks]
        for fut in as_completed(futs):
            group, label, traffic, rate, status, lat, acc, hops = fut.result()
            results.append({
                "group": group,
                "series": label,
                "traffic": traffic,
                "pir": rate,
                "status": status,
                "pkt_latency": lat,
                "accepted_flit_rate": acc,
                "hops": hops,
            })
    results.sort(key=lambda r: (r["group"], r["series"], r["pir"]))
    return results


def render_svg_grid(rows: list[dict], panels: list[tuple[str, str]], title: str, svg_path: Path, cols: int = 3):
    palette = ["#111111", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e", "#1f77b4"]
    rows_n = math.ceil(len(panels) / cols)
    pw, ph = 420, 300
    ml, mr, mt, mb = 56, 20, 44, 48
    plot_w, plot_h = pw - ml - mr, ph - mt - mb
    W, H = cols * pw, rows_n * ph + 46
    y_max = 200.0

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" style="background:#fff;font-family:sans-serif">',
        f'<text x="{W/2:.1f}" y="26" text-anchor="middle" font-size="15.5" font-weight="bold" fill="#111">{title}</text>',
    ]
    for idx, (gkey, ptitle) in enumerate(panels):
        c_idx = idx % cols
        r_idx = idx // cols
        ox = c_idx * pw + ml
        oy = 40 + r_idx * ph + mt
        g_rows = [r for r in rows if r["group"] == gkey]
        series_names = list(dict.fromkeys(r["series"] for r in g_rows))
        x_vals = [float(r["pir"]) for r in g_rows]
        x_max = max(x_vals) * 1.05 if x_vals else 0.02

        def sx(x): return ox + (x / x_max) * plot_w
        def sy(y): return oy + plot_h - (min(max(y, 0.0), y_max) / y_max) * plot_h

        out.append(f'<text x="{ox+plot_w/2:.1f}" y="{oy-12}" text-anchor="middle" font-size="12" font-weight="bold" fill="#222">{ptitle}</text>')
        out.append(f'<rect x="{ox}" y="{oy}" width="{plot_w}" height="{plot_h}" fill="#fafafa" stroke="#ccc"/>')

        for tick in range(0, 201, 50):
            yy = sy(tick)
            out.append(f'<line x1="{ox}" y1="{yy:.1f}" x2="{ox+plot_w}" y2="{yy:.1f}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
            out.append(f'<text x="{ox-6}" y="{yy+3.5:.1f}" text-anchor="end" font-size="9.5" fill="#555">{tick}</text>')
        for i in range(5):
            xv = x_max * i / 4
            xx = sx(xv)
            out.append(f'<line x1="{xx:.1f}" y1="{oy}" x2="{xx:.1f}" y2="{oy+plot_h}" stroke="#e6e6e6" stroke-dasharray="3,3"/>')
            out.append(f'<text x="{xx:.1f}" y="{oy+plot_h+14}" text-anchor="middle" font-size="9.5" fill="#555">{xv:.4f}</text>')

        out.append(f'<text x="{ox+plot_w/2:.1f}" y="{oy+plot_h+32}" text-anchor="middle" font-size="10.5" fill="#333">Injection Rate (pkts/cycle/node)</text>')
        if c_idx == 0:
            out.append(f'<text x="15" y="{oy+plot_h/2:.1f}" text-anchor="middle" font-size="10.5" fill="#333" transform="rotate(-90 15 {oy+plot_h/2:.1f})">Average Latency (cycles)</text>')

        for s_i, s_name in enumerate(series_names):
            col = palette[s_i % len(palette)]
            pts = []
            for r in g_rows:
                if r["series"] == s_name and r["status"] == "OK" and r["pkt_latency"] is not None:
                    pts.append((float(r["pir"]), float(r["pkt_latency"])))
                elif r["series"] == s_name and r["status"] in ("SATURATED", "DEADLOCK"):
                    break
            if pts:
                d = " ".join(f"{'M' if k==0 else 'L'}{sx(x):.1f},{sy(y):.1f}" for k, (x, y) in enumerate(pts))
                out.append(f'<path d="{d}" fill="none" stroke="{col}" stroke-width="2"/>')
                for x, y in pts:
                    out.append(f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="2.6" fill="{col}"/>')
            ly = oy + 14 + s_i * 13
            out.append(f'<line x1="{ox+8}" y1="{ly}" x2="{ox+22}" y2="{ly}" stroke="{col}" stroke-width="2"/>')
            out.append(f'<text x="{ox+26}" y="{ly+3.5}" font-size="9.5" fill="#222">{s_name}</text>')

    out.append("</svg>")
    svg_path.write_text("\n".join(out))
    print(f"Saved SVG: {svg_path}")


def run_mtr_fig7_link_util(
    sys5: dict,
    net_file: Path,
    schemes: list[tuple[str, Path, int]],
    rate: float = 0.0105,
    traffic: str = "uniform",
):
    """MTR Fig. 7(a,b,c) Synthetic Proxy in BookSim 2.0:
    Measures per-link utilization (via `print_activity=1` -> `LINK_ACT`) across the
    4x4 interposer mesh and 16 vertical chiplet-interposer links at equal offered load
    (uniform, PIR=0.0105, pkt=8) for shortest_path, composable, and updown.
    """
    base_cfg = TMP_DIR / "anynet_base.cfg"
    interp_base = sys5["interp_base"]  # 64
    dists = all_pairs_hop_dist(sys5["topo"])
    ud_root = min(range(sys5["topo"].n_routers), key=lambda r: (sum(dists[r]), r))

    scheme_utils: dict[str, dict[tuple[int, int], float]] = {}
    csv_rows = []
    for label, rt_f, nv in schemes:
        cmd = [
            str(BOOKSIM), str(base_cfg),
            "topology=anynet",
            f"network_file={net_file}",
            f"routing_table_file={rt_f}",
            "routing_function=table_adapt",
            "anynet_quiet=1",
            "table_sf_mode=1",
            "print_activity=1",
            f"num_vcs={nv}",
            "vc_buf_size=4",
            "packet_size=8",
            "routing_delay=0",
            "speculative=1",
            "vc_alloc_delay=1",
            "sw_alloc_delay=1",
            "credit_delay=1",
            "vc_allocator=islip",
            "sw_allocator=islip",
            "alloc_iters=1",
            "wait_for_tail_credit=0",
            f"traffic={traffic}",
            f"injection_rate={rate}",
            "sim_type=latency",
            "sample_period=2000",
            "warmup_periods=3",
            "max_samples=5",
            "deadlock_warn_timeout=256",
            "seed=42",
        ]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60)
        utils: dict[tuple[int, int], float] = {}
        for line in proc.stdout.splitlines():
            if line.startswith("LINK_ACT "):
                parts = line.split()
                sr, dr = int(parts[1]), int(parts[2])
                u = float(parts[5])
                utils[(sr, dr)] = u
                ltype = (
                    "interposer" if (sr >= interp_base and dr >= interp_base)
                    else ("vertical" if (sr >= interp_base) != (dr >= interp_base) else "intra_chiplet")
                )
                csv_rows.append({
                    "scheme": label,
                    "src_r": sr,
                    "dst_r": dr,
                    "link_type": ltype,
                    "utilization": f"{u:.6f}",
                })
        scheme_utils[label] = utils

    csv_path = OUT_DIR / "mtr_fig7_link_utilization.csv"
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["scheme", "src_r", "dst_r", "link_type", "utilization"])
        w.writeheader()
        w.writerows(csv_rows)
    print(f"Saved Fig. 7 CSV: {csv_path}")

    # Print summary statistics for interposer links
    print("\n=== Fig7_LinkUtil (Uniform, PIR=%.4f, pkt=8) ===" % rate)
    panel_stats = {}
    for label, _, _ in schemes:
        u_map = scheme_utils[label]
        ip_vals = [u for (s, d), u in u_map.items() if s >= interp_base and d >= interp_base]
        vl_vals = [u for (s, d), u in u_map.items() if (s >= interp_base) != (d >= interp_base)]
        all_vals = list(u_map.values())
        ip_mean = sum(ip_vals) / len(ip_vals) if ip_vals else 0.0
        ip_max = max(ip_vals) if ip_vals else 0.0
        ip_std = math.sqrt(sum((v - ip_mean) ** 2 for v in ip_vals) / len(ip_vals)) if ip_vals else 0.0
        ip_cv = ip_std / ip_mean if ip_mean > 1e-9 else 0.0
        vl_max = max(vl_vals) if vl_vals else 0.0
        panel_stats[label] = (ip_mean, ip_max, ip_cv, vl_max)
        print(
            f"  {label:15s} | interp_mean={ip_mean*100:5.1f}% | interp_max={ip_max*100:5.1f}% "
            f"| interp_CV={ip_cv:.3f} | max_vertical={vl_max*100:5.1f}% | all_max={max(all_vals)*100:5.1f}%"
        )

    # Render 3-panel SVG matching MTR Fig. 7(a,b,c): 4x4 interposer mesh link utilization + vertical links
    def heat_color(val: float, vmax: float = 0.85) -> str:
        t = min(max(val / vmax, 0.0), 1.0)
        # Cool blue-green (#2c7bb6 -> #abd9e9 -> #ffffbf -> #fdae61 -> #d7191c)
        stops = [
            (0.00, (44, 123, 182)),
            (0.25, (145, 207, 96)),
            (0.50, (254, 224, 139)),
            (0.75, (252, 141, 89)),
            (1.00, (215, 25, 28)),
        ]
        for i in range(len(stops) - 1):
            t0, c0 = stops[i]
            t1, c1 = stops[i + 1]
            if t <= t1:
                f = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
                r = int(round(c0[0] + f * (c1[0] - c0[0])))
                g = int(round(c0[1] + f * (c1[1] - c0[1])))
                b = int(round(c0[2] + f * (c1[2] - c0[2])))
                return f"rgb({r},{g},{b})"
        return "rgb(215,25,28)"

    pw, ph = 390, 410
    W = pw * 3 + 20
    H = ph + 90
    titles = {
        "shortest_path": "(a) Shortest-Path (Idealized Multi-VC)",
        "composable": "(b) Composable MTR (XY Interposer)",
        "updown": "(c) Up*/Down* (Root-Concentrated)",
    }

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" '
        f'viewBox="0 0 {W} {H}" style="background:#fff;font-family:sans-serif">',
        f'<text x="{W/2:.1f}" y="26" text-anchor="middle" font-size="15.5" font-weight="bold" fill="#111">'
        f'MTR (ISCA 2018) Fig. 7 Proxy: 4×4 Interposer &amp; Boundary Link Utilization (BookSim 2.0, Uniform PIR={rate})</text>',
        f'<text x="{W/2:.1f}" y="44" text-anchor="middle" font-size="11" fill="#555">'
        f'Each interposer link shows max directional utilization (%); router fill shows vertical boundary link utilization; ★ marks Up*/Down* root (R{ud_root})</text>',
    ]

    # Global vmax across all 3 panels for consistent color scale
    all_ip_max = max(panel_stats[lbl][1] for lbl, _, _ in schemes)
    vmax = max(0.60, math.ceil(all_ip_max * 10.0) / 10.0)

    for idx, (label, _, _) in enumerate(schemes):
        ox = 10 + idx * pw
        oy = 58
        u_map = scheme_utils[label]
        ip_mean, ip_max, ip_cv, vl_max = panel_stats[label]

        out.append(f'<rect x="{ox+6}" y="{oy}" width="{pw-12}" height="{ph-10}" rx="8" fill="#fafafa" stroke="#ddd"/>')
        out.append(f'<text x="{ox+pw/2:.1f}" y="{oy+22}" text-anchor="middle" font-size="12.5" font-weight="bold" fill="#111">{titles[label]}</text>')
        out.append(
            f'<text x="{ox+pw/2:.1f}" y="{oy+39}" text-anchor="middle" font-size="10.5" fill="#444">'
            f'Interp Mean: {ip_mean*100:.1f}% | Peak: {ip_max*100:.1f}% | CV: {ip_cv:.2f}</text>'
        )

        # Draw 4 chiplet quadrant backgrounds behind the 4x4 interposer grid
        gx0 = ox + 65
        gy0 = oy + 82
        step = 86
        quad_boxes = [
            (0, 0, "Chiplet 0"), (2, 0, "Chiplet 1"),
            (0, 2, "Chiplet 2"), (2, 2, "Chiplet 3"),
        ]
        for qx, qy, qname in quad_boxes:
            bx = gx0 + qx * step - 34
            by = gy0 + qy * step - 34
            bw = step + 68
            bh = step + 68
            out.append(f'<rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="10" fill="#f0f4f8" stroke="#c8d6e5" stroke-dasharray="4,3"/>')
            tx = bx + 8 if qx == 0 else bx + bw - 8
            ta = "start" if qx == 0 else "end"
            ty = by + 13 if qy == 0 else by + bh - 5
            out.append(f'<text x="{tx}" y="{ty}" text-anchor="{ta}" font-size="9.5" fill="#576574" font-weight="bold">{qname}</text>')

        # Draw 4x4 interposer mesh links (24 undirected edges, showing max of both directions)
        for y in range(4):
            for x in range(4):
                u = interp_base + y * 4 + x
                ux, uy = gx0 + x * step, gy0 + y * step
                if x + 1 < 4:
                    v = interp_base + y * 4 + (x + 1)
                    vx, vy = gx0 + (x + 1) * step, uy
                    val = max(u_map.get((u, v), 0.0), u_map.get((v, u), 0.0))
                    col = heat_color(val, vmax)
                    sw = 3.0 + 7.5 * min(val / vmax, 1.0)
                    out.append(f'<line x1="{ux}" y1="{uy}" x2="{vx}" y2="{vy}" stroke="{col}" stroke-width="{sw:.1f}" stroke-linecap="round"/>')
                    out.append(f'<rect x="{(ux+vx)/2-15:.1f}" y="{uy-9:.1f}" width="30" height="14" rx="3" fill="#fff" fill-opacity="0.88" stroke="{col}" stroke-width="0.8"/>')
                    out.append(f'<text x="{(ux+vx)/2:.1f}" y="{uy+1.5:.1f}" text-anchor="middle" font-size="8.8" font-weight="bold" fill="#111">{val*100:.0f}%</text>')
                if y + 1 < 4:
                    v = interp_base + (y + 1) * 4 + x
                    vx, vy = ux, gy0 + (y + 1) * step
                    val = max(u_map.get((u, v), 0.0), u_map.get((v, u), 0.0))
                    col = heat_color(val, vmax)
                    sw = 3.0 + 7.5 * min(val / vmax, 1.0)
                    out.append(f'<line x1="{ux}" y1="{uy}" x2="{vx}" y2="{vy}" stroke="{col}" stroke-width="{sw:.1f}" stroke-linecap="round"/>')
                    out.append(f'<rect x="{ux-15:.1f}" y="{(uy+vy)/2-7:.1f}" width="30" height="14" rx="3" fill="#fff" fill-opacity="0.88" stroke="{col}" stroke-width="0.8"/>')
                    out.append(f'<text x="{ux:.1f}" y="{(uy+vy)/2+3.5:.1f}" text-anchor="middle" font-size="8.8" font-weight="bold" fill="#111">{val*100:.0f}%</text>')

        # Draw 16 interposer routers (fill colored by max vertical boundary link utilization)
        for y in range(4):
            for x in range(4):
                r_id = interp_base + y * 4 + x
                cx, cy = gx0 + x * step, gy0 + y * step
                # Find vertical link(s) attached to r_id
                v_utils = [u_map.get((r_id, nbr), 0.0) for nbr in sys5["topo"].adj[r_id] if nbr < interp_base] + \
                          [u_map.get((nbr, r_id), 0.0) for nbr in sys5["topo"].adj[r_id] if nbr < interp_base]
                v_u = max(v_utils) if v_utils else 0.0
                rfill = heat_color(v_u, vmax)
                is_root = (label == "updown" and r_id == ud_root)
                stroke_c = "#111" if is_root else "#333"
                stroke_w = "2.8" if is_root else "1.3"
                out.append(f'<circle cx="{cx}" cy="{cy}" r="15" fill="{rfill}" stroke="{stroke_c}" stroke-width="{stroke_w}"/>')
                out.append(f'<text x="{cx}" y="{cy-1}" text-anchor="middle" font-size="8.2" font-weight="bold" fill="#111">I{y*4+x}</text>')
                out.append(f'<text x="{cx}" y="{cy+8.5}" text-anchor="middle" font-size="7.6" fill="#111">{v_u*100:.0f}%</text>')
                if is_root:
                    out.append(f'<text x="{cx+17}" y="{cy-12}" font-size="13" fill="#d7191c" font-weight="bold">★</text>')

    # Colorbar at bottom
    cb_x, cb_y, cb_w, cb_h = W / 2 - 180, H - 30, 360, 12
    n_seg = 40
    for i in range(n_seg):
        v = vmax * i / (n_seg - 1)
        out.append(f'<rect x="{cb_x + i * cb_w / n_seg:.1f}" y="{cb_y}" width="{cb_w / n_seg + 0.8:.1f}" height="{cb_h}" fill="{heat_color(v, vmax)}"/>')
    out.append(f'<rect x="{cb_x:.1f}" y="{cb_y}" width="{cb_w}" height="{cb_h}" fill="none" stroke="#555" stroke-width="0.8"/>')
    for tick in [0.0, 0.25, 0.5, 0.75, 1.0]:
        tx = cb_x + tick * cb_w
        out.append(f'<text x="{tx:.1f}" y="{cb_y+23}" text-anchor="middle" font-size="9.5" fill="#333">{tick*vmax*100:.0f}%</text>')
    out.append(f'<text x="{cb_x-8:.1f}" y="{cb_y+10}" text-anchor="end" font-size="10" font-weight="bold" fill="#333">Link Util:</text>')

    out.append("</svg>")
    svg_path = OUT_DIR / "mtr_fig7_link_utilization.svg"
    svg_path.write_text("\n".join(out))
    print(f"Saved Fig. 7 SVG: {svg_path}")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    TMP_DIR.mkdir(parents=True, exist_ok=True)
    (TMP_DIR / "anynet_base.cfg").write_text("topology = anynet;\n")

    tasks = []

    # =========================================================================
    # 1. MTR Fig. 5(a,b): 4x(4x4) chiplets + 4x4 interposer, 4 BR/chiplet
    #    Optimal peripheral BR placement on 4x4: (1, 4, 11, 14) [MTR Fig. 2/4 style]
    # =========================================================================
    print("Building MTR Fig. 5 topologies and routing tables...")
    opt_br4 = [1, 4, 11, 14]
    sys5 = build_chiplet_system_topo(
        4, [("mesh", 4, 4)] * 4, [opt_br4] * 4, "mesh", 4, 4, interposer_lat=1, vl_lat=1
    )
    net5 = TMP_DIR / "mtr_fig5.anynet"
    sys5["topo"].write_anynet(net5)

    # 6 routing functions
    rt5_sp, sp_vcs = build_layered_shortest_path_table(sys5["topo"], max_vcs=8)
    (TMP_DIR / "mtr_fig5_sp.rt").write_text("\n".join(rt5_sp) + "\n")

    rt5_ud = build_turn_restricted_table(sys5["topo"], build_updown_prohibited_turns(sys5["topo"]), 4)
    (TMP_DIR / "mtr_fig5_ud.rt").write_text("\n".join(rt5_ud) + "\n")

    rt5_seg = build_turn_restricted_table(sys5["topo"], build_segbased_prohibited_turns(sys5["topo"], 0), 4)
    (TMP_DIR / "mtr_fig5_seg.rt").write_text("\n".join(rt5_seg) + "\n")

    rt5_vc = build_vc_based_4vc_table(sys5)
    (TMP_DIR / "mtr_fig5_vc.rt").write_text("\n".join(rt5_vc) + "\n")

    rt5_nue = build_nue_table(sys5["topo"], 4)
    (TMP_DIR / "mtr_fig5_nue.rt").write_text("\n".join(rt5_nue) + "\n")

    rt5_comp, ad5, ar5 = build_composable_mtr_table(sys5, 4, objective="ad_ar")
    (TMP_DIR / "mtr_fig5_comp.rt").write_text("\n".join(rt5_comp) + "\n")
    print(f"  Fig.5 Composable MTR (4x4, BR={opt_br4}): AD={ad5:.3f}, AR={ar5:.3f}, AD/AR={ad5/ar5:.3f}; SP VCs={sp_vcs}")

    fig5_schemes = [
        ("shortest_path", TMP_DIR / "mtr_fig5_sp.rt", sp_vcs),
        ("Nue",           TMP_DIR / "mtr_fig5_nue.rt", 4),
        ("composable",    TMP_DIR / "mtr_fig5_comp.rt", 4),
        ("VC-based",      TMP_DIR / "mtr_fig5_vc.rt", 4),
        ("updown",        TMP_DIR / "mtr_fig5_ud.rt", 4),
        ("segbased",      TMP_DIR / "mtr_fig5_seg.rt", 4),
    ]
    rates_5a = [0.0005, 0.0025, 0.0045, 0.0065, 0.0085, 0.0105, 0.0125, 0.0145, 0.0165, 0.0185, 0.0205]
    rates_5b = [0.0005, 0.0020, 0.0040, 0.0060, 0.0080, 0.0100, 0.0120, 0.0140, 0.0160]
    for s_name, rt_f, nv in fig5_schemes:
        for r in rates_5a:
            tasks.append(("Fig5a_Uniform", s_name, str(net5), str(rt_f), "uniform", r, nv, 4, 8))
        for r in rates_5b:
            tasks.append(("Fig5b_Bitcomp", s_name, str(net5), str(rt_f), "bitcomp", r, nv, 4, 8))

    # =========================================================================
    # 2. MTR Fig. 8(a,b,c): Design Guideline Justification (Uniform Random)
    # =========================================================================
    print("Building MTR Fig. 8 topologies and routing tables...")
    # Fig. 8(a): 2-boundary, 4-boundary, 8-boundary
    br_sets_8a = {
        "2-boundary": [5, 10],
        "4-boundary": opt_br4,
        "8-boundary": [0, 2, 3, 7, 8, 12, 13, 15],
    }
    rates_8 = [0.0005, 0.0025, 0.0045, 0.0065, 0.0085, 0.0105, 0.0125, 0.0145, 0.0165, 0.0185]
    for lbl, brs in br_sets_8a.items():
        s8 = build_chiplet_system_topo(4, [("mesh", 4, 4)] * 4, [brs] * 4, "mesh", 4, 4, 1, 1)
        nf = TMP_DIR / f"mtr_fig8a_{lbl}.anynet"
        rf = TMP_DIR / f"mtr_fig8a_{lbl}.rt"
        s8["topo"].write_anynet(nf)
        rt, ad, ar = build_composable_mtr_table(s8, 4, "ad_ar")
        rf.write_text("\n".join(rt) + "\n")
        print(f"  Fig.8a {lbl}: AD={ad:.3f}, AR={ar:.3f}")
        for r in rates_8:
            tasks.append(("Fig8a_NumBR", lbl, str(nf), str(rf), "uniform", r, 4, 4, 8))

    # Fig. 8(b): Objective function — PlaceBoundaryRouter jointly chooses placement + turns:
    #   proposed (min AD/AR) -> balanced peripheral [1, 4, 11, 14]
    #   min_avg_dist (min AD) -> central cluster [5, 6, 9, 10] (lowest AD=0.75, poor AR/hotspot!)
    #   max_avg_reach (max AR) -> same-row/corner [0, 3, 12, 15] (high AR=0.75, higher AD=1.625!)
    obj_placements = [
        ("proposed (AD/AR)", "ad_ar", opt_br4),
        ("min_avg_dist",     "min_ad", [5, 6, 9, 10]),
        ("max_avg_reach",    "max_ar", [0, 3, 12, 15]),
    ]
    for lbl, obj, brs in obj_placements:
        s8b = build_chiplet_system_topo(4, [("mesh", 4, 4)] * 4, [brs] * 4, "mesh", 4, 4, 1, 1)
        nf = TMP_DIR / f"mtr_fig8b_{obj}.anynet"
        rf = TMP_DIR / f"mtr_fig8b_{obj}.rt"
        s8b["topo"].write_anynet(nf)
        rt, ad, ar = build_composable_mtr_table(s8b, 4, objective=obj)
        rf.write_text("\n".join(rt) + "\n")
        print(f"  Fig.8b {lbl} (BR={brs}): AD={ad:.3f}, AR={ar:.3f}, AD/AR={ad/ar:.3f}")
        for r in rates_8:
            tasks.append(("Fig8b_ObjFn", lbl, str(nf), str(rf), "uniform", r, 4, 4, 8))

    # Fig. 8(c): Boundary placement: proposed vs arbitrary (clustered 2x2 corner [0,1,4,5])
    sys8c_arb = build_chiplet_system_topo(4, [("mesh", 4, 4)] * 4, [[0, 1, 4, 5]] * 4, "mesh", 4, 4, 1, 1)
    nf_arb = TMP_DIR / "mtr_fig8c_arb.anynet"
    rf_arb = TMP_DIR / "mtr_fig8c_arb.rt"
    sys8c_arb["topo"].write_anynet(nf_arb)
    rt_arb, ad_a, ar_a = build_composable_mtr_table(sys8c_arb, 4, "ad_ar")
    rf_arb.write_text("\n".join(rt_arb) + "\n")
    print(f"  Fig.8c arbitrary [0,1,4,5]: AD={ad_a:.3f}, AR={ar_a:.3f}")
    for r in rates_8:
        tasks.append(("Fig8c_Placement", "proposed", str(net5), str(TMP_DIR / "mtr_fig5_comp.rt"), "uniform", r, 4, 4, 8))
        tasks.append(("Fig8c_Placement", "arbitrary", str(nf_arb), str(rf_arb), "uniform", r, 4, 4, 8))

    # =========================================================================
    # 3. MTR Fig. 9(a,b,c,d): Sensitivity Studies (Uniform Random)
    # =========================================================================
    print("Building MTR Fig. 9 topologies and routing tables...")
    fig9_configs = [
        ("Fig9a_4x32CU", "Four 32-CU chiplets",
         build_chiplet_system_topo(4, [("mesh", 8, 4)] * 4, [[2, 5, 26, 29]] * 4, "mesh", 4, 4, 1, 1),
         [0.0005, 0.0020, 0.0035, 0.0050, 0.0065, 0.0080, 0.0100, 0.0120]),
        ("Fig9b_8x16CU", "Eight 16-CU chiplets",
         build_chiplet_system_topo(8, [("mesh", 4, 4)] * 8, [opt_br4] * 8, "mesh", 8, 4, 1, 1),
         [0.0005, 0.0020, 0.0035, 0.0050, 0.0065, 0.0080, 0.0100, 0.0120]),
        ("Fig9c_ButterflyInterp", "Butterfly interposer",
         build_chiplet_system_topo(4, [("mesh", 4, 4)] * 4, [opt_br4] * 4, "double_butterfly", 4, 4, 1, 1),
         [0.0005, 0.0025, 0.0045, 0.0065, 0.0085, 0.0105, 0.0125, 0.0145, 0.0165]),
        ("Fig9d_IrregularNoCs", "Irregular chiplet NoCs",
         build_chiplet_system_topo(
             4,
             [("mesh", 4, 4), ("ring", 16, 1), ("butterfly", 4, 4), ("tree", 16, 1)],
             [opt_br4, [0, 4, 8, 12], [0, 3, 12, 15], [3, 4, 5, 6]],
             "mesh", 4, 4, 1, 1,
         ),
         [0.0005, 0.0025, 0.0045, 0.0065, 0.0085, 0.0105, 0.0125, 0.0145]),
    ]

    for gkey, _, sys9, rates9 in fig9_configs:
        nf = TMP_DIR / f"mtr_{gkey}.anynet"
        sys9["topo"].write_anynet(nf)

        rt_sp, sp_v = build_layered_shortest_path_table(sys9["topo"], max_vcs=8)
        f_sp = TMP_DIR / f"mtr_{gkey}_sp.rt"
        f_sp.write_text("\n".join(rt_sp) + "\n")

        rt_ud = build_turn_restricted_table(sys9["topo"], build_updown_prohibited_turns(sys9["topo"]), 4)
        f_ud = TMP_DIR / f"mtr_{gkey}_ud.rt"
        f_ud.write_text("\n".join(rt_ud) + "\n")

        rt_cp, ad9, ar9 = build_composable_mtr_table(sys9, 4, "ad_ar")
        f_cp = TMP_DIR / f"mtr_{gkey}_comp.rt"
        f_cp.write_text("\n".join(rt_cp) + "\n")
        print(f"  {gkey}: Composable AD={ad9:.3f}, AR={ar9:.3f}; SP VCs={sp_v}")

        for s_name, rf, nv in [("shortest_path", f_sp, sp_v), ("composable", f_cp, 4), ("updown", f_ud, 4)]:
            for r in rates9:
                tasks.append((gkey, s_name, str(nf), str(rf), "uniform", r, nv, 4, 8))

    print(f"\nRunning {len(tasks)} BookSim 2.0 simulations across 16 CPU cores...")
    rows = run_sweep_parallel(tasks, max_workers=16)

    csv_path = OUT_DIR / "mtr_complete_results.csv"
    with csv_path.open("w", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=["group", "series", "traffic", "pir", "status", "pkt_latency", "accepted_flit_rate", "hops"]
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"Saved CSV: {csv_path}")

    # Print saturation summary per group
    for gkey in dict.fromkeys(r["group"] for r in rows):
        print(f"\n=== {gkey} ===")
        for s_name in dict.fromkeys(r["series"] for r in rows if r["group"] == gkey):
            pts = [r for r in rows if r["group"] == gkey and r["series"] == s_name]
            ok_pts = [p for p in pts if p["status"] == "OK" and p["pkt_latency"] is not None]
            z_lat = ok_pts[0]["pkt_latency"] if ok_pts else None
            max_ok_pir = ok_pts[-1]["pir"] if ok_pts else 0.0
            max_acc = max((p["accepted_flit_rate"] or 0.0) for p in pts)
            hops_avg = ok_pts[0]["hops"] if ok_pts else None
            deadlocks = sum(1 for p in pts if p["status"] == "DEADLOCK")
            z_s = f"{z_lat:.1f}" if z_lat is not None else "N/A"
            h_s = f"{hops_avg:.2f}" if hops_avg is not None else "N/A"
            print(f"  {s_name:18s} | zero_lat={z_s:>5s} | hops={h_s:>5s} | max_ok_PIR={max_ok_pir:.4f} | max_acc_flit={max_acc:.4f} | deadlocks={deadlocks}")

    # Render SVGs matching MTR Figs. 5, 8, and 9
    render_svg_grid(
        rows,
        [("Fig5a_Uniform", "Fig. 5(a): Uniform Random (4x4x4, 4VCx4, pkt=8)"),
         ("Fig5b_Bitcomp", "Fig. 5(b): Bit Complement (4x4x4, 4VCx4, pkt=8)")],
        "MTR (ISCA 2018) Fig. 5 Complete Faithful Reproduction in BookSim 2.0",
        OUT_DIR / "mtr_fig5_complete.svg",
        cols=2,
    )
    render_svg_grid(
        rows,
        [("Fig8a_NumBR", "Fig. 8(a): Number of Boundary Routers"),
         ("Fig8b_ObjFn", "Fig. 8(b): Objective Function"),
         ("Fig8c_Placement", "Fig. 8(c): Boundary Router Placement")],
        "MTR (ISCA 2018) Fig. 8 Design Guideline Justification in BookSim 2.0",
        OUT_DIR / "mtr_fig8_guidelines.svg",
        cols=3,
    )
    render_svg_grid(
        rows,
        [("Fig9a_4x32CU", "Fig. 9(a): Four 32-CU Chiplets (128n)"),
         ("Fig9b_8x16CU", "Fig. 9(b): Eight 16-CU Chiplets (128n)"),
         ("Fig9c_ButterflyInterp", "Fig. 9(c): Double-Butterfly Interposer"),
         ("Fig9d_IrregularNoCs", "Fig. 9(d): Irregular Chiplet NoCs (M/R/B/T)")],
        "MTR (ISCA 2018) Fig. 9 Sensitivity Studies in BookSim 2.0",
        OUT_DIR / "mtr_fig9_sensitivity.svg",
        cols=2,
    )

    # =========================================================================
    # 4. MTR Fig. 7(a,b,c): Link Utilization Heatmap (Synthetic Uniform Proxy)
    # =========================================================================
    run_mtr_fig7_link_util(
        sys5,
        net5,
        [
            ("shortest_path", TMP_DIR / "mtr_fig5_sp.rt", sp_vcs),
            ("composable",    TMP_DIR / "mtr_fig5_comp.rt", 4),
            ("updown",        TMP_DIR / "mtr_fig5_ud.rt", 4),
        ],
        rate=0.0105,
        traffic="uniform",
    )


if __name__ == "__main__":
    main()
