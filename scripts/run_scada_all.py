#!/usr/bin/env python3
"""
Complete BookSim 2.0 reproduction suite for:
  ScaDA-Rou: A Scalable, Deadlock-Free, and Adaptive Routing for 3-D Multi-Chiplet System
  (Lijing Zhu, Huaxi Gu, Yun Tan, Guangming Zhang, IEEE TCAS-II Vol. 73 No. 4, April 2026)

Reproduces:
  - Fig. 3 (a-e): Latency vs Packet Interval across Chiplet Scales 4x4x4(4x4, 6x6, 8x8) x 5 traffics
  - Fig. 4 (a-e): Latency vs Packet Interval across System Scales (4x4x4, 6x6x6, 8x8x8)(4x4) x 5 traffics
  - Fig. 5: Saturation Throughput (Gb/s) & Improvement (%) across Chiplet Scales
  - Fig. 6: Saturation Throughput (Gb/s) & Improvement (%) across System Scales
  - Fig. 7: Latency (us) & Improvement (%) across 10 PARSEC-characteristic Workload Proxies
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
OUT_DIR = os.path.join(REPO_ROOT, "results", "scada_rou")
os.makedirs(OUT_DIR, exist_ok=True)

FREQ_HZ = 2.5e9
PKT_BITS = 272.0  # Table I: 272 bits = 2 flits x 136 bits


def run_booksim(cfg_text: str, timeout: int = 180) -> dict:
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
        return {"ok": False, "lat_cyc": None, "acc": None, "hops": None}
    finally:
        if os.path.exists(cfg_path):
            os.unlink(cfg_path)

    dead = ("deadlock" in out.lower() or "unstable" in out.lower() or "parse error" in out.lower() or "aborting" in out.lower())
    m_lat = re.findall(r"Packet latency average = ([0-9.]+)", out)
    m_hops = re.findall(r"Hops average = ([0-9.]+)", out)
    m_acc = re.findall(r"Accepted packet rate average = ([0-9.]+)", out)
    ok = (not dead) and len(m_lat) > 0 and len(m_acc) > 0
    return {
        "ok": ok,
        "lat_cyc": float(m_lat[-1]) if m_lat else None,
        "hops": float(m_hops[-1]) if m_hops else None,
        "acc": float(m_acc[-1]) if m_acc else None,
    }


def make_scada_cfg(rf: str, mode: str, lx: int, ly: int, lz: int, m: int, pir: float,
                   hpct: int = 20, sp: int = 450, wu: int = 1, ms: int = 2, seed: int = 42) -> str:
    return "\n".join([
        "topology = scada_3d;",
        f"scada_lx = {lx};",
        f"scada_ly = {ly};",
        f"scada_lz = {lz};",
        f"scada_m = {m};",
        "scada_tsv_latency = 1;",
        "scada_d2d_latency = 1;",
        "num_vcs = 2;",
        "vc_buf_size = 4;",
        "packet_size = 2;",
        "routing_delay = 0;",
        "speculative = 1;",
        f"routing_function = {rf};",
        f"traffic = scada({mode},{lx},{ly},{lz},{m},{hpct});",
        f"injection_rate = {pir:.6f};",
        f"warmup_periods = {wu};",
        f"sample_period = {sp};",
        f"max_samples = {ms};",
        "latency_thres = 450.0;",
        f"seed = {seed};",
    ]) + "\n"


def run_job(job):
    tag, cfg, timeout = job
    return tag, run_booksim(cfg, timeout=timeout)


def run_curve(curve_spec):
    sname, lx, ly, lz, m, sp, wu, ms, ivals, mode, rf = curve_spec
    ncores = lx * ly * lz * m * m
    to = 120 if ncores >= 4096 else 60
    out_rows = []
    saturated = False
    for iv in ivals:
        pir = 0.004 / iv
        if saturated:
            # Skip deeply post-saturation points (already past knee)
            continue
        cfg = make_scada_cfg(rf, mode, lx, ly, lz, m, pir, hpct=20, sp=sp, wu=wu, ms=ms)
        res = run_booksim(cfg, timeout=to)
        lat_us = (res["lat_cyc"] / FREQ_HZ * 1e6) if (res["ok"] and res["lat_cyc"] is not None) else None
        tp_gbps = (ncores * res["acc"] * PKT_BITS * FREQ_HZ / 1e9) if (res["ok"] and res["acc"] is not None) else None
        out_rows.append({
            "scale": sname,
            "cores": ncores,
            "traffic": mode,
            "scheme": "ScaDA-Rou" if rf == "scada" else "DoR",
            "interval_1e7s": round(iv, 4),
            "pir": round(pir, 6),
            "ok": int(res["ok"]),
            "lat_cyc": round(res["lat_cyc"], 3) if res["ok"] else "",
            "lat_us": round(lat_us, 5) if lat_us is not None else "",
            "hops": round(res["hops"], 3) if res["ok"] else "",
            "acc_pir": round(res["acc"], 6) if res["ok"] else "",
            "throughput_gbps": round(tp_gbps, 2) if tp_gbps is not None else "",
        })
        if (not res["ok"]) or (lat_us is not None and lat_us > 0.18):
            saturated = True
    return out_rows


def main():
    t0 = time.time()
    scale_defs = [
        # (scale_name, lx, ly, lz, m, sp, wu, ms, intervals_1e7 from low load -> high load)
        ("4x4x4(4x4)", 4, 4, 4, 4, 450, 2, 2, [16.0, 8.0, 4.0, 2.0, 1.0, 0.5, 0.333, 0.25, 0.20]),
        ("4x4x4(6x6)", 4, 4, 4, 6, 350, 1, 2, [16.0, 8.0, 4.0, 2.0, 1.0, 0.5, 0.333, 0.25]),
        ("4x4x4(8x8)", 4, 4, 4, 8, 300, 1, 2, [25.6, 12.8, 6.4, 3.2, 1.6, 0.8, 0.5, 0.333]),
        ("6x6x6(4x4)", 6, 6, 6, 4, 300, 1, 2, [25.6, 12.8, 6.4, 3.2, 1.6, 0.8, 0.5, 0.333]),
        ("8x8x8(4x4)", 8, 8, 8, 4, 220, 1, 2, [25.6, 12.8, 6.4, 3.2, 1.6, 0.8, 0.5]),
    ]
    traffics = ["uniform", "hotspot", "reverse", "transpose", "rotation"]

    curves = []
    for sname, lx, ly, lz, m, sp, wu, ms, ivals in scale_defs:
        for mode in traffics:
            for rf in ["dor", "scada"]:
                curves.append((sname, lx, ly, lz, m, sp, wu, ms, ivals, mode, rf))

    print(f"[1/2] Running {len(curves)} ScaDA-Rou curves (early-stop on saturation) across all 5 scales x 5 traffics...")
    rows = []
    n_workers = min(8, os.cpu_count() or 4)
    done = 0
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        futs = [pool.submit(run_curve, c) for c in curves]
        for fut in as_completed(futs):
            res_rows = fut.result()
            rows.extend(res_rows)
            done += 1
            if done % 10 == 0 or done == len(curves):
                print(f"  Curves done: {done}/{len(curves)} ({len(rows)} pts, {time.time() - t0:.1f}s)")

    rows.sort(key=lambda r: (r["scale"], r["traffic"], r["scheme"], -r["interval_1e7s"]))
    with open(os.path.join(OUT_DIR, "scada_latency_sweeps.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    # Compute Figs. 5 & 6 Saturation Throughput Summary (max stable throughput per scale x traffic x scheme)
    tp_rows = []
    for sname, lx, ly, lz, m, *_ in scale_defs:
        for mode in traffics:
            sub = [r for r in rows if r["scale"] == sname and r["traffic"] == mode and r["ok"] == 1]
            dor_pts = [r for r in sub if r["scheme"] == "DoR"]
            sca_pts = [r for r in sub if r["scheme"] == "ScaDA-Rou"]
            # Filter out heavily saturated points (lat_us > 0.16 us, matching Figs. 3-4 ceiling)
            dor_ok = [r for r in dor_pts if float(r["lat_us"]) <= 0.16] or dor_pts
            sca_ok = [r for r in sca_pts if float(r["lat_us"]) <= 0.16] or sca_pts
            tp_dor = max((float(r["throughput_gbps"]) for r in dor_ok), default=0.0)
            tp_sca = max((float(r["throughput_gbps"]) for r in sca_ok), default=0.0)
            pir_dor = max((float(r["pir"]) for r in dor_ok), default=0.0)
            pir_sca = max((float(r["pir"]) for r in sca_ok), default=0.0)
            imp = 100.0 * (tp_sca - tp_dor) / tp_dor if tp_dor > 0 else 0.0
            tp_rows.append({
                "scale": sname,
                "cores": lx * ly * lz * m * m,
                "traffic": mode,
                "dor_tp_gbps": round(tp_dor, 2),
                "scada_tp_gbps": round(tp_sca, 2),
                "tp_imp_pct": round(imp, 2),
                "dor_max_pir": round(pir_dor, 6),
                "scada_max_pir": round(pir_sca, 6),
            })

    with open(os.path.join(OUT_DIR, "scada_throughput_summary.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(tp_rows[0].keys()))
        w.writeheader()
        w.writerows(tp_rows)

    # [2/2] Fig. 7: 10 PARSEC-characteristic workload proxies on 4x4x4(4x4)
    print("[2/2] Running Fig. 7 PARSEC workload proxy (10 profiles on 4x4x4(4x4))...")
    parsec_profiles = [
        ("blackscholes", "hotspot",   0.0025, 12),
        ("fluidanimate", "uniform",   0.0040, 10),
        ("canneal",      "transpose", 0.0055, 10),
        ("dedup",        "hotspot",   0.0030, 15),
        ("ferret",       "rotation",  0.0050, 10),
        ("swaptions",    "hotspot",   0.0028, 14),
        ("vips",         "transpose", 0.0048, 10),
        ("x264",         "uniform",   0.0045, 10),
        ("bodytrack",    "hotspot",   0.0032, 16),
        ("streamcluster","transpose", 0.0060, 10),
    ]
    pjobs = []
    for pname, mode, pir, hpct in parsec_profiles:
        for rf in ["dor", "scada"]:
            cfg = make_scada_cfg(rf, mode, 4, 4, 4, 4, pir, hpct=hpct, sp=600, wu=2, ms=3)
            pjobs.append(((pname, mode, pir, rf), cfg, 90))
    pmap = {}
    with ProcessPoolExecutor(max_workers=n_workers) as pool:
        for fut in as_completed([pool.submit(run_job, j) for j in pjobs]):
            (pname, mode, pir, rf), res = fut.result()
            pmap[(pname, rf)] = res

    prows = []
    for pname, mode, pir, hpct in parsec_profiles:
        rd = pmap[(pname, "dor")]
        rs = pmap[(pname, "scada")]
        ld = (rd["lat_cyc"] / FREQ_HZ * 1e6) if rd["ok"] else None
        ls = (rs["lat_cyc"] / FREQ_HZ * 1e6) if rs["ok"] else None
        imp = 100.0 * (ld - ls) / ld if (ld and ls) else ""
        prows.append({
            "trace_proxy": pname, "pattern": mode, "pir": pir,
            "dor_lat_us": round(ld, 5) if ld else "",
            "scada_lat_us": round(ls, 5) if ls else "",
            "lat_imp_pct": round(imp, 2) if imp != "" else "",
        })
    with open(os.path.join(OUT_DIR, "scada_fig7_parsec_proxy.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(prows[0].keys()))
        w.writeheader()
        w.writerows(prows)

    print(f"All ScaDA-Rou experiments completed in {time.time() - t0:.1f}s!")


if __name__ == "__main__":
    main()
