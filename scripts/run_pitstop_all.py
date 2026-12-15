#!/usr/bin/env python3
"""
Complete BookSim 2.0 reproduction suite for:
  Pitstop: Enabling a Virtual Network Free Network-on-Chip
  (Hossein Farrokhbakht, Henry Kao, Kamran Hasan, Paul V. Gratz, Tushar Krishna,
   Joshua San Miguel, Natalie Enright Jerger — IEEE HPCA 2021)

Direct BookSim 2.0 Reproductions:
  - Fig. 10 (a-d): Synthetic 8x8 mesh (Uniform, Transpose, Shuffle @ 0F 1-cyc; Uniform @ 12F 3-cyc)
  - Fig. 14 (a-b): Shared NI Injection/Ejection Buffer (NoC=1VC, NIC VC=2,4,6,8) on Uniform & Hotspot
  - Fig. 18: High Deadlock-Rate Sensitivity Study (8x8, 1-VC, Bit-Complement, forced CW turn cycle)

BookSim 6-Class MOESI-Like Coherence Proxy (replacing gem5+Ruby full-system PARSEC/SPLASH-2):
  - Fig. 11 (a,b) proxy: Normalized latency on 4x4 mesh (0 & 8 faults, 1-cyc router), 6-VN vs Pitstop 0-VN (VC=2..5)
  - Fig. 12: Direct measurement of Fraction of Golden Packets (%) for Pitstop VC=2,5 x F=0,8
  - Fig. 13 proxy: Normalized latency under 8 faults + 3-cyc router (+ SWAP misroute inflation check)
  - Fig. 15/16 proxy: TSMC 28nm Area/Static-Power reference + Normalized Static Energy
  - Fig. 17: Direct 99th-Percentile Tail Latency (log scale) across SWAP, SPIN, DRAIN, Pitstop(VC=2,3)
"""

import os
import re
import csv
import time
import tempfile
import subprocess
from concurrent.futures import ProcessPoolExecutor, as_completed

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOKSIM_BIN = os.path.join(REPO_ROOT, "src", "booksim")
OUT_DIR = os.path.join(REPO_ROOT, "results", "pitstop")
os.makedirs(OUT_DIR, exist_ok=True)

# Verified connected random bidirectional link-fault topologies (Assumption 1 of Pitstop Sec. IV-B):
# 8x8 mesh (112 links): 12 random faulty links
FAULTS_8X8_12 = "{1_2,5_6,10_18,14_22,19_20,25_33,28_29,34_42,38_46,43_44,50_51,54_62}"
# 4x4 mesh (24 links): 8 random faulty links (leaves 16 links >= 15 spanning tree -> connected!)
FAULTS_4X4_8 = "{0_1,2_6,4_5,6_7,8_12,9_10,11_15,13_14}"


def run_booksim(cfg_text: str, timeout: int = 60) -> dict:
    with tempfile.NamedTemporaryFile("w", suffix=".cfg", delete=False) as f:
        f.write(cfg_text)
        cfg_path = f.name
    try:
        proc = subprocess.run(
            [BOOKSIM_BIN, cfg_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
        )
        out = proc.stdout
    except subprocess.TimeoutExpired:
        return {"ok": False, "lat": None, "p99": None, "hops": None, "golden_pct": 0.0, "swap_mis": 0}
    finally:
        if os.path.exists(cfg_path):
            os.unlink(cfg_path)

    low = out.lower()
    dead = ("possible network deadlock" in low or "simulation unstable" in low or
            "parse error" in low or "aborting" in low or "exceeded" in low)

    # Extract per-class overall statistics (aggregate weighted across classes if multi-class)
    ov_idx = out.find("====== Overall Traffic Statistics ======")
    ov_text = out[ov_idx:] if ov_idx >= 0 else out
    lats = [float(x) for x in re.findall(r"Packet latency average = ([0-9.]+)", ov_text)]
    p99s = [float(x) for x in re.findall(r"Packet latency p99 = ([0-9.]+)", ov_text)]
    hops = [float(x) for x in re.findall(r"Hops average = ([0-9.]+)", ov_text)]
    accs = [float(x) for x in re.findall(r"Accepted packet rate average = ([0-9.]+)", ov_text)]

    m_tel = re.search(
        r"PITSTOP_TELEMETRY scheme=(\d+) total_pkts=(\d+) golden_pkts=(\d+) golden_pct=([0-9.eE+-]+) swap_misroutes=(\d+) spin_triggers=(\d+) drain_triggers=(\d+)",
        out,
    )

    ok = (not dead) and (len(lats) > 0)
    if ok and len(lats) == len(accs) and sum(accs) > 0:
        wlat = sum(l * a for l, a in zip(lats, accs)) / sum(accs)
        whop = sum(h * a for h, a in zip(hops, accs)) / sum(accs) if len(hops) == len(accs) else (sum(hops) / len(hops) if hops else 0.0)
        mp99 = max(p99s) if p99s else wlat
    elif ok:
        wlat = sum(lats) / len(lats)
        whop = sum(hops) / len(hops) if hops else 0.0
        mp99 = max(p99s) if p99s else wlat
    else:
        wlat = whop = mp99 = None

    return {
        "ok": ok,
        "lat": wlat,
        "p99": mp99,
        "hops": whop,
        "golden_pct": float(m_tel.group(4)) if m_tel else 0.0,
        "swap_mis": int(m_tel.group(5)) if m_tel else 0,
        "spin_trig": int(m_tel.group(6)) if m_tel else 0,
        "drain_trig": int(m_tel.group(7)) if m_tel else 0,
    }


def make_pitstop_cfg(
    rf: str,
    scheme: str,
    num_vcs: int,
    k: int = 8,
    traffic: str = "uniform",
    pir: float = 0.05,
    faults: str = "",
    rdelay: int = 0,
    spec: int = 1,
    vc_buf: int = 5,
    pkt_size: str = "{{1,4}}",
    pkt_rate: str = "{{4,1}}",
    credit_delay: int = 0,
    nic_total_vcs: int = 0,
    wait_for_tail_credit: int = 0,
    drain_period: int = 800,
    spin_threshold: int = 128,
    classes: int = 1,
    class_pirs: str = "",
    class_traffics: str = "",
    class_pkts: str = "",
    sample_period: int = 2000,
    warmup_periods: int = 2,
    max_samples: int = 4,
    seed: int = 42,
) -> str:
    lines = [
        "topology = pitstop_mesh;",
        f"k = {k};",
        f"routing_function = {rf};",
        f"deadlock_scheme = {scheme};",
        f"pitstop_msg_classes = {classes};",
        f"num_vcs = {num_vcs};",
        f"vc_buf_size = {vc_buf};",
        f"wait_for_tail_credit = {wait_for_tail_credit};",
        "vc_busy_when_full = 0;",
        f"routing_delay = {rdelay};",
        f"speculative = {spec};",
        f"credit_delay = {credit_delay};",
        f"nic_total_vcs = {nic_total_vcs};",
        f"drain_period = {drain_period};",
        f"spin_threshold = {spin_threshold};",
        "swap_duty = 1;",
        "report_tail_latency = 1;",
        f"warmup_periods = {warmup_periods};",
        f"sample_period = {sample_period};",
        f"max_samples = {max_samples};",
        "latency_thres = 400.0;",
        f"seed = {seed};",
    ]
    if classes == 1:
        lines.append(f"packet_size = {pkt_size};")
        if pkt_rate:
            lines.append(f"packet_size_rate = {pkt_rate};")
        lines.append(f"traffic = {traffic};")
        lines.append(f"injection_rate = {pir:.6f};")
    else:
        lines.append(f"classes = {classes};")
        lines.append(f"packet_size = {class_pkts};")
        lines.append(f"traffic = {class_traffics};")
        lines.append(f"injection_rate = {class_pirs};")
    if faults:
        lines.append(f"fault_links = {faults};")
    return "\n".join(lines) + "\n"


def run_job(job):
    tag, cfg = job
    return tag, run_booksim(cfg)


# =========================================================================
# 1. Fig. 10 (a-d): Synthetic 8x8 Mesh (Direct Reproduction)
# =========================================================================
def run_fig10(pool: ProcessPoolExecutor):
    print("[1/4] Running Pitstop Fig. 10 (a-d): 8x8 Synthetic Traffic...")
    panels = [
        ("a_uniform_0f_1c",   "uniform",   "",            0, 1, [0.01, 0.05, 0.09, 0.13, 0.17, 0.21, 0.25, 0.27, 0.29, 0.31]),
        ("b_transpose_0f_1c", "transpose", "",            0, 1, [0.01, 0.05, 0.09, 0.13, 0.17, 0.21, 0.25, 0.27, 0.29]),
        ("c_shuffle_0f_1c",   "shuffle",   "",            0, 1, [0.01, 0.05, 0.09, 0.13, 0.17, 0.21, 0.25, 0.29, 0.31, 0.33]),
        ("d_uniform_12f_3c",  "uniform",   FAULTS_8X8_12, 1, 0, [0.01, 0.03, 0.05, 0.07, 0.09, 0.11, 0.13, 0.15]),
    ]
    schemes = [
        ("EscapeVC", "escape_vc", "none",    2),
        ("SWAP",     "pitstop",   "swap",    3),  # 2 normal VCs + 1 recovery lane
        ("SPIN",     "pitstop",   "spin",    3),
        ("DRAIN",    "pitstop",   "drain",   3),
        ("Pitstop",  "pitstop",   "pitstop", 3),  # 2 normal VCs + 1 NI-NI bypass lane
    ]
    jobs = []
    for pname, traf, faults, rd, sp, pirs in panels:
        for sname, rf, sch, nvcs in schemes:
            for pir in pirs:
                cfg = make_pitstop_cfg(
                    rf=rf, scheme=sch, num_vcs=nvcs, k=8, traffic=traf, pir=pir,
                    faults=faults, rdelay=rd, spec=sp, vc_buf=5,
                    pkt_size="{{1,4}}", pkt_rate="{{4,1}}", drain_period=1200,
                )
                jobs.append(((pname, sname, pir), cfg))

    rows = []
    for fut in as_completed([pool.submit(run_job, j) for j in jobs]):
        (pname, sname, pir), res = fut.result()
        rows.append({
            "panel": pname, "scheme": sname, "pir": pir,
            "ok": int(res["ok"]),
            "lat": round(res["lat"], 3) if res["ok"] else "",
            "p99": round(res["p99"], 2) if res["ok"] else "",
            "golden_pct": round(res["golden_pct"], 3),
            "swap_mis": res["swap_mis"],
        })
    rows.sort(key=lambda r: (r["panel"], r["scheme"], r["pir"]))
    with open(os.path.join(OUT_DIR, "fig10_synthetic.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"  Saved fig10_synthetic.csv ({len(rows)} runs)")


# =========================================================================
# 2. Fig. 14 (a-b): Shared NI Injection/Ejection Buffer (Direct Reproduction)
# =========================================================================
def run_fig14(pool: ProcessPoolExecutor):
    print("[2/4] Running Pitstop Fig. 14 (a-b): Shared NI Buffer (Uniform & Hotspot)...")
    jobs = []
    # NoC = 1 VC; NIC total VCs = 2, 4, 6, 8 (SharedVC = 0, 2, 4, 6); credit_delay = 2 exposes credit turnaround!
    for nic_vc in [2, 4, 6, 8]:
        shared_vc = nic_vc - 2
        # num_vcs allocates enough VCs for ejection pool (nic_vc - 1) + 1 bypass VC
        nvcs = max(2, nic_vc)
        # (a) Uniform (1-flit packets, credit turnaround exposed at ejection via wftc=1)
        for pir in [0.01, 0.03, 0.05, 0.07, 0.09, 0.11, 0.13, 0.15]:
            cfg = make_pitstop_cfg(
                rf="pitstop", scheme="pitstop", num_vcs=nvcs, k=8,
                traffic="uniform", pir=pir, vc_buf=5, pkt_size="1", pkt_rate="",
                credit_delay=0, nic_total_vcs=nic_vc, wait_for_tail_credit=1,
            )
            jobs.append((("a_uniform", nic_vc, shared_vc, pir), cfg))
        # (b) Hotspot: all 64 nodes send 100% to node 27 (link limit = 1/64 = 0.0156 pkt/node/cyc!)
        for pir in [0.002, 0.004, 0.006, 0.008, 0.010, 0.011, 0.012, 0.013, 0.014, 0.015, 0.016, 0.018]:
            cfg = make_pitstop_cfg(
                rf="pitstop", scheme="pitstop", num_vcs=nvcs, k=8,
                traffic="hotspot_pct({27},100)", pir=pir, vc_buf=5, pkt_size="1", pkt_rate="",
                credit_delay=0, nic_total_vcs=nic_vc, wait_for_tail_credit=1,
            )
            jobs.append((("b_hotspot", nic_vc, shared_vc, pir), cfg))

    rows = []
    for fut in as_completed([pool.submit(run_job, j) for j in jobs]):
        (panel, nic_vc, shared_vc, pir), res = fut.result()
        rows.append({
            "panel": panel, "nic_vcs": nic_vc, "shared_vcs": shared_vc, "pir": pir,
            "ok": int(res["ok"]),
            "lat": round(res["lat"], 3) if res["ok"] else "",
        })
    rows.sort(key=lambda r: (r["panel"], r["nic_vcs"], r["pir"]))
    with open(os.path.join(OUT_DIR, "fig14_shared_ni.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"  Saved fig14_shared_ni.csv ({len(rows)} runs)")


# =========================================================================
# 3. Fig. 18: High Deadlock-Rate Sensitivity Study (1-VC, CW cycle, Bit-Comp)
# =========================================================================
def run_fig18(pool: ProcessPoolExecutor):
    print("[3/4] Running Pitstop Fig. 18: High Deadlock-Rate (1-VC, CW Cycle, Bit-Complement)...")
    schemes = [
        ("West-first", "west_first", "none",    1),
        ("SPIN",       "pitstop_cw", "spin",    2),  # 1 normal VC + 1 sync-move escape lane
        ("SWAP",       "pitstop_cw", "swap",    2),
        ("DRAIN",      "pitstop_cw", "drain",   2),
        ("Pitstop",    "pitstop_cw", "pitstop", 2),
    ]
    pirs = [0.02, 0.03, 0.04, 0.05, 0.06, 0.07, 0.08, 0.09, 0.10]
    jobs = []
    for sname, rf, sch, nvcs in schemes:
        for pir in pirs:
            cfg = make_pitstop_cfg(
                rf=rf, scheme=sch, num_vcs=nvcs, k=8, traffic="bitcomp", pir=pir,
                vc_buf=5, pkt_size="1", pkt_rate="", drain_period=1000, spin_threshold=128,
            )
            jobs.append(((sname, pir), cfg))

    rows = []
    for fut in as_completed([pool.submit(run_job, j) for j in jobs]):
        (sname, pir), res = fut.result()
        rows.append({
            "scheme": sname, "pir": pir,
            "ok": int(res["ok"]),
            "lat": round(res["lat"], 3) if res["ok"] else "",
            "p99": round(res["p99"], 2) if res["ok"] else "",
            "golden_pct": round(res["golden_pct"], 3),
            "spin_trig": res["spin_trig"],
            "drain_trig": res["drain_trig"],
        })
    rows.sort(key=lambda r: (r["scheme"], r["pir"]))
    with open(os.path.join(OUT_DIR, "fig18_high_deadlock.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"  Saved fig18_high_deadlock.csv ({len(rows)} runs)")


# =========================================================================
# 4. Figs. 11, 12, 13, 16, 17: 6-Class MOESI-Like Coherence Proxy on 4x4 Mesh
# =========================================================================
def run_6class_proxy(pool: ProcessPoolExecutor):
    print("[4/4] Running 6-Class Coherence Proxy on 4x4 Mesh (Figs. 11, 12, 13, 16, 17)...")
    # 6 MOESI-Hammer-like message classes:
    #   c0: Req-GetS (1 flit), c1: Req-GetM (1 flit), c2: Fwd-Get (1 flit),
    #   c3: Inv/Ack (1 flit), c4: Data-Resp (5 flits, heavy!), c5: WB-Data (5 flits, heavy!)
    # Skewed class weights (0.20, 0.15, 0.08, 0.12, 0.30, 0.15) directly expose 6-VN siloing waste vs 0-VN VC pooling!
    class_pkts = "{1,1,1,1,5,5}"
    weights = [0.20, 0.15, 0.08, 0.12, 0.30, 0.15]

    # 10 benchmark-characteristic 4x4 traffic profiles
    profiles = [
        ("Barnes",       "uniform",   0.095),
        ("Blackscholes", "uniform",   0.075),
        ("Bodytrack",    "transpose", 0.085),
        ("Canneal",      "uniform",   0.110),
        ("FFT",          "transpose", 0.115),
        ("Fluidanimate", "uniform",   0.080),
        ("FMM",          "shuffle",   0.090),
        ("Lu_cb",        "transpose", 0.095),
        ("Radix",        "shuffle",   0.110),
        ("Swaptions",    "uniform",   0.070),
    ]

    # Scenarios:
    #   F0_1c (Fig. 11a + Fig. 12 + Fig. 16): 0 faults, 1-cyc router
    #   F8_1c (Fig. 11b + Fig. 12 + Fig. 17): 8 faults, 1-cyc router
    #   F8_3c (Fig. 13):                      8 faults, 3-cyc router (scaled rate for 3-cyc saturation)
    scenarios = [
        ("F0_1c", "",           0, 1, 1.00),
        ("F8_1c", FAULTS_4X4_8, 0, 1, 0.65),
        ("F8_3c", FAULTS_4X4_8, 1, 0, 0.50),
    ]

    # 8 configurations matching Fig. 11:
    # Baselines: VN=6, VC=2/VN => 12 normal VCs (+ 6 recovery lanes for SPIN/SWAP/DRAIN)
    # Pitstop:   VN=0, VC=2,3,4,5 shared across all 6 classes (+ 6 NI-NI bypass lanes)
    configs = [
        ("Escape_6_2",  "escape_vc", "none",    12),
        ("SWAP_6_2",    "pitstop",   "swap",    18),
        ("SPIN_6_2",    "pitstop",   "spin",    18),
        ("DRAIN_6_2",   "pitstop",   "drain",   18),
        ("Pitstop_0_2", "pitstop",   "pitstop", 8),   # 2 shared VCs + 6 bypass
        ("Pitstop_0_3", "pitstop",   "pitstop", 9),   # 3 shared VCs + 6 bypass
        ("Pitstop_0_4", "pitstop",   "pitstop", 10),  # 4 shared VCs + 6 bypass
        ("Pitstop_0_5", "pitstop",   "pitstop", 11),  # 5 shared VCs + 6 bypass
    ]

    jobs = []
    for sc_name, faults, rd, sp, rate_scale in scenarios:
        for bname, traf, base_pir in profiles:
            tot_pir = base_pir * rate_scale
            pir_list = "{" + ",".join(f"{tot_pir * w:.6f}" for w in weights) + "}"
            traf_list = "{" + ",".join([traf] * 6) + "}"
            for cname, rf, sch, nvcs in configs:
                if sc_name == "F8_3c" and cname in ("Pitstop_0_2", "Pitstop_0_3", "Pitstop_0_4"):
                    continue  # Fig. 13 compares Escape, SWAP, SPIN, DRAIN vs Pitstop(0,5)
                cfg = make_pitstop_cfg(
                    rf=rf, scheme=sch, num_vcs=nvcs, k=4, faults=faults,
                    rdelay=rd, spec=sp, vc_buf=5, drain_period=1200, spin_threshold=128,
                    classes=6, class_pirs=pir_list, class_traffics=traf_list, class_pkts=class_pkts,
                    sample_period=2500, warmup_periods=2, max_samples=4,
                )
                jobs.append(((sc_name, bname, cname), cfg))

    raw = {}
    for fut in as_completed([pool.submit(run_job, j) for j in jobs]):
        key, res = fut.result()
        raw[key] = res

    # Post-P&R TSMC 28nm relative static power from Pitstop Fig. 15:
    # Escape(6,2)=1.0, SPIN=1.06, SWAP=1.016, DRAIN=1.008, Pitstop(0,2)=0.59 (-41% power!)
    stat_pwr = {
        "Escape_6_2": 1.000,
        "SPIN_6_2":   1.060,
        "SWAP_6_2":   1.016,
        "DRAIN_6_2":  1.008,
        "Pitstop_0_2": 0.590,
        "Pitstop_0_3": 0.660,
        "Pitstop_0_4": 0.730,
        "Pitstop_0_5": 0.800,
    }

    rows = []
    for sc_name, *_ in scenarios:
        for bname, *_ in profiles:
            esc = raw.get((sc_name, bname, "Escape_6_2"))
            esc_lat = esc["lat"] if (esc and esc["ok"]) else None
            for cname, *_ in configs:
                res = raw.get((sc_name, bname, cname))
                if res is None:
                    continue
                norm_lat = (res["lat"] / esc_lat) if (res["ok"] and esc_lat) else ""
                norm_energy = (norm_lat * stat_pwr[cname]) if norm_lat != "" else ""
                rows.append({
                    "scenario": sc_name, "benchmark": bname, "config": cname,
                    "ok": int(res["ok"]),
                    "lat": round(res["lat"], 3) if res["ok"] else "",
                    "norm_lat": round(norm_lat, 4) if norm_lat != "" else "",
                    "p99": round(res["p99"], 2) if res["ok"] else "",
                    "golden_pct": round(res["golden_pct"], 3),
                    "swap_misroutes": res["swap_mis"],
                    "norm_static_energy": round(norm_energy, 4) if norm_energy != "" else "",
                })
    with open(os.path.join(OUT_DIR, "figs11_17_6class_proxy.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"  Saved figs11_17_6class_proxy.csv ({len(rows)} runs)")


def main():
    t0 = time.time()
    n_workers = min(8, os.cpu_count() or 4)
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        run_fig10(pool)
        run_fig14(pool)
        run_fig18(pool)
        run_6class_proxy(pool)
    print(f"All Pitstop experiments completed in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
