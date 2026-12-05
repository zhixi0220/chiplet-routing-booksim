"""Generate and run a shared-topology LBDR/DOR BookSim comparison."""

import argparse
import csv
import json
import math
import random
import re
import subprocess
from collections import Counter
from itertools import pairwise, product
from pathlib import Path

from lbdr_turns import acyclic, dependencies, select_turns, xy_path


ROOT = Path(__file__).resolve().parents[1]
WIDTH = 3
PER_CHIP = WIDTH ** 2
CHIPS = 4
NODES = PER_CHIP * CHIPS
INTERPOSER_WIDTH = 2 * WIDTH
LOCAL = range(PER_CHIP)


def distance(a, b, width):
    return abs(a % width - b % width) + abs(a // width - b // width)


def select_boundaries(weights):
    def performance(node):
        distances = [distance(node, other, WIDTH) for other in LOCAL]
        # The degree normalization and (N-1) are common factors.
        return distances.count(1) * weights[node] / sum(distances)

    return sorted(sorted(LOCAL, key=lambda node: (-performance(node), node))[:WIDTH])


def balance_index(binding, boundaries, weights):
    counts = Counter(binding)
    loads = Counter()
    for boundary, weight in zip(binding, weights):
        loads[boundary] += weight
    return sum(counts[b] * loads[b] for b in boundaries) / (len(binding) * sum(weights))


def bind_nodes(boundaries, weights):
    rng = random.Random(2026)
    current = list(boundaries) * (PER_CHIP // len(boundaries))
    rng.shuffle(current)

    def score(binding):
        return abs(balance_index(binding, boundaries, weights) - 1 / len(boundaries))

    best = current
    best_score = current_score = score(current)
    temperature = 0.1
    while temperature > 0.00001:
        for _ in range(80):
            first, second = rng.sample(boundaries, 2)
            first_group = [i for i in LOCAL if current[i] == first]
            i = rng.choice(first_group)
            j = rng.choice([node for node in LOCAL if current[node] == second])
            candidate = current.copy()
            candidate[i] = second
            if len(first_group) == 1 or rng.randrange(2):
                candidate[j] = first
            candidate_score = score(candidate)
            delta = candidate_score - current_score
            if delta <= 0 or rng.random() < math.exp(-delta / temperature):
                current, current_score = candidate, candidate_score
                if current_score < best_score:
                    best, best_score = current, current_score
        temperature *= 0.9
    return best


def interposer_router(chip, local):
    x = chip % 2 * WIDTH + local % WIDTH
    y = chip // 2 * WIDTH + local // WIDTH
    return NODES + y * INTERPOSER_WIDTH + x


def make_topology(boundaries):
    links = set()
    for offset, width in [(c * PER_CHIP, WIDTH) for c in range(CHIPS)] + [
        (NODES, INTERPOSER_WIDTH)
    ]:
        for local in range(width ** 2):
            if local % width + 1 < width:
                links.add((offset + local, offset + local + 1))
            if local // width + 1 < width:
                links.add((offset + local, offset + local + width))
    for chip, local in product(range(CHIPS), boundaries):
        links.add((chip * PER_CHIP + local, interposer_router(chip, local)))
    return links


def route_paths(policy, boundaries, binding, forbidden, gateway):
    local_paths = {(a, b): xy_path(a, b, WIDTH) for a, b in product(LOCAL, repeat=2)}
    for source, destination in product(range(NODES), repeat=2):
        sc, sn = divmod(source, PER_CHIP)
        dc, dn = divmod(destination, PER_CHIP)
        if sc == dc:
            yield source, destination, [sc * PER_CHIP + n for n in local_paths[sn, dn]]
            continue
        if policy == "lbdr":
            exits = [b for b in boundaries
                     if not (dependencies(local_paths[sn, b] + [PER_CHIP]) & forbidden)]
            entries = [b for b in boundaries
                       if not (dependencies([PER_CHIP] + local_paths[b, dn]) & forbidden)]
            outgoing = min(exits, key=lambda b: (b != binding[sn], distance(sn, b, WIDTH), b))
            origin = interposer_router(sc, outgoing)
            incoming = min(entries, key=lambda b: (
                distance(origin - NODES, interposer_router(dc, b) - NODES, INTERPOSER_WIDTH)
                + distance(b, dn, WIDTH), b))
        else:
            outgoing = incoming = gateway
            origin = interposer_router(sc, outgoing)
        target = interposer_router(dc, incoming)
        path = [sc * PER_CHIP + n for n in local_paths[sn, outgoing]]
        path.extend(NODES + n for n in xy_path(origin - NODES, target - NODES, INTERPOSER_WIDTH))
        path.extend(dc * PER_CHIP + n for n in local_paths[incoming, dn])
        yield source, destination, path


def generate(output):
    # BookSim's uniform traffic uses the same injection probability at every endpoint.
    weights = [1] * PER_CHIP
    boundaries = select_boundaries(weights)
    binding = bind_nodes(boundaries, weights)
    forbidden = set(select_turns(WIDTH, WIDTH, boundaries, binding))
    gateway = max(boundaries, key=lambda b: (sum(
        distance(b, n, WIDTH) == 1 for n in LOCAL), -b))
    links = make_topology(boundaries)
    output.mkdir(parents=True, exist_ok=True)
    with (output / "topology.txt").open("w") as stream:
        for node in range(NODES):
            print(f"router {node} node {node}", file=stream)
        for a, b in sorted(links):
            print(f"router {a} router {b}", file=stream)
    metadata = {"boundaries": boundaries, "binding": binding,
                "prohibited_turns": sorted(forbidden), "dor_gateway": gateway,
                "routers": 2 * NODES, "endpoints": NODES}
    for policy in ("dor", "lbdr"):
        routes = list(route_paths(policy, boundaries, binding, forbidden, gateway))
        cdg = set()
        outbound = Counter()
        for source, destination, path in routes:
            if any(tuple(sorted(link)) not in links for link in pairwise(path)):
                raise ValueError(f"{policy}: invalid route {source} -> {destination}")
            cdg.update(dependencies(path))
            for a, b in pairwise(path):
                if a < NODES <= b:
                    outbound[a % PER_CHIP] += 1
        if not acyclic(cdg):
            raise ValueError(f"{policy}: full-network channel dependency graph contains a cycle")
        metadata[policy] = {"routes": len(routes), "cdg_edges": len(cdg),
                            "outbound_flows_per_boundary": dict(sorted(outbound.items()))}
        with (output / f"{policy}.routes").open("w") as stream:
            print(policy, file=stream)
            for source, destination, path in routes:
                print(source, destination, len(path), *path, file=stream)
    (output / "topology.json").write_text(json.dumps(metadata, indent=2) + "\n")


METRICS = {
    "packet_latency_cycles": "Packet latency average",
    "accepted_packets_per_node_cycle": "Accepted packet rate average",
    "hops": "Hops average",
}


def simulate(output, rates, seeds, verbose=False):
    binary = ROOT / "src" / "booksim"
    with (output / "results.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=[
            "routing", "injection_rate", "seed", "status", *METRICS])
        writer.writeheader()
        for rate, seed, policy in product(rates, seeds, ("dor", "lbdr")):
            log = output / f"{policy}-{rate:g}-{seed}.log"
            command = [str(binary), str(ROOT / "runfiles" / "chipletconfig"),
                       f"routing_function={policy}", "network_file=topology.txt",
                       f"chiplet_route_file={policy}.routes",
                       f"injection_rate={rate}", f"seed={seed}"]
            result = subprocess.run(command, cwd=output, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, timeout=120)
            log.write_text(result.stdout)
            if verbose:
                print(f"\n=== {policy.upper()} | injection_rate={rate:g} | seed={seed} ===")
                print(result.stdout, end="" if result.stdout.endswith("\n") else "\n", flush=True)
            row = {"routing": policy, "injection_rate": rate, "seed": seed,
                   "status": "stable" if "Overall Traffic Statistics" in result.stdout else "unstable"}
            for field, label in METRICS.items():
                matches = re.findall(rf"^{label}\s*=\s*(\S+)", result.stdout, re.MULTILINE)
                if matches and row["status"] == "stable":
                    row[field] = float(matches[-1])
            if row["status"] == "stable" and not all(field in row for field in METRICS):
                raise RuntimeError(f"Incomplete BookSim statistics in {log}")
            if row["status"] == "unstable" and "unstable" not in result.stdout.lower():
                raise RuntimeError(f"BookSim failed. See {log}")
            writer.writerow(row)
            stream.flush()
            print(policy, rate, seed, row["status"], row.get("packet_latency_cycles", ""), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "chiplet-results")
    parser.add_argument("--generate-only", action="store_true")
    parser.add_argument("--verbose", action="store_true",
                        help="Print each run's full BookSim output in the terminal.")
    parser.add_argument("--rates", nargs="+", type=float, default=[0.01, 0.05, 0.1, 0.15, 0.2])
    parser.add_argument("--seeds", nargs="+", type=int, default=[1, 2, 3])
    args = parser.parse_args()
    output = args.output.resolve()
    generate(output)
    if not args.generate_only:
        simulate(output, args.rates, args.seeds, args.verbose)
