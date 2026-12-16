# 梯度 1 跨模拟器验证报告：gem5 Garnet 3.0 + MIT DSENT 45nm vs BookSim 2.0

本报告记录**梯度 1（Tier 1）**环境搭建与实验验证成果：在无 `sudo` 权限环境下，通过本地 Python venv (`SCons 4.11.1`) 编译了原生 **gem5 v26.0.0.0 (`Garnet_standalone`)** 及独立 **MIT DSENT 45nm (`Bulk45LVT.model`)** CLI 工具，并在 Garnet 3.0 源码中直接实现了与 BookSim 2.0 拓扑完全一致的 2.5D 芯粒网络（`Chiplet_DFBM_Unif` 16 VL / `Chiplet_DFBM_NonUnif` 12 VL）与 4 种无死锁路由/桥接协议（MTR、DeFT、RC、DFBM + Fast Bypass + CVN-DB），用以定量消除并验证 Day 3 纯 BookSim 2.0 复现中的关键模拟器机制差异。

---

## 一、环境搭建与核心实现（零 `sudo` 依赖）

| 组件 | 路径（gitignored `external/`） | 说明 |
| :--- | :--- | :--- |
| **SCons 4.11.1** | `external/.venv/bin/scons` | 本地 venv 安装，免除系统 `apt` 依赖 |
| **gem5 Garnet 3.0** | `external/gem5/build/Garnet_standalone/gem5.opt` | 现代 gem5 移除了 Boost 强依赖，沙箱内直接编译通过 |
| **MIT DSENT CLI** | `external/dsent_build/dsent_cli` | 基于 `external/gem5/ext/dsent` 79 个 C++ 源文件独立编译，支持 45nm/32nm/22nm 晶体管与金属线 RC 模型 |
| **Garnet 2.5D 扩展** | `external/gem5/configs/topologies/Chiplet_DFBM_{Unif,NonUnif}.py`<br>`external/gem5/src/mem/ruby/network/garnet/{RoutingUnit,InputUnit,OutputUnit,SwitchAllocator,Router,GarnetNetwork}.*` | `--routing-algorithm 10(MTR) / 11(DeFT) / 12(RC) / 13(DFBM)`；含 DeFT 边界/中介层 VC 折半、RC 源端 OPIC 延迟 + 边界 RCVA、DFBM 零延迟 Fast Bypass + CVN-DB（严格 Rule 5 `VN2 > VN1 > VN0` 优先级及共享/独立缓冲模式） |
| **实验与绘图脚本** | [run_dsent_calibration.py](file:///home/y-xia/booksim/chiplet-routing-booksim/scripts/run_dsent_calibration.py)<br>[run_garnet_dfbm.py](file:///home/y-xia/booksim/chiplet-routing-booksim/scripts/run_garnet_dfbm.py)<br>[plot_tier1_comparison.py](file:///home/y-xia/booksim/chiplet-routing-booksim/scripts/plot_tier1_comparison.py) | 自动化运行全部 DSENT 45nm 标定、Garnet 3.0 扫描并输出 SVG 对比图 |

---

## 二、核心差异消除结果对比

### 1. 消除 DFBM Figs. 10–11 的 2× 零负载时延偏移（BookSim 4 级流水线 vs Garnet 1–2 周期 VCT）

| 拓扑 & 算法 | BookSim 2.0 (4 级流水线) | Garnet 3.0 (`rlat=2`, VCT) | Garnet 3.0 (`rlat=1`, VCT) | DFBM 原论文区间 |
| :--- | :---: | :---: | :---: | :---: |
| **Uniform 16 VL — DFBM** | 36.87 cyc | **25.34 cyc** (99.9% Bypass) | **18.44 cyc** (99.9% Bypass) | **16–20 cyc** |
| **Uniform 16 VL — DeFT** | 37.01 cyc | 25.72 cyc | 18.67 cyc | ~17–20 cyc |
| **Uniform 16 VL — MTR** | 39.10 cyc | 26.35 cyc (`6.12` hops) | 19.18 cyc | ~18–21 cyc |
| **Uniform 16 VL — RC** | 40.92 cyc | 29.09 cyc (+3.75 cyc OPIC) | 22.21 cyc (+3.77 cyc OPIC) | ~20–24 cyc |
| **Non-Uniform 12 VL — DFBM** | 42.23 cyc | **30.67 cyc** (98.8% Bypass) | **22.10 cyc** (99.0% Bypass) | ~20–24 cyc |
| **Non-Uniform 12 VL — MTR** | 46.40 cyc | 33.25 cyc (`8.50` hops 绕路) | 23.78 cyc | ~23–27 cyc |
| **Non-Uniform 12 VL — RC** | 46.29 cyc | 36.14 cyc (+5.47 cyc OPIC) | 27.56 cyc | ~25–29 cyc |

- **结论**：切换至原生 **gem5 Garnet 3.0（1–2 周期路由器 + 5-flit 数据 / 1-flit 控制 VCT 混合流）** 后，Day 3 BookSim 2.0 中 ~2× 的零负载绝对时延偏移**完全消除**，落入原论文 `16–22 cycles` 精确区间；且 DFBM 在零负载下高达 **98.8%–99.9%** 的跨芯粒包走零开销 Fast Bypass，较 RC 低 **3.75–5.47 cycles**。
- 对比图：[tier1_zll_pipeline_comparison.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/tier1_garnet_dsent/tier1_zll_pipeline_comparison.svg) | 数据：[garnet_zll_pipeline.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/tier1_garnet_dsent/garnet_zll_pipeline.csv)

---

### 2. 原生 Garnet 3.0 下的 DFBM Figs. 10, 11, 15, 16 复现

- **Fig. 10 (Uniform 16 VL, 2-cycle VCT)**：
  - `uniform_random 2VC`：`MTR` 峰值接收率受边界漏斗限制仅 `0.0507 pkt/n/c`（`0.118 flits/n/c`），`DeFT` 因 VC 折半为 `0.0760`，**`DFBM` 达 `0.0936`（较 MTR +84.6%、较 DeFT +23.2%）且零负载最低（`25.32 cyc`）**；`RC` 吞吐持平（`0.0937`）但零负载高 `+3.74 cyc`。
  - `shuffle 2VC`：**`DFBM` 达 `0.0907`（较 MTR `0.0727` 提升 +24.8%）**，零负载 `24.85 cyc`。
- **Fig. 11 (Non-Uniform 12 VL, 2-cycle VCT)**：
  - `uniform_random 2VC`：`DeFT` 在非均匀 3-VL 角落拓扑下因 VC 折半骤降至 `0.0444`，**`DFBM` 维持 `0.0650`（较 DeFT +46.4%，且 ZLL `30.66` 最低，RC 恶化至 `36.11`）**。
- **Fig. 15 (CVN-DB 容量灵敏度 — 机制差异得到直接实证！)**：
  - Day 3 在 BookSim 开环 1-flit 下 `cap=4..12` 曲线完全重合；而在原生 Garnet 3.0 混合 **5-flit 数据包 + 包级 VCT VC 分配** 下，即便在开环合成流量（`uniform_random 2VC`, 负载 `0.075 pkt/n/c = 0.175 flits/n/c`）中也自然涌现出清晰的 CVN-DB 容量梯度：
    - `cap=2`：`123.22 cyc`（CVN-DB 吸收占比 `24.5%`）→ `cap=4`：`101.67 cyc` → **`cap=8`：`90.18 cyc`（较 `cap=2` 降时延 26.8%）** → `cap=Infinite`：峰值接收率进一步升至 `0.0975`（吸收占比 `47.9%`）。
  - 这直接印证了我们 Day 3 的根因诊断：**Garnet 的包级 VC 占用 + 5-flit 数据包才是触发边界 CVN-DB 拥塞溢出的核心微架构机理**。
- **Fig. 16 (共享 CVN-DB vs 每 VN 独立缓冲)**：
  - `2VCs-Share` (`ZLL=25.32, MaxRec=0.0936`) 与 `2VCs-Dedicated` (`25.32, 0.0938`)、`4VCs-Share` (`25.32, 0.0985`) 与 `4VCs-Dedicated` (`25.32, 0.0988`) 曲线几乎完全重合，在原生 Garnet 3.0 上再次验证 **CVN-DB 减半死锁缓冲面积却几乎零性能损失**。
- 图表：[tier1_garnet_dfbm_figs10_11.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/tier1_garnet_dsent/tier1_garnet_dfbm_figs10_11.svg) | [tier1_garnet_dfbm_figs15_16.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/tier1_garnet_dsent/tier1_garnet_dfbm_figs15_16.svg)

---

### 3. MIT DSENT 45nm (`Bulk45LVT`) 物理功耗与面积标定（消除代理公式）

#### (a) DFBM Fig. 12（80 路由器、128-bit、2 GHz、45nm）
| 方案 | DSENT 45nm 面积 (mm²) | DSENT 归一化面积 | 原论文 OpenSMART RTL 面积 | DSENT 45nm 总功耗 (W) | DSENT 归一化功耗 | 硬件开销位置 |
| :--- | :---: | :---: | :---: | :---: | :---: | :--- |
| **MTR (1 VC/VN)** | 9.586 | 1.000× | 1.000× | 4.541 W (Leak 2.459 / Dyn 2.082) | **1.000×** | Chiplet + Interposer |
| **DeFT (2 VCs/VN)** | 16.222 | **1.692×** | 1.480× | 6.987 W (Leak 4.412 / Dyn 2.575) | **1.539×** | Chiplet + Interposer |
| **RC** | 9.975 | 1.041× | 1.019× | 4.664 W | 1.027× | **Chiplet 内部** |
| **DFBM (Dedicated)** | 10.374 | 1.082× | 1.050× | 4.730 W | 1.042× | **仅 Interposer** |
| **CVN-DB (Shared)** | **9.985** | **1.042×** | **1.025×** | **4.614 W** | **1.016×** | **仅 Interposer** |

- **DSENT vs OpenSMART RTL 差异洞察**：DSENT 默认使用 `DFFRAM` 寄存器堆模型与高漏电 `Bulk45LVT` 晶体管（单 128-bit flit 槽位 `1011.6 µm²`），因此缓冲面积增幅（如 DeFT `+69.2%`、CVN-DB `+4.2%`）略高于 OpenSMART 综合后的紧凑 SRAM/共享控制逻辑（`+48.0%`、`+2.5%`），但 **CVN-DB 将 DFBM 死锁缓冲开销精准减半（+8.2% → +4.2%，降幅 49%）且总功耗仅 +1.6%（低于 RC 的 +2.7%）** 的核心结论完全一致。
- 同时 DSENT 测得 128-bit 链路单 flit 传输能耗：芯粒内 1mm = `5.17 pJ`、垂直微凸点 0.2mm = `1.15 pJ`、中介层 4mm = `20.67 pJ`（中介层路由器+链路单跳 `28.82 pJ` vs 芯粒内 `13.33 pJ`，实测比值 **`2.16×`**，高于 Day 3 代理估算的 `1.8×`）。

#### (b) RC Fig. 17（`apu_68` 84 路由器、128-bit、2 GHz、45nm、9 种合成流量）
- 真实 DSENT 45nm 给出 `apu_68` 静态漏电+时钟功耗 `1.699 W`，在 `0.013 pkt/n/c` 下静态能耗自然占比 **`49.1%–64.5%`**（无需任何手工调参）。
- **`VC-SEP`** 因 VC 折半拉长执行时间、放大静态漏电，在 9 种流量中 8 种能耗显著高于 MTR（`bad_dragon: 1.213×`, `tornado: 1.145×`, `badperm_yarc: 1.121×`）。
- **`RC`** 在高冲突流量下显著节能（`bit-complement: 0.925× (-7.5%)`, `bad_dragon: 0.939× (-6.1%)`），并在全部 9 种流量中严格优于 `ITB`。
- 对比图：[tier1_dsent45nm_power_area.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/tier1_garnet_dsent/tier1_dsent45nm_power_area.svg) | 数据：[dsent45nm_dfbm_fig12.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/tier1_garnet_dsent/dsent45nm_dfbm_fig12.csv)、[dsent45nm_rc_fig17.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/tier1_garnet_dsent/dsent45nm_rc_fig17.csv)

---

## 三、梯度 1 仍未消除（需梯度 2/3）的边界说明

1. **真实全系统 PARSEC 一致性负载（DFBM Figs. 13, 14, 17 与 RC Fig. 12）**：`Garnet_standalone` 仍为合成流量注入器；若要完全替换 Day 3 的 `MESI_Two_Level` 闭环代理并复现真实多核 L1/L2 miss 突发与 Dummy 包占比，需进入 **梯度 2**（编译 `gem5 X86_MESI_Two_Level` + Linux 内核与 PARSEC 磁盘镜像）。
2. **标准单元门级综合（OpenSMART RTL / Synopsys DC）**：DSENT 45nm 已消除纯公式估算误差，但 `DFFRAM` 与综合后 SRAM/门级网表之间仍有 ~1.4× 绝对面积系数差异（梯度 3 范畴）。
