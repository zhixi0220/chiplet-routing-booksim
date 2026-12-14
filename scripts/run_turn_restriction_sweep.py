#!/usr/bin/env python3
"""Turn-Restriction experiment sweep (packet_size=4): Naive XY vs MTR vs Presort-MTR vs Depth-First.

Runs BookSim 2.0 on the 64-node (4 chiplets x 4x4 mesh + 4x4 interposer)
ChipletMesh topology under iso-buffer (8 flits/port) across uniform, bitcomp,
and transpose traffic patterns, records CSV metrics, and plots latency curves.
"""

from __future__ import annotations

import csv
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKSIM = ROOT / "src" / "booksim"
BASE_CFG = ROOT / "src" / "examples" / "chiplet_mesh_mtr"
OUT_DIR = ROOT / "results" / "turn_restriction_pkt4"

ALGORITHMS = [
    {
        "name": "Naive-XY (1VCx8)",
        "key": "naive_xy",
        "args": [
            "routing_function=naive_xy",
            "boundary_placement=corners",
            "num_vcs=1",
            "vc_buf_size=8",
        ],
    },
    {
        "name": "MTR (1VCx8)",
        "key": "mtr",
        "args": [
            "routing_function=mtr",
            "boundary_placement=corners",
            "num_vcs=1",
            "vc_buf_size=8",
        ],
    },
    {
        "name": "Presort-MTR (1VCx8)",
        "key": "presort_mtr",
        "args": [
            "routing_function=presort_mtr",
            "boundary_placement=top_edge",
            "num_vcs=1",
            "vc_buf_size=8",
        ],
    },
    {
        "name": "Depth-First (2VCx4)",
        "key": "depth_first",
        "args": [
            "routing_function=depth_first",
            "boundary_placement=corners",
            "num_vcs=2",
            "vc_buf_size=4",
        ],
    },
]

TRAFFICS = {
    "uniform": [0.002, 0.004, 0.006, 0.008, 0.010, 0.014, 0.018, 0.022, 0.026, 0.030, 0.036, 0.042],
    "bitcomp": [0.002, 0.004, 0.006, 0.008, 0.010, 0.014, 0.018, 0.022, 0.026, 0.030, 0.036],
    "transpose": [0.002, 0.004, 0.006, 0.008, 0.010, 0.014, 0.018, 0.022, 0.026, 0.030, 0.036],
}


def parse_output(text: str):
    deadlock = "Possible network deadlock" in text
    unstable = "Simulation unstable" in text or "exceeded 500 cycles" in text

    def grab_last(pattern: str):
        matches = re.findall(pattern, text)
        return float(matches[-1]) if matches else None

    pkt_lat = grab_last(r"Packet latency average\s*=\s*([0-9.eE+-]+)")
    net_lat = grab_last(r"Network latency average\s*=\s*([0-9.eE+-]+)")
    acc_flit = grab_last(r"Accepted flit rate average\s*=\s*([0-9.eE+-]+)")
    hops = grab_last(r"Hops average\s*=\s*([0-9.eE+-]+)")

    if deadlock:
        status = "DEADLOCK"
    elif unstable:
        status = "SATURATED"
    else:
        status = "OK"
    return status, pkt_lat, net_lat, acc_flit, hops


def run_point(algo: dict, traffic: str, rate: float):
    cmd = [
        str(BOOKSIM),
        str(BASE_CFG),
        f"traffic={traffic}",
        f"injection_rate={rate}",
        "packet_size=4",
        "interposer_latency=2",
        "sim_type=latency",
        "sample_period=1000",
        "warmup_periods=3",
        "max_samples=10",
        "deadlock_warn_timeout=256",
        *algo["args"],
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=10,
        )
        return parse_output(proc.stdout)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else (
            exc.stdout.decode("utf-8", errors="ignore") if exc.stdout else ""
        )
        if "Possible network deadlock" in out:
            return "DEADLOCK", None, None, None, None
        return "TIMEOUT", None, None, None, None


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rows = []

    for traffic, rates in TRAFFICS.items():
        print(f"\n=== Traffic: {traffic} ===")
        for algo in ALGORITHMS:
            stopped = False
            for rate in rates:
                if stopped:
                    break
                status, pkt_lat, net_lat, acc_flit, hops = run_point(algo, traffic, rate)
                rows.append({
                    "traffic": traffic,
                    "algo_key": algo["key"],
                    "algo_name": algo["name"],
                    "injection_rate": rate,
                    "flit_injection_rate": round(rate * 4, 4),
                    "status": status,
                    "pkt_latency": pkt_lat,
                    "net_latency": net_lat,
                    "accepted_flit_rate": acc_flit,
                    "hops": hops,
                })
                lat_str = f"{pkt_lat:.2f}" if pkt_lat is not None else "N/A"
                acc_str = f"{acc_flit:.4f}" if acc_flit is not None else "N/A"
                print(
                    f"  {algo['name']:22s} | rate={rate:.3f} (flit={rate*4:.3f}) "
                    f"| {status:9s} | pkt_lat={lat_str:>7s} | acc_flit={acc_str}"
                )
                if status in ("DEADLOCK", "SATURATED", "TIMEOUT"):
                    stopped = True

    csv_path = OUT_DIR / "turn_restriction_pkt4_results.csv"
    with csv_path.open("w", newline="") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "traffic", "algo_key", "algo_name", "injection_rate",
                "flit_injection_rate", "status", "pkt_latency", "net_latency",
                "accepted_flit_rate", "hops",
            ],
        )
        writer.writeheader()
        writer.writerows(rows)
    print(f"\nSaved CSV: {csv_path}")

    # Plot if matplotlib is available
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        fig, axes = plt.subplots(1, 3, figsize=(15, 4.6), sharey=True)
        styles = {
            "naive_xy": {"color": "#d62728", "marker": "x", "ls": "--"},
            "mtr": {"color": "#ff7f0e", "marker": "s", "ls": "-"},
            "presort_mtr": {"color": "#2ca02c", "marker": "^", "ls": "-"},
            "depth_first": {"color": "#1f77b4", "marker": "o", "ls": "-"},
        }

        for ax, traffic in zip(axes, TRAFFICS.keys()):
            for algo in ALGORITHMS:
                key = algo["key"]
                pts = [
                    r for r in rows
                    if r["traffic"] == traffic and r["algo_key"] == key
                    and r["status"] == "OK" and r["pkt_latency"] is not None
                ]
                xs = [r["flit_injection_rate"] for r in pts]
                ys = [r["pkt_latency"] for r in pts]
                st = styles[key]
                if xs:
                    ax.plot(xs, ys, label=algo["name"], linewidth=2, markersize=6, **st)

                # Mark deadlock point if any
                dl = [
                    r for r in rows
                    if r["traffic"] == traffic and r["algo_key"] == key
                    and r["status"] == "DEADLOCK"
                ]
                if dl:
                    dx = dl[0]["flit_injection_rate"]
                    ax.axvline(dx, color=st["color"], linestyle=":", alpha=0.7)
                    ax.text(dx, 280, f"DEADLOCK\n({dx:.3f})", color=st["color"],
                            fontsize=8, ha="left", va="top")

            ax.set_title(f"Traffic: {traffic.capitalize()}")
            ax.set_xlabel("Offered Load (flits/node/cycle)")
            ax.set_ylim(0, 320)
            ax.grid(True, linestyle="--", alpha=0.4)

        axes[0].set_ylabel("Average Packet Latency (cycles)")
        axes[-1].legend(loc="upper left", fontsize=8.5)
        fig.suptitle("Turn Restriction: ChipletMesh (4x4x4, Iso-Buffer=8 flits/port, Interposer Latency=2)", fontsize=12)
        fig.tight_layout()
        png_path = OUT_DIR / "turn_restriction_pkt4_throughput_latency.png"
        fig.savefig(png_path, dpi=160)
        print(f"Saved Plot: {png_path}")
    except Exception as exc:
        print(f"Plotting skipped ({exc})")


if __name__ == "__main__":
    main()
