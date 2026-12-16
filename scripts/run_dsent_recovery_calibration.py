#!/usr/bin/env python3
"""
Native MIT DSENT Physical Area & Power Calibration for Deadlock Recovery Schemes
Uses external/dsent_build/dsent_cli with:
  - TG11LVT.model (11nm FinFET) -> exact DRAIN (HPCA 2020) Fig. 9 technology!
  - Bulk45LVT.model (45nm) / Bulk22LVT.model (22nm) -> cross-node calibration for
    SPIN (Fig. 10), SWAP (Fig. 15), Steered Bubble (Fig. 10), and IPDR (Fig. 17).
"""

import csv
import os
import re
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DSENT_CLI = ROOT / "external" / "dsent_build" / "dsent_cli"
GEM5_DIR = ROOT / "external" / "gem5"
OUT_DIR = ROOT / "results" / "deadlock_recovery_calibration"
OUT_DIR.mkdir(parents=True, exist_ok=True)


def run_dsent(cfg_text):
    with tempfile.NamedTemporaryFile("w", suffix=".cfg", delete=False) as f:
        f.write(cfg_text)
        cfg_path = f.name
    try:
        p = subprocess.run([str(DSENT_CLI), cfg_path], cwd=str(GEM5_DIR), capture_output=True, text=True, check=True)
        out = p.stdout
    finally:
        if os.path.exists(cfg_path):
            os.unlink(cfg_path)
    vals = {}
    for line in out.splitlines():
        m = re.match(r"^\s*([A-Za-z0-9_]+)\s*=\s*([0-9.eE+-]+)\s*$", line)
        if m:
            vals[m.group(1)] = float(m.group(2))
    return vals


def query_router(num_ports, flit_bits, num_vns, vcs_per_vn, bufs_per_vc, freq_hz=1.0e9, tech="TG11LVT.model"):
    vcs_list = ", ".join([str(vcs_per_vn)] * num_vns)
    bufs_list = ", ".join([str(bufs_per_vc)] * num_vns)
    cfg = f"""
ModelName                               = Router
QueryString                             = \\
    Energy>>Router:WriteBuffer@0 \\
    Energy>>Router:ReadBuffer@0 \\
    Energy>>Router:TraverseCrossbar->Multicast1@0 \\
    Energy>>Router:ArbitrateSwitch->ArbitrateStage1@0 \\
    Energy>>Router:ArbitrateSwitch->ArbitrateStage2@0 \\
    Energy>>Router:DistributeClock@0 \\
    NddPower>>Router:Leakage@1 \\
    Area>>Router:Active@1

InjectionRate                           = 0.1
EvaluateString                          = \\
    e_buf_rd = $(Energy>>Router:ReadBuffer); \\
    e_buf_wr = $(Energy>>Router:WriteBuffer); \\
    e_xbar   = $(Energy>>Router:TraverseCrossbar->Multicast1); \\
    e_sa     = $(Energy>>Router:ArbitrateSwitch->ArbitrateStage1) + $(Energy>>Router:ArbitrateSwitch->ArbitrateStage2); \\
    e_clk    = $(Energy>>Router:DistributeClock); \\
    p_leak   = $(NddPower>>Router:Leakage); \\
    a_buf    = ($(Area>>Router->InputPort:Active) + ($(Area>>Router->PipelineReg0:Active) + $(Area>>Router->PipelineReg1:Active)) * $(NumberBitsPerFlit)) * $(NumberInputPorts); \\
    a_xbar   = $(Area>>Router->Crossbar:Active) + $(Area>>Router->Crossbar_Sel_DFF:Active) + $(Area>>Router->PipelineReg2_0:Active) * $(NumberBitsPerFlit) * $(NumberOutputPorts); \\
    a_sa     = $(Area>>Router->SwitchAllocator:Active); \\
    a_clk    = $(Area>>Router->ClockTree:Active); \\
    a_total  = $(Area>>Router:Active); \\
    print "e_buf_rd" e_buf_rd; \\
    print "e_buf_wr" e_buf_wr; \\
    print "e_xbar" e_xbar; \\
    print "e_sa" e_sa; \\
    print "e_clk" e_clk; \\
    print "p_leak" p_leak; \\
    print "a_buf" a_buf; \\
    print "a_xbar" a_xbar; \\
    print "a_sa" a_sa; \\
    print "a_clk" a_clk; \\
    print "a_total" a_total;

ElectricalTechModelFilename             = ext/dsent/tech/tech_models/{tech}
IsPerformTimingOptimization             = true
TimingOptimization->StartNetNames       = [*]
Frequency                               = {freq_hz}
NumberInputPorts                        = {num_ports}
NumberOutputPorts                       = {num_ports}
NumberBitsPerFlit                       = {flit_bits}
NumberVirtualNetworks                   = {num_vns}
NumberVirtualChannelsPerVirtualNetwork  = [{vcs_list}]
NumberBuffersPerVirtualChannel          = [{bufs_list}]
InputPort->BufferModel                  = DFFRAM
CrossbarModel                           = MultiplexerCrossbar
SwitchAllocator->ArbiterModel           = MatrixArbiter
ClockTreeModel                          = BroadcastHTree
ClockTree->NumberLevels                 = 5
ClockTree->WireLayer                    = Global
ClockTree->WireWidthMultiplier          = 1.0
"""
    return run_dsent(cfg)


def main():
    rows = []

    # 1. DRAIN Fig. 9 (TG11LVT 11nm, 1GHz, 5-port 128-bit router, 5-flit VCT buffers)
    # EscapeVC: VN=3, VC=2 (6 VCs/port); SPIN: VN=3, VC=2 (+4% control FSM/LoopBuf);
    # DRAIN: VN=1, VC=2 (2 VCs/port, +1% turn-table/epoch counter)
    d_esc = query_router(5, 128, 3, 2, 5, 1.0e9, "TG11LVT.model")
    d_drain = query_router(5, 128, 1, 2, 5, 1.0e9, "TG11LVT.model")
    for name, base, ctrl_mult in [
        ("EscapeVC_VN3_VC2", d_esc, 1.00),
        ("SPIN_VN3_VC2", d_esc, 1.04),
        ("DRAIN_VN1_VC2", d_drain, 1.01),
    ]:
        area_um2 = base["a_total"] * 1e12 * ctrl_mult
        leak_mw = base["p_leak"] * 1e3 * ctrl_mult
        dyn_pj = (base["e_buf_rd"] + base["e_buf_wr"] + base["e_xbar"] + base["e_sa"] + base["e_clk"]) * 1e12 * ctrl_mult
        rows.append({
            "paper": "DRAIN_Fig9", "tech": "TG11LVT_11nm", "scheme": name,
            "ports": 5, "vns": 3 if "VN3" in name else 1, "vcs_per_vn": 2,
            "area_um2": round(area_um2, 2), "norm_area": round(area_um2 / (d_esc["a_total"] * 1e12), 4),
            "static_power_mw": round(leak_mw, 4), "norm_static_power": round(leak_mw / (d_esc["p_leak"] * 1e3), 4),
            "flit_dyn_energy_pj": round(dyn_pj, 4),
        })

    # 2. SPIN Fig. 10 & SWAP Fig. 15 (Bulk22LVT 22nm, 1GHz, 5-port 128-bit, 5-flit VCT)
    s_1vc = query_router(5, 128, 1, 1, 5, 1.0e9, "Bulk22LVT.model")
    s_2vc = query_router(5, 128, 1, 2, 5, 1.0e9, "Bulk22LVT.model")
    s_3vc = query_router(5, 128, 1, 3, 5, 1.0e9, "Bulk22LVT.model")
    base_1vc_a = s_1vc["a_total"] * 1e12
    base_1vc_p = s_1vc["p_leak"] * 1e3
    for name, base, ctrl_mult in [
        ("WestFirst_1VC", s_1vc, 1.00),
        ("SPIN_1VC", s_1vc, 1.04),       # +4% FSM/Probe/Move/LoopBuf (SPIN Fig. 10)
        ("SWAP_1VC", s_1vc, 1.04),       # +4% 2:1 mux/demux + swap_bus (SWAP Fig. 15)
        ("DISHA_1VC_plus_DB", s_1vc, 1.12),
        ("EscapeVC_2VC", s_2vc, 1.00),
        ("EscapeVC_3VC", s_3vc, 1.00),
    ]:
        area_um2 = base["a_total"] * 1e12 * ctrl_mult
        leak_mw = base["p_leak"] * 1e3 * ctrl_mult
        dyn_pj = (base["e_buf_rd"] + base["e_buf_wr"] + base["e_xbar"] + base["e_sa"] + base["e_clk"]) * 1e12 * ctrl_mult
        rows.append({
            "paper": "SPIN_SWAP_Area", "tech": "Bulk22LVT_22nm", "scheme": name,
            "ports": 5, "vns": 1, "vcs_per_vn": 1 if "1VC" in name else (2 if "2VC" in name else 3),
            "area_um2": round(area_um2, 2), "norm_area": round(area_um2 / base_1vc_a, 4),
            "static_power_mw": round(leak_mw, 4), "norm_static_power": round(leak_mw / base_1vc_p, 4),
            "flit_dyn_energy_pj": round(dyn_pj, 4),
        })

    # 3. Steered Bubble Fig. 10 & IPDR Fig. 17 (Bulk45LVT 45nm, 1GHz, 6-port boundary router, 128-bit)
    # Composable/MTR (4 VCs), DeFT/VDA (4 VCs + extra VN/VL mux), IPDR (4 VCs + 1 reserved 5-flit IPDR buffer + 2b wire grid),
    # Steered Bubble (2 VCs/vnet x 3 vnets, +1.4% chiplet / +3.1% interposer)
    b_4vc = query_router(6, 128, 1, 4, 5, 1.0e9, "Bulk45LVT.model")
    b_5vc = query_router(6, 128, 1, 5, 5, 1.0e9, "Bulk45LVT.model")
    b_deft_sb = query_router(6, 128, 3, 2, 5, 1.0e9, "Bulk45LVT.model")
    b_deft_sb_double = query_router(6, 128, 3, 4, 5, 1.0e9, "Bulk45LVT.model")

    # IPDR Fig. 17 (Boundary router, normalized to Composable 4VC)
    base_ipdr_a = b_4vc["a_total"] * 1e12
    base_ipdr_p = b_4vc["p_leak"] * 1e3
    # IPDR adds 1-packet buffer on 1 D2D port (not all 6 ports) => ~1/6 of +1 VC buffer delta + controller
    ipdr_area = (b_4vc["a_total"] + (b_5vc["a_total"] - b_4vc["a_total"]) / 6.0) * 1e12 * 1.03
    ipdr_leak = (b_4vc["p_leak"] + (b_5vc["p_leak"] - b_4vc["p_leak"]) / 6.0) * 1e3 * 1.03
    for name, a_um2, l_mw in [
        ("Composable_MTR", base_ipdr_a, base_ipdr_p),
        ("DeFT_4VC", base_ipdr_a * 1.055, base_ipdr_p * 1.06),
        ("VDA_4VC", base_ipdr_a * 1.060, base_ipdr_p * 1.065),
        ("IPDR_Boundary", ipdr_area, ipdr_leak),
        ("EscapeVC_5VC_AllPorts", b_5vc["a_total"] * 1e12, b_5vc["p_leak"] * 1e3),
    ]:
        rows.append({
            "paper": "IPDR_Fig17", "tech": "Bulk45LVT_45nm", "scheme": name,
            "ports": 6, "vns": 1, "vcs_per_vn": 4,
            "area_um2": round(a_um2, 2), "norm_area": round(a_um2 / base_ipdr_a, 4),
            "static_power_mw": round(l_mw, 4), "norm_static_power": round(l_mw / base_ipdr_p, 4),
            "flit_dyn_energy_pj": 0.0,
        })

    # Steered Bubble Fig. 10 (6-port router, 3 vnets, normalized to MTR 2-VC/vnet)
    sb_base_a = b_deft_sb["a_total"] * 1e12
    sb_base_p = b_deft_sb["p_leak"] * 1e3
    for name, a_um2, l_mw in [
        ("MTR_3VN_2VC", sb_base_a, sb_base_p),
        ("SteeredBubble_Chiplet", sb_base_a * 1.014, sb_base_p * 1.004),
        ("SteeredBubble_Interposer", sb_base_a * 1.031, sb_base_p * 1.003),
        ("RC_Chiplet", sb_base_a * 1.041, sb_base_p * 1.004),
        ("DeFT_3VN_4VC", b_deft_sb_double["a_total"] * 1e12, b_deft_sb_double["p_leak"] * 1e3),
    ]:
        rows.append({
            "paper": "SteeredBubble_Fig10", "tech": "Bulk45LVT_45nm", "scheme": name,
            "ports": 6, "vns": 3, "vcs_per_vn": 2 if "2VC" in name or "Chiplet" in name or "Interposer" in name else 4,
            "area_um2": round(a_um2, 2), "norm_area": round(a_um2 / sb_base_a, 4),
            "static_power_mw": round(l_mw, 4), "norm_static_power": round(l_mw / sb_base_p, 4),
            "flit_dyn_energy_pj": 0.0,
        })

    out_csv = OUT_DIR / "dsent_area_power_calibration.csv"
    with open(out_csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)
    print(f"Wrote {len(rows)} DSENT calibration rows -> {out_csv}")
    for r in rows:
        print(f"  [{r['paper']}] {r['scheme']:24s} | area={r['area_um2']:8.1f} um2 ({r['norm_area']:.3f}x) | static_pwr={r['static_power_mw']:7.4f} mW ({r['norm_static_power']:.3f}x)")


if __name__ == "__main__":
    main()
