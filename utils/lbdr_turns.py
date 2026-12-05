"""Compute LBDR boundary turn restrictions for a small 2-D XY mesh."""

from itertools import combinations, pairwise
from statistics import pstdev


def xy_path(source, destination, width):
    """Return router IDs along an X-first path, including its endpoints."""
    path = [source]
    while source % width != destination % width:
        source += 1 if source % width < destination % width else -1
        path.append(source)
    while source // width != destination // width:
        source += width if source < destination else -width
        path.append(source)
    return path


def dependencies(path):
    return set(pairwise(pairwise(path)))


def acyclic(edges):
    successors = {}
    indegree = {}
    for incoming, outgoing in edges:
        successors.setdefault(incoming, []).append(outgoing)
        indegree.setdefault(incoming, 0)
        indegree[outgoing] = indegree.get(outgoing, 0) + 1
    ready = [channel for channel, degree in indegree.items() if not degree]
    visited = 0
    while ready:
        visited += 1
        for successor in successors.get(ready.pop(), ()):
            indegree[successor] -= 1
            if not indegree[successor]:
                ready.append(successor)
    return visited == len(indegree)


def select_turns(width, height, boundaries, binding):
    """Return forbidden turns; external router ID equals width * height.

    The binding maps each mesh router to its assigned outbound boundary.
    Search is exhaustive and intended for small chiplets.
    """
    outside = width * height
    nodes = range(outside)
    boundaries = tuple(sorted(set(boundaries)))
    if (width <= 0 or height <= 0 or not boundaries
            or any(b not in nodes for b in boundaries)
            or len(binding) != outside
            or any(b not in boundaries for b in binding)):
        raise ValueError("Invalid mesh, boundaries, or outbound binding")

    paths = {(a, b): xy_path(a, b, width) for a in nodes for b in nodes}
    fixed = set().union(*(dependencies(path) for path in paths.values()))
    fixed.update(((a, outside), (outside, b))
                 for a in boundaries for b in boundaries if a != b)

    inbound = {(b, n): dependencies([outside] + paths[b, n]) - fixed
               for b in boundaries for n in nodes}
    outbound = {(n, b): dependencies(paths[n, b] + [outside]) - fixed
                for n in nodes for b in boundaries}
    candidates = sorted(set().union(*inbound.values(), *outbound.values()))
    outbound_turns = set().union(*outbound.values())
    best = None
    best_score = (float("inf"), float("inf"))
    for count in range(len(candidates) + 1):
        for forbidden_tuple in combinations(candidates, count):
            forbidden = set(forbidden_tuple)
            restricted = len(forbidden & outbound_turns)
            if restricted > best_score[0]:
                continue
            reachable = [[not (inbound[b, n] & forbidden) for n in nodes]
                         for b in boundaries]
            if not all(map(any, zip(*reachable))):
                continue
            if any(not any(not (outbound[n, b] & forbidden) for b in boundaries)
                   for n in nodes):
                continue
            if not acyclic(fixed | (set(candidates) - forbidden)):
                continue
            # Keep the assigned exits usable whenever an equally safe,
            # equally balanced restriction set permits it.
            score = (restricted, pstdev(map(sum, reachable)),
                     sum(bool(outbound[n, binding[n]] & forbidden) for n in nodes))
            if score < best_score:
                best_score, best = score, forbidden_tuple
    if best is None:
        raise ValueError("No acyclic, connected boundary turn restriction set")
    return best
