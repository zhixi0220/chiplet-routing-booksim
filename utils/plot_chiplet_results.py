"""Plot BookSim latency and convergence from a completed experiment CSV."""

import argparse
import csv
from collections import defaultdict
from pathlib import Path
from statistics import mean, stdev

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt


def plot(csv_path):
    groups = defaultdict(list)
    with csv_path.open(newline="") as stream:
        for row in csv.DictReader(stream):
            groups[row["routing"], float(row["injection_rate"])].append(row)

    fig, (latency, convergence) = plt.subplots(1, 2, figsize=(10, 4.2), layout="constrained")
    for policy, color, marker in (("dor", "#364d72", "o"), ("lbdr", "#a64823", "s")):
        rates = sorted(rate for routing, rate in groups if routing == policy)
        stable_rates, means, deviations, fractions = [], [], [], []
        for rate in rates:
            samples = groups[policy, rate]
            stable = [float(row["packet_latency_cycles"])
                      for row in samples if row["status"] == "stable"]
            fractions.append(len(stable) / len(samples) * 100)
            if stable:
                stable_rates.append(rate)
                means.append(mean(stable))
                deviations.append(stdev(stable) if len(stable) > 1 else 0)
        latency.errorbar(stable_rates, means, yerr=deviations, capsize=3,
                         color=color, marker=marker, label=policy.upper())
        convergence.plot(rates, fractions, color=color, marker=marker, label=policy.upper())
    latency.set(ylabel="Mean packet latency (cycles)", title="Converged runs only")
    convergence.set(ylabel="Runs converged (%)", title="BookSim convergence", ylim=(-6, 106))
    for axis in (latency, convergence):
        axis.set_xlabel("Offered load (packets per node per cycle)")
        axis.grid(alpha=0.22)
        axis.legend(frameon=False)
    fig.savefig(csv_path.with_name("comparison.png"), dpi=200)
    plt.close(fig)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    plot(parser.parse_args().csv)
