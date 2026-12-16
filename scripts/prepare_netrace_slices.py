#!/usr/bin/env python3
"""
Extract real 64-core PARSEC 2.1 ROI trace slices from UT Austin Netrace (.tra.bz2)
for BookSim 2.0 trace-replay and Native Noxim-3.5D TRAFFIC_TABLE_BASED validation.

Inputs (not committed to git):
  external/netrace_traces/blackscholes_64c_simsmall.tra.bz2
  external/netrace_traces/fluidanimate_64c_simsmall.tra.bz2

Outputs:
  external/netrace_traces/{name}_{pitstop,deft}.trace   (local scratch, gitignored)
  external/netrace_traces/{name}.noxim.tbl              (local scratch, gitignored)
  results/netrace_parsec/trace_characteristics.csv      (committed metadata summary)
"""

import os
import re
import csv
import math
import subprocess
from collections import Counter

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TRACE_DIR = os.path.join(REPO_ROOT, "external", "netrace_traces")
EXPORT_BIN = os.path.join(TRACE_DIR, "export_trace")
OUT_META_DIR = os.path.join(REPO_ROOT, "results", "netrace_parsec")
os.makedirs(OUT_META_DIR, exist_ok=True)

# Netrace packet type -> (size_bytes, coherence_class_0_to_5)
# Class 0: Req (ReadReq, ReadExReq, UpgradeReq)
# Class 1: Fwd / Coherence Inv/Downgrade Req
# Class 2: Ctrl Resp (WriteResp, UpgradeResp, InvalidateResp)
# Class 3: Data Resp (ReadResp, ReadRespWithInvalidate, ReadExResp, DowngradeResp)
# Class 4: WriteReq (Data)
# Class 5: Writeback (Data)
NT_TYPE_INFO = {
    1:  (8,  0),  # ReadReq
    15: (8,  0),  # ReadExReq
    13: (8,  0),  # UpgradeReq
    27: (8,  1),  # InvalidateReq
    29: (8,  1),  # DowngradeReq
    5:  (8,  2),  # WriteResp
    14: (8,  2),  # UpgradeResp
    28: (8,  2),  # InvalidateResp
    2:  (72, 3),  # ReadResp
    3:  (72, 3),  # ReadRespWithInvalidate
    16: (72, 3),  # ReadExResp
    30: (72, 3),  # DowngradeResp
    4:  (72, 4),  # WriteReq
    6:  (72, 5),  # Writeback
    25: (8,  2),  # BadAddressError
}

LINE_RE = re.compile(
    r'"cycle"\s*:\s*(\d+)\s*,\s*"type"\s*:\s*(\d+)\s*,\s*"src"\s*:\s*(\d+)\s*,\s*"dst"\s*:\s*(\d+)'
)


def extract_raw(bz2_name: str, region: int, raw_count: int) -> list:
    """Invoke Netrace export_trace and parse (cycle, type, src, dst), filtering src != dst."""
    path = os.path.join(TRACE_DIR, bz2_name)
    proc = subprocess.Popen(
        [EXPORT_BIN, path, str(region), str(raw_count)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    events = []
    for line in proc.stdout:
        m = LINE_RE.search(line)
        if not m:
            continue
        cyc, ptype, src, dst = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
        if src == dst or src >= 64 or dst >= 64:
            continue
        sz_bytes, cl = NT_TYPE_INFO.get(ptype, (8, 0))
        events.append((cyc, src, dst, sz_bytes, cl))
    proc.wait()
    if not events:
        raise RuntimeError(f"No packets extracted from {bz2_name} region {region}")
    t0 = events[0][0]
    return [(c - t0, s, d, sz, cl) for (c, s, d, sz, cl) in events]


def write_trace_variants(name: str, events: list, booksim_max_pkts: int = 12000) -> dict:
    """Write Pitstop (128b: 1/5 flits, 6 classes) and DeFT/ReD (32b: 2/8 flits, 1 class) traces + Noxim table."""
    pit_path = os.path.join(TRACE_DIR, f"{name}_pitstop.trace")
    deft_path = os.path.join(TRACE_DIR, f"{name}_deft.trace")
    tbl_path = os.path.join(TRACE_DIR, f"{name}.noxim.tbl")

    pair_cnt = Counter()
    cl_cnt = Counter()
    inter_chiplet = 0
    data_pkts = 0

    with open(pit_path, "w") as fp, open(deft_path, "w") as fd:
        for idx, (cyc, src, dst, sz, cl) in enumerate(events):
            if idx < booksim_max_pkts:
                # Pitstop: 128-bit channel -> 8B = 1 flit, 72B = 5 flits (matches Pitstop Table 2!)
                pit_flits = 1 if sz <= 16 else 5
                # DeFT/ReD: 32-bit channel -> 8B = 2 flits, 72B = 8 flits
                deft_flits = 2 if sz <= 16 else 8
                fp.write(f"{cyc} {src} {dst} {pit_flits} {cl}\n")
                fd.write(f"{cyc} {src} {dst} {deft_flits} 0\n")
            pair_cnt[(src, dst)] += 1
            cl_cnt[cl] += 1
            if (src // 16) != (dst // 16):
                inter_chiplet += 1
            if sz > 16:
                data_pkts += 1

    # Noxim TRAFFIC_TABLE_BASED table: normalize pair probabilities per source node!
    # In Noxim-3.5D MULTI_MESH, I is global_id 0..15, C1..C4 are global_id 16..79 -> offset +16!
    # We store unit-normalized weights (src_global dst_global weight) where sum over dst for each src = 1.0,
    # scaled at runtime by target PIR in run_netrace_parsec.py.
    src_tot = Counter()
    for (s, d), cnt in pair_cnt.items():
        src_tot[s] += cnt
    with open(tbl_path, "w") as ft:
        ft.write(f"% PARSEC Netrace empirical 64x64 matrix for {name} (global IDs 16..79)\n")
        for (s, d), cnt in sorted(pair_cnt.items()):
            w = cnt / src_tot[s]
            ft.write(f"{s + 16} {d + 16} {w:.6f}\n")

    n = len(events)
    span_cyc = max(1, events[-1][0])
    return {
        "benchmark": name,
        "packets": n,
        "span_cycles": span_cyc,
        "avg_pir_per_node": round(n / (64.0 * span_cyc), 6),
        "inter_chiplet_pct": round(100.0 * inter_chiplet / n, 2),
        "data_pkt_pct": round(100.0 * data_pkts / n, 2),
        "unique_pairs": len(pair_cnt),
        "cl0_req": cl_cnt[0],
        "cl1_fwd": cl_cnt[1],
        "cl2_cresp": cl_cnt[2],
        "cl3_dresp": cl_cnt[3],
        "cl4_wreq": cl_cnt[4],
        "cl5_wb": cl_cnt[5],
    }


def main():
    print("Extracting PARSEC 2.1 Netrace slices...")
    bs_r2 = extract_raw("blackscholes_64c_simsmall.tra.bz2", region=2, raw_count=65000)[:50000]
    fa_r2 = extract_raw("fluidanimate_64c_simsmall.tra.bz2", region=2, raw_count=65000)[:50000]
    fa_r1 = extract_raw("fluidanimate_64c_simsmall.tra.bz2", region=1, raw_count=65000)[:50000]

    # Dual-app concurrent workload: interleave blackscholes ROI + fluidanimate ROI
    # Remap fluidanimate timestamps to match blackscholes span, shift fluidanimate core IDs by +16 (mod 64)
    # so both apps contend across all 4 chiplets simultaneously!
    bs_span = max(1, bs_r2[-1][0])
    fa_span = max(1, fa_r2[-1][0])
    dual = []
    for c, s, d, sz, cl in bs_r2[:25000]:
        dual.append((c, s, d, sz, cl))
    for c, s, d, sz, cl in fa_r2[:25000]:
        c_scaled = int(c * (bs_span / fa_span))
        dual.append((c_scaled, (s + 16) % 64, (d + 16) % 64, sz, cl))
    dual.sort(key=lambda x: x[0])

    meta_rows = []
    for name, evs in [
        ("blackscholes_roi", bs_r2),
        ("fluidanimate_roi", fa_r2),
        ("fluidanimate_init", fa_r1),
        ("dual_bs_fa", dual),
    ]:
        m = write_trace_variants(name, evs)
        meta_rows.append(m)
        print(f"  {name:18s}: {m['packets']} pkts, span={m['span_cycles']} cyc, "
              f"PIR={m['avg_pir_per_node']:.6f}, inter-chiplet={m['inter_chiplet_pct']}%, "
              f"data={m['data_pkt_pct']}%, pairs={m['unique_pairs']}")

    out_csv = os.path.join(OUT_META_DIR, "trace_characteristics.csv")
    with open(out_csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(meta_rows[0].keys()))
        w.writeheader()
        w.writerows(meta_rows)
    print(f"Saved {out_csv}")


if __name__ == "__main__":
    main()
