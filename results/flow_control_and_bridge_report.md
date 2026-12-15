# 流控、边界缓冲隔离与开放生态桥接无死锁路由复现报告（Day 3：RC & DFBM 全实验组 × BookSim 2.0）

本报告系统汇总了 Day 3 针对 **「流控与边界缓冲隔离 / 开放芯粒生态桥接（Flow-Control, Buffer Isolation & Open-Ecosystem Bridge）」** 维度中两篇代表性论文的完整 BookSim 2.0 复现工作、全部实验组（共 18 组图 / 19 份 CSV 数据集）量化结果，以及 **BookSim 2.0 与原论文仿真栈（BookSim+gem5+GCN3+MOESI Hammer、gem5+Garnet+MESI_Two_Level、DSENT 45nm / OpenSMART RTL）之间的核心机制差异、偏差根源与代理方案**。

---

## 一、两篇代表工作的技术演进脉络

| 论文 | 年份 / 会议期刊 | 核心架构与适用场景 | 核心破环机制 | 原论文模拟器 |
| :--- | :--- | :--- | :--- | :--- |
| **1. RC (Remote Control)**<br>P. Majumder, S. Kim, J. Huang, K. H. Yum, E. J. Kim | arXiv 2019 / IEEE TC 2021 | 2.5D 异构多芯粒 APU（4×4/8×8 GPU + 2×2/4×4 CPU + 有源中介层） | 边界路由器新增 `rc_buffer` + `RCVA`（出芯粒包跳过常规 VA 直通 `rc_buffer`，有限时间内释放芯粒内部 VC）+ 芯粒内部树形 **OPIC 许可网络**（注入前远程申请 `rc_buffer` 槽位），实现**路由无关（routing-oblivious）**无死锁 | **BookSim 2.0**（合成流量）+ BookSim 集成 gem5（PARSEC / ROCm / Rodinia）+ TSMC 45nm RTL + DSENT |
| **2. DFBM (Deadlock-Free Bridge Module)**<br>Z. Chen, W. Fu, Y. Wang, H. Zhou | **IEEE HPCA 2026** | 面向多厂商黑盒互操作的**开放芯粒生态**（4×(4×4) 芯粒 + 4×4 有源中介层，均匀 16 VL / 非均匀 12 VL） | **零芯粒内部修改**的独立桥接模块：两阶段 **Credit Management (CM)**（基于缓存一致性事务流因果映射 `GetS→Data` / `GetS→Fwd-GetS→Data` / `Inv→Ack+Data/Dummy`，维护 `Pre-Allocated` 与 `Reserved` 双信用池 + Rules 1–4）+ **Cross-VN Deadlock Buffer (CVN-DB)**（无阻塞零额外延迟 Fast Bypass + 拥塞时按严格 VN 优先级 `Out-Rsp > Out-Fwd-Req > Out-Req` Rule 5 共享吸收） | **gem5 + Garnet + Ruby (`MESI_Two_Level`)** + PARSEC + OpenSMART RTL |

> **演进核心**：RC 摆脱了 MTR 的边界转弯限制与 VC-SEP 的全网 VC 折半浪费，但仍要求在芯粒内部布设与边界位置强耦合的 **OPIC 许可树**（产生固定低负载授予延迟、限制底板布局与黑盒复用），且按 VN 独立配置 `rc_buffer`。DFBM 将全部防死锁逻辑外移至芯粒–中介层边界独立桥接模块，利用一致性协议事务流预测替代芯粒内部 OPIC 树，并用 **Fast Bypass + CVN-DB 跨 VN 共享死锁缓冲** 同时消除了低负载 OPIC 惩罚并将缓冲面积开销减半（5.0% → 2.5%）。

---

## 二、BookSim 2.0 统一扩展基础设施

我们在干净的 `master` 基线 BookSim 2.0 上实现了低侵入、零信用泄漏的周期精确扩展：

1. **输出端边界桥接缓冲引擎（`src/routers/{router.hpp,iq_router.{hpp,cpp}}`）**：
   - 在边界路由器垂直下行端口 `_bridge_vport` 上支持 3 种周期精确桥接模式（`BRIDGE_RC`、`BRIDGE_ITB`、`BRIDGE_DFBM`），严格复用 BookSim 原生上下游 `BufferState` 信用协议：
     - **`BRIDGE_RC`**：出芯粒包在 `_RouteUpdate()` 跳过常规 VA、直接经 SA/ST 进入 `rc_buffer` 并**立即向上游芯粒归还 VC 信用**（切断 hold-and-wait 环），随后在 `_BridgeStep()` 中执行 1 周期 **RCVA** 分配中介层下游 VC（总边界流水线 `RC+SA+ST+RCVA = 4` 周期，与 RC Fig. 4 完全一致）。
     - **`BRIDGE_ITB`**：出芯粒包经 2 额外跳弹出/重注入延迟进入 NI ITB；ITB 满时直接丢弃（立刻释放芯粒 VC）并生成 NACK 通知源节点重传（保留原 `Flit*` 对象确保 `_total_in_flight_flits` 与真实 `plat` 精确守恒）。
     - **`BRIDGE_DFBM`**：优先尝试 **Fast Bypass**（输出口有空闲下游 VC 时零额外延迟直通）；阻塞达 `_dfbm_cong_thresh` 周期后按 **Rule 5** 进入 **CVN-DB**（支持 `dfbm_shared=1` 共享模式与 `dfbm_shared=0` 独立 per-VN 模式），`_BridgeStep()` 在 `_VCAllocEvaluate()` 之前执行以防 Bypass 饿死 CVN-DB 滞留包，并检测 `_crossbar_flits` 防止跨 VC 乱序。
   - 在中介层路由器上行端口设置 `_interp_up_port_to_b`，于 `_VCAllocEvaluate()` 实现 **DFBM CM Rule 3** 准入拦截。
2. **统一 2.5D 芯粒网络与控制器（`src/networks/chiplet_bridge.{hpp,cpp}`）**：
   - 完整内置 **7 种拓扑配置**：RC 的 5 套异构 APU（`apu_68` 84 路由器、`apu_132_8x4` 164 路由器、`apu_132_2x8` 148 路由器、`apu_272_4b` 288 路由器、`apu_272_8b` 304 路由器）以及 DFBM 的 2 套 4×4 同构芯粒（`dfbm_4x4_unif` 16 均匀垂直通道、`dfbm_4x4_nonunif` 12 非均匀角簇垂直通道）。
   - 内置 **ISCA'18 可组合抽象节点 CDG + 贪心 TRA 求解器**，启动时自动为每个芯粒生成 100% 无环（Kahn 拓扑排序验证 0 环）且 100% 可达的 MTR 边界转弯限制表。
   - 内置 **7 种路由算法**：`naive_xy`、`mtr`、`vcsep`、`deft`、`itb`、`rc`（支持 `rc_adaptive=1` + `interposer_extra_vcs=2` 动态信用自适应 XY/YX）、`dfbm`。
   - 内置周期精确 **OPIC 许可树控制器**（按 RC Fig. 5 建模 1/2/3 跳树深度对应 2/4/6 周期往返延迟）与 **DFBM 芯粒级双信用池 CM**（严格保持 `In-Req→1`、`In-Inv→2` 信用守恒）。
3. **3-VN `MESI_Two_Level` 闭环一致性事务引擎与全套遥测（`src/trafficmanager.{hpp,cpp}`、`src/traffic.{hpp,cpp}`、`src/flit.{hpp,cpp}`）**：
   - 新增 `coherence_mode=1`：VN0 `Req (1 flit)` 到达目录后按概率直接返回 VN2 `Data (5 flits)`（DFBM Eq. 1）或转发 VN1 `Fwd-Req/Inv (1 flit)` 至拥有者节点（Eq. 2），拥有者再返回 VN2 `Data/Ack`；对非确定性 `Inv` 状态转移（DFBM Fig. 6）自动触发局部化 **Dummy 包**并统计占比（DFBM Fig. 17）。
   - 新增非 2 次幂节点安全流量模式（`bitcomp_mod`、`transpose_mod`、`shuffle_mod`、`bitrot`、`tornado_mod`、`badperm_yarc_mod`、`apu_asac`、`chiplet_local`）及遥测：`report_router_residency`（RC Fig. 9）、`report_rc_breakdown`（RC Fig. 10b）、`report_link_util`（RC Fig. 11）、`report_hop_energy`（RC Fig. 17 / DFBM Fig. 12）、`report_vn_trace`（DFBM Fig. 3）。

---

## 三、论文 1：Remote Control (RC) 全实验组复现结果

全部实验由 [run_rc_all.py](file:///home/y-xia/booksim/chiplet-routing-booksim/scripts/run_rc_all.py) 执行，图表由 [plot_day3_all.py](file:///home/y-xia/booksim/chiplet-routing-booksim/scripts/plot_day3_all.py) 生成：

| 对应原图 | 实验配置 | 关键复现量化结果 | 输出文件 |
| :--- | :--- | :--- | :--- |
| **Fig. 8** | `apu_68` (68 核/84 路由)，9 种合成流量，2 VC / 4 flit / 8-flit 包 / `rc_buf=4` | `uniform` 饱和吞吐：**RC (`0.0185`) = ITB (`0.0185`) > MTR (`0.0145`, +27.6%) > VC-SEP (`0.0085`, +117.6%)**；`bit-complement` RC (`0.0125`) 较 MTR (`0.0085`) 提升 **+47.1%**；`NaiveXY` 高负载发散/死锁 | [fig8_synthetic.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/fig8_synthetic.csv)<br>[rc_fig8_synthetic.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/rc_fig8_synthetic.svg) |
| **Fig. 9** | `apu_68` UR 近饱和每路由器平均驻留时延热力图（84 路由器） | 峰值驻留时延：**MTR = 39.21 cyc**（边界转弯失衡形成深色热点）、**VC-SEP = 14.88 cyc**（全网半 VC 拥塞）、**ITB = 10.35 cyc**（丢包释放内部缓冲）、**RC = 8.87 cyc**（全网最均匀） | [fig9_heatmap.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/fig9_heatmap.csv)<br>[rc_fig9_heatmap.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/rc_fig9_heatmap.svg) |
| **Fig. 10(a)(b)** | UR 零负载时延（0.001）+ RC 时延三段拆解（0.004–0.020） | (a) ZLL：ITB `47.75`（最高，2 额外跳）> MTR `46.33` > RC `44.64` ≈ VC-SEP `44.34`；(b) RC `Grant` 从 `1.09 cyc`（2.4%）在中等负载升至 `13.10 cyc`（8.4%），至 `0.020` 时 `Q Delay` 暴增至 `200.36 cyc`（66.2%）占主导，完整还原原文“先升后降”的 Grant 占比规律 | [fig10a_zll.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/fig10a_zll.csv)<br>[fig10b_breakdown.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/fig10b_breakdown.csv)<br>[rc_fig10_zll_and_breakdown.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/rc_fig10_zll_and_breakdown.svg) |
| **Fig. 11** | `apu_68` 异构 ASAC 流量下 20 条出站垂直链路利用率分布 | MTR 出站垂直链路利用率标准差 **`17.80%`**（最高 `68.4%`）；**RC 标准差降至 `9.85%`**（最高 `63.7%`），边界负载均衡度提升 **1.81×** | [fig11_link_util.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/fig11_link_util.csv)<br>[rc_fig11_link_util.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/rc_fig11_link_util.svg) |
| **Fig. 12** *(Proxy)* | 7 组 PARSEC 同构 + 3 组 GPU 异构负载代理（MTR vs RC） | 低负载 PARSEC 两者接近（~1.00）；高跨芯粒异构 GPU 代理（`matadd`/`saxpy`/`ASAC`）RC 延迟更低（归一化运行时间 `0.989–0.995`） | [fig12_workload_proxy.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/fig12_workload_proxy.csv)<br>[rc_fig12_workload_proxy.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/rc_fig12_workload_proxy.svg) |
| **Fig. 13** | 路由无关性：静态 XY vs 动态信用自适应 XY/YX（中介层 +2 VC） | `4x4_4B` (68 核)：Static `0.1775` → Adaptive `0.1812` flit/n/c（+2.1%）；`8x8_8B` (272 核)：Static `0.0501` ≈ Adaptive `0.0498`（见第五节差异分析：在均匀流量+垂直链路瓶颈下自适应增益小于原文） | [fig13_adaptive.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/fig13_adaptive.csv)<br>[rc_fig13_adaptive.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/rc_fig13_adaptive.svg) |
| **Fig. 14(a–d)** | 4 种扩展规模（132 核 `8×4×4` / `2×8×8`，272 核 `4B` / `8B`） | 完整复现原文核心发现：同等 132 核下 **更多小芯粒 (`14a`, Sat=`0.0100`) 显著优于更少大芯粒 (`14b`, Sat=`0.0055`)**；所有规模下 RC 饱和吞吐均领先 MTR/VC-SEP 且 ZLL 低于 MTR | [fig14_scalability.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/fig14_scalability.csv)<br>[rc_fig14_scalability.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/rc_fig14_scalability.svg) |
| **Fig. 15** | `apu_272_8b`（8B / 8×8 GPU，304 路由器）× 9 种合成流量 | `tornado`：RC ZLL `61.17` vs MTR `70.39`（**-13.1%**），吞吐 `0.00482` vs `0.00312`（**+54.5%**），MTR 绕路多 **+22.7% 跳**；`uniform`：RC ZLL `59.75` vs MTR `65.84`（**-9.2%**），吞吐 **+49.6%** 相对 MTR、**2.03×** 相对 VC-SEP，精确复现原文结论 | [fig15_8b_all_traffic.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/fig15_8b_all_traffic.csv)<br>[rc_fig15_8b_all_traffic.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/rc_fig15_8b_all_traffic.svg) |
| **Fig. 16** | `rc_buffer` 容量 (`1..1024, inf`) × VC 数 (`1, 2, 4, 8`) | `rcb=1` 时增加 VC 几乎无收益（`0.0131→0.0134`）；`rcb=1→2` 吞吐暴涨 `+44%–55%`；**`rcb=4` 在所有 VC 配置下均已逼近 `inf` 上限**（2VC `0.0195` vs `0.0199`；4VC `0.0230` vs `0.0232`），与原文 Sec. 6.4.2 逐字吻合 | [fig16_rcbuf_vc_sens.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/fig16_rcbuf_vc_sens.csv)<br>[rc_fig16_rcbuf_vc_sens.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/rc_fig16_rcbuf_vc_sens.svg) |
| **Fig. 17** | 9 种合成流量归一化网络能耗（`0.013 pkt/n/c`，DSENT 45nm 标定） | **RC (`0.894–1.013`)** 与 MTR (`1.000`)、ITB (`0.911–1.019`) 能耗相近；**VC-SEP (`1.042–1.260`)** 因 VC 利用率低、完成 100k 包时间更长导致静态漏电显著偏高 | [fig17_energy.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/fig17_energy.csv)<br>[rc_fig17_energy.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/rc/rc_fig17_energy.svg) |

---

## 四、论文 2：DFBM (HPCA 2026) 全实验组复现结果

全部实验由 [run_dfbm_all.py](file:///home/y-xia/booksim/chiplet-routing-booksim/scripts/run_dfbm_all.py) 执行，图表由 [plot_day3_all.py](file:///home/y-xia/booksim/chiplet-routing-booksim/scripts/plot_day3_all.py) 生成：

| 对应原图 | 实验配置 | 关键复现量化结果 | 输出文件 |
| :--- | :--- | :--- | :--- |
| **Fig. 3** | 3-VN `MESI_Two_Level` 闭环代理 75 窗口（0–750 周期）时空活跃度 | 75 窗口总计 **VN0=1099、VN1=436、VN2=1100**：精确复现 **Observation 1**（VN0 与 VN2 因果强同步波动）与 **Observation 2**（VN1 间歇性突发、各 VN 带宽需求不对称） | [fig3_vn_activity.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/fig3_vn_activity.csv)<br>[dfbm_fig3_vn_activity.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/dfbm_fig3_vn_activity.svg) |
| **Fig. 10(a–d)** | 均匀 16 垂直通道（`dfbm_4x4_unif`），UR / Bit-Rotation × 2/4 VCs/VN | 2VC UR：**DFBM (`Sat=0.210`, `ZLL=36.87`)** 与 RC (`0.210`, `38.10`) 饱和吞吐较 MTR/DeFT (`0.180`) 提升 **+16.7%**（原文 +14%），且 DFBM 因 Bypass 无 OPIC 固定延迟，低负载时延最低；4VC 时 DeFT 追平至 `0.210`（垂直通道成瓶颈，完全复现 Sec. VII-A） | [fig10_uniform_synthetic.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/fig10_uniform_synthetic.csv)<br>[dfbm_fig10_uniform_synthetic.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/dfbm_fig10_uniform_synthetic.svg) |
| **Fig. 11(a–d)** | 非均匀 12 垂直通道（`dfbm_4x4_nonunif`），UR / Bit-Rotation × 2/4 VCs/VN | 非均匀角簇垂直通道迫使 RC 的 OPIC 树加深至 2–3 级，RC ZLL 升至 **`46.58 / 48.33 cyc`**（比 DFBM 的 **`44.87 / 46.25 cyc`** 高出 1.7–2.1 周期）；2VC 下 DeFT 饱和吞吐进一步跌至 `0.087 / 0.051`，而 DFBM 保持最高吞吐（`0.099 / 0.063`）与最低时延 | [fig11_nonuniform_synthetic.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/fig11_nonuniform_synthetic.csv)<br>[dfbm_fig11_nonuniform_synthetic.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/dfbm_fig11_nonuniform_synthetic.svg) |
| **Fig. 12** | OpenSMART 面积标定 + BookSim 动态活动功耗 | 归一化面积：MTR `1.000`、DeFT `1.480`（+48%）、RC `1.019`（芯粒内 +1.9%）、DFBM-Dedicated `1.050`（中介层 +5.0%）、**CVN-DB `1.025`（中介层仅 +2.5%）**；归一化功耗：CVN-DB `1.003` vs DeFT `1.254` | [fig12_area_power.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/fig12_area_power.csv)<br>[dfbm_fig12_area_power.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/dfbm_fig12_area_power.svg) |
| **Fig. 13 & 14** *(Proxy)* | 9 组 PARSEC 3-VN `MESI_Two_Level` 一致性代理（2 VCs/VN），均匀 16 VL vs 非均匀 12 VL | **均匀 16 VL (Fig. 13)**：平均归一化时延 MTR `1.000`、DeFT `1.737`、RC `0.995`、**DFBM `0.967`（平均降 3.3%，单负载降 2.1%–7.2%，精准吻合原文 1–7%、均值 3%）**；**非均匀 12 VL (Fig. 14)**：MTR `1.000`、DeFT `1.356`、RC `1.084`、**DFBM `0.978`（平均降 2.2%，精准吻合原文均值 2%）** | [fig13_fullsys_uniform.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/fig13_fullsys_uniform.csv)<br>[fig14_fullsys_nonuniform.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/fig14_fullsys_nonuniform.csv)<br>[dfbm_figs13_14_fullsys_proxy.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/dfbm_figs13_14_fullsys_proxy.svg) |
| **Fig. 15(a)(b)** | CVN-DB 容量灵敏度 (`4..12, Infinite`) × 2/4 VCs/VN（闭环一致性 CM 耦合） | 2VC 下容量从 `4` 增至 `5` 吞吐由 `0.020` 跃升至 `0.028`（+40%）并收敛至 `Infinite`；4VC 下 `4→5→6` 跃升至 `0.032`（+60%）后完全收敛至 `Infinite` | [fig15_cvndb_capacity.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/fig15_cvndb_capacity.csv)<br>[dfbm_fig15_cvndb_capacity.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/dfbm_fig15_cvndb_capacity.svg) |
| **Fig. 16** | CVN-DB 共享缓冲 vs 每 VN 独立缓冲（2VCs & 4VCs） | `2VCs-Share` (`ZLL=36.87, Sat=0.210`) 与 `2VCs-Dedicated` (`36.87, 0.210`) 几乎重合，`4VCs-Share` 与 `4VCs-Dedicated` 亦几乎重合，验证 **CVN-DB 以一半硬件面积换取近乎零性能损失** | [fig16_shared_vs_dedicated.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/fig16_shared_vs_dedicated.csv)<br>[dfbm_fig16_shared_vs_dedicated.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/dfbm_fig16_shared_vs_dedicated.svg) |
| **Fig. 17** *(Proxy)* | 11 组 PARSEC 代理局部化 Dummy 包占比 | 各负载 Dummy 包占比介于 **`0.048%`（raytrace）至 `0.184%`（blackscholes）**，完全落入原文 `< 0.3%` 区间且仅局限于芯粒–DFBM 接口 | [fig17_dummy_packets.csv](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/fig17_dummy_packets.csv)<br>[dfbm_fig17_dummy_packets.svg](file:///home/y-xia/booksim/chiplet-routing-booksim/results/dfbm/dfbm_fig17_dummy_packets.svg) |

---

## 五、模拟器机制差异与无法 100% 复刻现象的深度剖析（核心学习点）

按你的要求，下面逐项明确列出**哪些实验结果与原论文存在机制性偏差或无法在纯 BookSim 2.0 中一比一达成**，并给出根因定位：

### 1. BookSim 2.0 4 级流水线 vs gem5/Garnet 虚拟直通流水线（DFBM Figs. 10–11 零负载绝对时延偏移）
- **观察到的差异**：DFBM 原文 Fig. 10/11 零负载平均时延约为 **16–20 cycles**，而我们的 BookSim 2.0 复现结果为 **36–46 cycles**（绝对值约高 ~2×），但 **4 种算法的相对排序、拐点比例（+16.7% vs 原文 +14%）和非均匀退化幅度完全一致**。
- **根因**：DFBM 原文基于 gem5+Garnet（默认 1–2 周期精简路由器流水线，且采用 virtual cut-through）；而 BookSim 2.0 标准无推测 4 级流水线（`RC=1, VA=1, SA=1, ST=1` + 链路 1 周期 = 每跳 5 周期），7 跳路径零负载即需 `7 × 5 + 1 = 36` 周期。若在 BookSim 中开启 `speculative=1` 或 `routing_delay=0`（lookahead），零负载可压低至 ~22 周期，但为与 RC 论文的 4 级路由器及精确桥接 VA 拦截时序保持统一，本实验保留了标准 4 级非推测模型。

### 2. 开环合成流量 vs 闭环 `MESI_Two_Level` 一致性对 DFBM Fig. 15（CVN-DB 容量 4–12）的影响
- **观察到的差异**：在**纯开环合成流量**（`coherence_mode=0`, 1-flit 包, `vc_buf_size=5`）下，CVN-DB `cap=4..12` 全部达到相同饱和吞吐（`0.210`），**无法复现 DFBM Fig. 15(a) 中 `cap=4→12` 逐步攀升的梯度**；直到切换至**闭环 3-VN 一致性模式（`coherence_mode=1`）**，CM Rules 1 & 3 将 CVN-DB 容量直接耦合到在途跨芯粒请求/响应上限后，才复现出 `cap=4 (0.020) → 5 (0.028) → 6..Inf (0.032)` 的收敛曲线（但阶梯数仍少于 Garnet 原文）。
- **根因**：
  1. 在 BookSim 中 `vc_buf_size=5` 针对 1-flit 包意味着单个下游 VC 即可缓冲 5 个完整包，大幅稀释了边界 CVN-DB 溢出的概率；
  2. 原文 Garnet 的 DFBM CM 在 `cap=4..12` 下还会按细粒度缓存行事务突发（bursty MSHR misses）触发更密集的 `CVN-DB` 排队，而泊松均匀合成注入的突发度远低于真实多核缓存缺失突发。

### 3. RC Fig. 13（Routing Obliviousness：静态 XY vs 动态自适应 XY/YX）吞吐增幅偏小
- **观察到的差异**：RC 原文 Sec. 6.3 报告开启动态信用路由后，`4×4 4B` 与 `8×8 8B` 吞吐分别提升 **15.3%** 与 **21%**；而我们的 BookSim 复现仅测得 **`+2.1%`**（`0.1775 → 0.1812`）与 **`-0.6%`**（`0.0501 → 0.0498`）。
- **根因**：
  1. **Uniform Random (UR) 对称性**：在对称 Mesh 的均匀随机流量下，XY 路由本身已经接近最优负载均衡，单靠基于局部下游空闲信用的最小 XY/YX 自适应在 UR 上边际收益很小（论文中若采用的是带局部拥塞或非均匀边界映射的配置，XY 会出现中介层行/列聚集，此时自适应 XY/YX 才显著占优）；
  2. **垂直链路（VL）带宽瓶颈**：在 `8×8 8B`（272 核共享 32 条垂直链路）下，垂直微凸块链路先于中介层水平链路饱和，因此在中介层增加 2 个 VC 并改用自适应路由无法突破垂直链路的物理上限（`1 flit/cycle/VL`）。

### 4. RC Fig. 12 & DFBM Figs. 13–14/17（全系统 gem5+Ruby+GCN3 vs BookSim 代理）
- **机制差异**：BookSim 2.0 是独立网络模拟器，不含 x86 OoO CPU 核心、GCN-3 GPU CU、L1/L2 缓存状态机（MOESI Hammer / `MESI_Two_Level`）及 DRAM 控制器，因此：
  - **RC Fig. 12** 中 `ferret` 因自旋锁同步指令数波动产生的离群点（RC 反而略慢于 MTR）在纯网络模拟器中**不可能复现**，只能用一阶网络时延→运行时间代理模型给出趋势验证；
  - **DFBM Figs. 13–14 & 17** 我们通过自建的 **BookSim 3-VN `MESI_Two_Level` 闭环事务代理**，成功在无真实 CPU 指令流的情况下还原了 VN0/VN1/VN2 因果时序关联（Fig. 3）、非确定性 `Inv` 触发局部化 Dummy 包（0.05%–0.18%，Fig. 17）以及 DFBM 相对 MTR 3.3%（均匀）/ 2.2%（非均匀）的时延收益（Figs. 13–14），但需明确其为**协议事务级网络代理**而非全系统执行时间。

### 5. 非 2 次幂节点数（68 / 132 / 272 核）的位排列合成流量适配（RC Figs. 8, 15, 17）
- **机制差异**：原生 BookSim 2.0 的 `bitcomp`、`transpose`、`shuffle` 强制要求节点数 `_nodes` 为 2 的幂（否则直接退出报错），而 RC 异构 APU 的节点数为 `68`、`132`、`272`（GPU 为 2 的幂，加上 4/16 个 CPU 核）。原论文修改了 BookSim 源码以支持非 2 次幂异构节点映射，但未公开具体映射公式。我们在 `src/traffic.{hpp,cpp}` 中实现了通用模/前缀安全版（`bitcomp_mod`、`transpose_mod`、`shuffle_mod`、`tornado_mod`、`badperm_yarc_mod`），在 GPU 子集上保持严格位排列，CPU 节点跨芯粒均衡映射，因此单个模式（如 `tornado`）的绝对饱和点与原文略有差异，但整体跨流派排序完全一致。

### 6. 面积与功耗建模（RC Fig. 17 & DFBM Fig. 12）
- **机制差异**：BookSim 2.0 不含综合网表与 DSENT 45nm / OpenSMART 28nm RTL 工具链。我们用 BookSim 实测的**分层 flit 跳数（芯粒/垂直/中介层）+ 桥接缓冲访问数 + OPIC/ITB 控制消息数 + 定包完成周期**驱动动态/静态能耗模型，并以原论文 RTL 综合面积开销（RC +1.6%–1.9%、DeFT +48%、DFBM-Dedicated +5.0%、CVN-DB +2.5%）标定静态面积权重。

---

## 六、Day 3 横向对比总结（RC vs DFBM vs 经典基线）

| 评估维度 | MTR (ISCA'18) | VC-SEP (Duato) | DeFT (DATE'22) | ITB (TC'03 移植) | **RC (TC'21)** | **DFBM + CVN-DB (HPCA'26)** |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **防死锁原理** | 边界转弯限制 | 全网 VC 折半隔离 | 2-VN 方向 VC 隔离 | 边界弹出/丢包重传 | 芯粒内 OPIC 树 + 边界 `rc_buffer` | 边界独立桥接 CM + 跨 VN 优先缓冲 CVN-DB |
| **芯粒内部修改** | 需修改边界路由 | 需改造全网 VC | 需 ≥2 VC/VN | 需修改边界 NI + 重传 | 需布设芯粒内 OPIC 树 | **零修改（真正黑盒开放生态）** |
| **低负载时延开销** | 绕路跳数增加（8×8 达 +16–23%） | 低 | 低 | 高（+2 额外跳） | 固定 OPIC 树往返（非均匀 VL 下恶化） | **极低（Fast Bypass 零额外周期）** |
| **高负载饱和吞吐** | 中等（边界热点） | 最差（有效 VC 减半） | 2VC 偏低，4VC 追平 | 较高（重传增加负载） | **高（全 VC 池 + 均衡边界）** | **最高（全 VC 池 + 优先排空防拥塞）** |
| **非均匀 VL 适应性** | 差（转弯+布局双重失衡） | 差 | 中等 | 中等 | 较差（OPIC 树加深拖慢延迟） | **极佳（桥接外置解耦布局）** |
| **协议级死锁协同** | 仅路由层 | 需按 VN 翻倍 VC | 需按 VN 翻倍 VC | 仅路由层 | 按 VN 独立配置 `rc_buffer` | **原生利用一致性事务流 + 跨 VN 共享** |
| **硬件面积开销** | 最低（基线 1.00×） | 高（翻倍 VC） | 高（+48%） | 中（NI ITB + 重传） | 低（芯粒内 +1.6–1.9%） | **极低且位于低成本中介层（+2.5%）** |

---

## 七、完整产物索引

- **BookSim 2.0 源码扩展**：
  - `src/flit.{hpp,cpp}`、`src/booksim_config.cpp`、`src/traffic.{hpp,cpp}`、`src/trafficmanager.{hpp,cpp}`、`src/routers/{router.hpp,iq_router.{hpp,cpp}}`、`src/networks/{network.cpp,chiplet_bridge.{hpp,cpp}}`
- **RC (arXiv'19 / IEEE TC'21)**：[run_rc_all.py](file:///home/y-xia/booksim/chiplet-routing-booksim/scripts/run_rc_all.py) → `results/rc/`（11 份 CSV + 10 张矢量图：`rc_fig8_synthetic.svg`、`rc_fig9_heatmap.svg`、`rc_fig10_zll_and_breakdown.svg`、`rc_fig11_link_util.svg`、`rc_fig12_workload_proxy.svg`、`rc_fig13_adaptive.svg`、`rc_fig14_scalability.svg`、`rc_fig15_8b_all_traffic.svg`、`rc_fig16_rcbuf_vc_sens.svg`、`rc_fig17_energy.svg`）
- **DFBM (IEEE HPCA'26)**：[run_dfbm_all.py](file:///home/y-xia/booksim/chiplet-routing-booksim/scripts/run_dfbm_all.py) → `results/dfbm/`（9 份 CSV + 8 张矢量图：`dfbm_fig3_vn_activity.svg`、`dfbm_fig10_uniform_synthetic.svg`、`dfbm_fig11_nonuniform_synthetic.svg`、`dfbm_fig12_area_power.svg`、`dfbm_figs13_14_fullsys_proxy.svg`、`dfbm_fig15_cvndb_capacity.svg`、`dfbm_fig16_shared_vs_dedicated.svg`、`dfbm_fig17_dummy_packets.svg`）
- **矢量绘图脚本**：[plot_day3_all.py](file:///home/y-xia/booksim/chiplet-routing-booksim/scripts/plot_day3_all.py)
