#!/usr/bin/env python3
"""MTR-Faithful Experiment Sweep (Yin et al., ISCA 2018):
packet_size = 8 flits, 4x(4x4) chiplet mesh + 4x4 interposer mesh,
iso-buffer = 8 flits/port, Uniform Random & Bit Complement traffic.

Compares:
  1. Naive-XY (1VCx8, deadlock baseline)
  2. Up*/Down* (1VCx8, flat non-modular baseline from MTR paper)
  3. MTR SetTurns Corners (1VCx8, faithful Ai/Ci + 8 unilateral turn restrictions)
  4. Presort-MTR Top-Edge (1VCx8, optimal boundary placement + 6 turn restrictions)
  5. Depth-First (2VCx4 chiplet / 1VC interposer, 2025 comparison)
  6. Global-2VC (2VCx4 everywhere, VC-based baseline from MTR paper)
"""

from __future__ import annotations

import csv
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOKSIM = ROOT / "src" / "booksim"
BASE_CFG = ROOT / "src" / "examples" / "chiplet_mesh_mtr"
OUT_DIR = ROOT / "results" / "turn_restriction_mtr_faithful"

PACKET_SIZE = 8

ALGORITHMS = [
    {
        "name": "Naive-XY (1VCx8)",
        "key": "naive_xy",
        "args": ["routing_function=naive_xy", "boundary_placement=corners", "num_vcs=1", "vc_buf_size=8"],
    },
    {
        "name": "Up*/Down* (1VCx8)",
        "key": "updown",
        "args": ["routing_function=updown", "boundary_placement=corners", "num_vcs=1", "vc_buf_size=8"],
    },
    {
        "name": "MTR SetTurns (1VCx8)",
        "key": "mtr",
        "args": ["routing_function=mtr", "boundary_placement=corners", "num_vcs=1", "vc_buf_size=8"],
    },
    {
        "name": "Presort-MTR (1VCx8)",
        "key": "presort_mtr",
        "args": ["routing_function=presort_mtr", "boundary_placement=top_edge", "num_vcs=1", "vc_buf_size=8"],
    },
    {
        "name": "Depth-First (Chiplet-2VC)",
        "key": "depth_first",
        "args": ["routing_function=depth_first", "boundary_placement=corners", "num_vcs=2", "vc_buf_size=4"],
    },
    {
        "name": "Global-2VC (Full 2VC)",
        "key": "global_2vc",
        "args": ["routing_function=global_2vc", "boundary_placement=corners", "num_vcs=2", "vc_buf_size=4"],
    },
]

# Packet injection rates (flit rate = rate * 8)
TRAFFICS = {
    "uniform": [0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014, 0.016, 0.018, 0.020],
    "bitcomp": [0.001, 0.002, 0.004, 0.006, 0.008, 0.010, 0.012, 0.014, 0.016],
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
        f"packet_size={PACKET_SIZE}",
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
        print(f"\n=== Traffic: {traffic} (packet_size={PACKET_SIZE}) ===")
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
                    "flit_injection_rate": round(rate * PACKET_SIZE, 4),
                    "status": status,
                    "pkt_latency": pkt_lat,
                    "net_latency": net_lat,
                    "accepted_flit_rate": acc_flit,
                    "hops": hops,
                })
                lat_str = f"{pkt_lat:.2f}" if pkt_lat is not None else "N/A"
                acc_str = f"{acc_flit:.4f}" if acc_flit is not None else "N/A"
                print(
                    f"  {algo['name']:25s} | flit_rate={rate*PACKET_SIZE:.3f} "
                    f"| {status:9s} | pkt_lat={lat_str:>7s} | acc_flit={acc_str}"
                )
                if status in ("DEADLOCK", "SATURATED", "TIMEOUT"):
                    stopped = True

    csv_path = OUT_DIR / "mtr_faithful_results.csv"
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

    # Render SVG using plot_svg.py
    import plot_svg
    svg_path = OUT_DIR / "mtr_faithful_throughput_latency.svg"
    plot_svg.render_svg(
        csv_path,
        svg_path,
        "MTR Faithful Comparison (ISCA'18, 4x4x4 ChipletMesh, packet_size=8, Iso-Buffer=8)",
    )


if __name__ == "__main__":
    main()
