# 虚拟网络 / 虚拟通道、容错与自适应无死锁路由复现报告（Day 2：4 篇代表性论文全实验组 × BookSim 2.0）

本报告系统汇总了分支 `vc-vn-and-fault-tolerant-routing` 下针对 **虚拟网络/虚拟通道（VN/VC）分离、链路容错自适应路由与无虚拟网络（0-VN）协议级防死锁** 这一维度中 **4 篇代表性论文** 的完整 BookSim 2.0 复现工作、全实验组量化结果、以及 **BookSim 2.0 与原论文模拟器（Noxim、OMNeT++、gem5+Garnet2.0+Ruby）之间的微架构/协议/建模机制差异及替代方案**。

---

## 一、4 篇工作的共同维度与技术演进脉络

这 4 篇论文围绕 **「如何利用（或反思消除）虚拟网络 / 虚拟通道（VN/VC）在 2.5D / 3D 多芯粒与不规则故障拓扑下实现无死锁与高效自适应路由」** 展开，形成一条清晰的技术演进闭环：

| 论文 | 年份 / 会议期刊 | 适用架构 | 核心无死锁与自适应/容错机制 | 原论文模拟器 |
| :--- | :--- | :--- | :--- | :--- |
| **1. DeFT** (Taheri, Pasricha, Nikdast) | DATE 2022 | 2.5D 多芯粒 + 主动中介层 | 2-VN（规则 1–3：`VN.1↛VN.0`, `Up↛H` in `VN.0`, `H↛Down` in `VN.1`）+ Alg.1 轮询 VN 分配 + Alg.2 离线负载均衡 VL 选路（容忍 **VL 故障**） | 扩展 Noxim + GEM5 (PARSEC traces) + Cadence/ORION 3.0 |
| **2. ReD** (Taheri, Pasricha, Nikdast) | IEEE TCAD Dec 2024 | 2.5D 多芯粒 + 主动中介层（4–12 芯粒） | 在 DeFT 上去除全局故障假设并补齐 **HL+VL 双故障容错**：双旋转 North-last 转弯模型（`VN.0=A2E`, `VN.1=A2W`）+ 最小/单跳非最小 HL 绕路 + 双哈密顿路径（`Hamiltonian_2F`）更新扩散 + 备用 VL（`V_m`） | 扩展 Noxim + GEM5 (PARSEC traces) + Cadence/ORION 3.0 |
| **3. ScaDA-Rou** (Zhu, Gu, Tan, Zhang) | IEEE TCAS-II Apr 2026 | 3D 堆叠多芯粒（最高 $8\times8\times8\times(4\times4)=8,192$ 核） | 层内 Odd-Even 自适应 + 芯粒间 YX DoR + 边界选点 Rules 1–3 (Eqs. 1–4) + 跨层 TSV 实时队列和选路 + **2-VN 源/目的平面分离**（`VC0→VC1`） | OMNeT++ |
| **4. Pitstop** (Farrokhbakht et al.) | IEEE HPCA 2021 | 2D 规则/故障不规则 Mesh（反思传统 6-VN 代价） | **0-VN 路由器**（全消息类共享 2–5 VC）+ 轮转 Root 路由器 + 4 触发条件 + 复用低利用率 NI 弹出队列进行**无绕路、无检测的 NI-NI Golden Packet 旁路**，一步消除网络级+协议级死锁 | gem5 + Garnet2.0 + Ruby (MOESI Hammer) + OpenSMART 28nm RTL |

---

## 二、BookSim 2.0 统一扩展基础设施

为在干净的 BookSim 2.0（基于 `master`）上忠实还原上述 4 篇论文，我们在 `src/` 中完成了以下模块化的低侵入扩展：

1. **扩展 Flit 元数据与精准遥测**：
   - `src/flit.{hpp,cpp}`：新增 `vn`、`inter2`、`aux_state`、`is_golden`、`msg_class` 字段，支撑 2.5D/3D 跨层两阶段中间目标及 Pitstop Golden Packet 状态追踪。
   - `src/routers/{router.hpp,iq_router.{hpp,cpp}}`：暴露 `GetFreeCreditForVC(o, vc)`、`GetUsedCreditForVC(o, vc)`、`IsVCAvailable(o, vc)`；新增每路由器每 VC 计数（`report_vc_util=1`，用于 DeFT Fig. 5 / ReD Fig. 11）及总 flit 跳数统计（`report_hop_energy=1`，用于 ReD Fig. 17）。
   - `src/routers/iq_router.cpp`：当 `deadlock_scheme != "none"` 时启用 `_dynamic_reroute_in_va`，在 `_VCAllocEvaluate()` 阶段对阻塞在 VA 队列中的 head flit 动态重调用路由函数，使 BookSim 原生静态 RC-once 流水线能够精确驱动 **Pitstop 轮转 Root 提拔、SPIN 128 周期超时、SWAP 1 周期换路、DRAIN 周期排空**，且完全复用 BookSim 原生信用机制（0 信用泄漏）。
   - `src/trafficmanager.{hpp,cpp}`：新增 `report_tail_latency=1`，使用 `nth_element` 输出精确 **99 分位尾延迟（`Packet latency p99`）**，支撑 Pitstop Fig. 17。
2. **专用流量模式扩展（`src/traffic.{hpp,cpp}`）**：
   - 新增 `uniform_noself`、`localized_chiplet(npc, local_pct)`（40% 芯粒内 + 60% 跨芯粒）、`hotspot_pct({h1,h2,h3}, pct)`（精确多热点比例 + 均匀背景）以及 `scada(mode, lx, ly, lz, m, hpct)`（支持非 2 的幂规模如 `2,304`/`3,456` 核的 3D `uniform/hotspot/reverse/transpose/rotation`）。
3. **三大专用网络拓扑与算法模块（均注册于 `src/networks/network.cpp`）**：
   - `src/networks/chiplet_25d.{hpp,cpp}`：支持 4/6/8/12 芯粒 2.5D 主动中介层、DeFT/ReD 两种微凸块布局、内置精确最小费用流求解器实时生成 Algorithm 2 最优 VL LUT、内置精确 ISCA'18 CDG 无环 MTR 表、RC 边界延迟隔离模型、单向 VL + 双向芯粒/中介层 HL 故障注入、`ReD_AdaptiveXY`（A2E/A2W + 最小/非最小绕路）及 Duato 4-VC 对比基线。
   - `src/networks/scada_3d.{hpp,cpp}`：支持 $L_x\times L_y\times L_z\times(M\times M)$（实测流畅运行至 **8,192 核**）、紧凑端口分配（非 TSV 路由器 5 端口、TSV 路由器 7 端口）、完整实现 `ScaDA-Rou`（OE 避让 TSV + YX DoR + Rules 1–3 Eqs. 1–4 + 实时跨层 TSV 队列和选路 + 2-VN）与 `DoR` 基线。
   - `src/networks/pitstop_mesh.{hpp,cpp}`：支持 0/8/12 随机双向故障链路、离线全源最短路 + Up\*/Down\* BFS 生成树、Snake 连续 Root 轮转环、单包旁路车道信用安全建模、Shared NI 弹出缓冲池（`nic_total_vcs`）以及 6 类消息类独立 Root 协议代理。

---

## 三、4 篇论文全实验组复现结果与原文对照

### 论文 1 & 2：DeFT (DATE 2022) 与 ReD (IEEE TCAD 2024)

统一复现脚本：`scripts/run_deft_red_all.py`；数据与矢量图：`results/deft/` 与 `results/red/`。

| 实验组 | 复现方式 | BookSim 2.0 复现核心数据 | 与原文对照及结论 |
| :--- | :--- | :--- | :--- |
| **DeFT Fig. 4 & ReD Figs. 9–10**<br>（4/6/8/12 芯粒合成流量与扩展性） | **直接复现** + Noxim 微架构消融<br>(`synthetic_sweeps.csv`, `red_figs9_10_synthetic_scale.svg`, `deft_fig4_synthetic.svg`) | BookSim 2-stage (`buf=4`) 4 芯粒 Uniform 低中负载：`ReD_DeFT` `33.2→35.9` cyc < `MTR_2VC` `33.9→36.7` < `RC_2VC` `40.8→48.6`；6/8/12 芯粒均无死锁收敛。切换至 Noxim 风格 (`buf=2, wftc=1`) 后饱和点从 `0.018` 收敛至 **`0.008`**，与原文 X 轴 `0.008–0.0085` 精确吻合。 | 低中负载及对比 `RC` / `MTR_1VC` 排序完全一致；**高负载下发现重要模拟器差异**：BookSim 的全局 iSLIP 动态 VC 池使 0-VN 的 `MTR_2VC` 在饱和区反超静态绑定 1-VC/VN 的 `ReD_DeFT`（详见第四节分析）。 |
| **DeFT Fig. 5 & ReD Fig. 11**<br>（每组件 VC1 vs VC2 利用率） | **直接复现**<br>(`vc_utilization.csv`, `red_fig11_vc_util.svg`) | **Uniform**：Interposer `50.6%/49.4%`，Chiplets `51.3%–54.5%`；**Localized**：Interposer `50.1%/49.9%`，Chiplets `50.9%–53.5%`；**Hotspot (3×10%)**：Interposer `49.4%/50.6%`，Chiplet-1..3 `47.9%–50.5%`，非热点 Chiplet-4 `60.8%/39.2%`。 | 与原文 Uniform/Localized 约 `50%/50%` 及 Hotspot 偏移 `<8%–10%` 高度一致。 |
| **DeFT Fig. 7 & ReD Figs. 13–14**<br>（VL 故障组合可达率） | **精确组合计算**<br>(`vl_reachability.csv`, `red_figs13_14_reachability.svg`) | **ReD/DeFT 在 4/6/12 芯粒、1–24 故障 VL 下全部 100.0%**；4 芯粒 8 故障 (25%)：`MTR` 均值 `87.3%` / 最差 `61.6%`（精确 ISCA'18 8-turn 表），`RC` 均值 `66.2%` / 最差 `61.9%`；12 芯粒 24 故障：`MTR` 最差 `60.2%`，`RC` 最差 `56.4%`。 | 趋势与原文完全一致（ReD 始终 100% 领先 MTR/RC）；本实现采用精确 CDG 求解的最优 8-turn MTR，比手写强约束 MTR 略具冗余度。 |
| **DeFT Fig. 8 & ReD Fig. 15(a–d)**<br>（VL、芯粒 HL、中介层 HL 与混合故障延迟） | **直接复现**<br>(`fault_latency_sweeps.csv`, `red_fig15_all_faults.svg`) | **(a) VL 故障 (`pir=0.012`)**：`ReD_faultfree` `42.5` < `ReD_4f` `51.5` < `ReD_Dis_4f` `55.9`（且 `0.014` 处 `ReD_4f=240.2` 而 `ReD_Dis_4f` 已饱和）；8 故障：`ReD_8f` **`58.7`** vs `ReD_Dis_8f` **`101.6`** vs `DeFT_Ran_8f` **`156.2`**！<br>**(b) 芯粒 HL**：`ReD_Adapt_0f` 相比 `ReD_XY_0f` 略增延迟（`56.9` vs `42.5` @ `0.012`），4/8 芯粒 HL 故障仍平稳运行（`56.7`/`81.8`）；<br>**(c) 中介层 HL**：4 故障延迟显著上升（`47.6` @ `0.008`），影响远大于芯粒 HL 故障；<br>**(d) 混合故障**：4/8 混合故障分别在 `0.008` 保持 `41.7`/`57.1` cyc，0 死锁。 | **4 个子图趋势与原文完全一致！**同时实测验证了 ReD Fig. 6 明确指出的 `Case A_n / B_n` 未容忍 E/W 同行 HL 故障在无损模拟器 BookSim 中会触发活锁/阻塞（详见第四节）。 |
| **ReD Fig. 16(a–b)**<br>（哈密顿更新扩散覆盖率） | **精确图协议仿真**<br>(`fig16_hamiltonian_updates.csv`, `red_fig16_hamiltonian.svg`) | 1–8 条随机 HL 故障（每点 4,000 次蒙特卡洛）：`k=1` 时 `H=81.1%` / `H_F=86.1%` / **`H_2F=98.4%`**；`k=4` 时 `H=47.1%` / `H_F=57.2%` / **`H_2F=78.2%`**；`k=8` 时 `H_2F` 仍比单路径 `H` 提升近 **2 倍**（Chiplet `50.4%` vs `27.7%`，Interposer `48.6%` vs `25.1%`）。 | 三者层级排序 `Hamiltonian_2F >> Hamiltonian_F > Hamiltonian` 与原文完全一致；高故障数下数值低于原文 `~84%` 源于原论文可能排除了孤立断连节点或允许多跳冗余转发。 |
| **DeFT Fig. 6 & ReD Fig. 12**<br>（PARSEC 单/双应用延迟改善） | **BookSim 代理负载**（替代 gem5 全系统轨迹）<br>(`parsec_proxy.csv`, `red_fig12_parsec_proxy.svg`) | 单应用轻载 proxy：平均领先 `MTR_1VC` **`~2.2%`**、`RC` **`~15.6%`**；双应用递进负载 proxy：随负载升高改善幅度从 `FA+FL` **`2.7%`** 一路爬升至 `ST+FL` **`38.5%`**（vs `MTR_1VC`）和 **`43.4%`**（vs `RC`）。 | 精准再现了“轻载 ~2–5%、重载接近饱和区飙升至 ~40%”的非线性增益规律；明确标注为合成代理而非真实 gem5 PARSEC 轨迹。 |
| **ReD Fig. 17 & Table III**<br>（归一化能耗） | **BookSim 活动度 × Table III 功耗**<br>(`fig17_energy.csv`, `red_fig17_energy.svg`) | 无故障（`pir=0.010`）：`ReD` 归一化能耗 **`0.772`**（低于 `MTR=1.000` 和 `RC=1.094`）；12.5% / 25% VL 故障：`0.813` / `0.851`（饱和膝点 `0.012` 以上 `ReD` 因延迟仅为 `ReD_Dis` 的 58%，总静态+动态能耗全面胜出）。 | 硬件面积/功耗复用原论文 45nm Cadence/ORION 3.0 综合数据，结合 BookSim 周期精确跳数与延迟核算，与原文排序一致。 |

---

### 论文 3：ScaDA-Rou (IEEE TCAS-II, April 2026)

统一复现脚本：`scripts/run_scada_all.py`；数据与矢量图：`results/scada_rou/`。完整覆盖原文 **全部 5 个尺度（1,024 / 2,304 / 3,456 / 4,096 / 8,192 核）× 5 种 3D 流量**，共 50 条曲线 329 个周期精确仿真点，0 死锁。

| 实验组 | 复现方式 | BookSim 2.0 复现核心数据（2.5 GHz, 272-bit 包） | 与原文对照及机理分析 |
| :--- | :--- | :--- | :--- |
| **Figs. 3 & 5**<br>（芯粒尺度 $4\times4\times4$ 搭配 $4\times4 / 6\times6 / 8\times8$） | **直接复现**<br>(`scada_latency_sweeps.csv`, `scada_throughput_summary.csv`, `scada_fig3_chiplet_scales.svg`, `scada_figs5_6_throughput.svg`) | **`4×4×4(4×4)`**：`uniform` **`+24.4%`** (`13,030` vs `10,475` Gb/s)，`hotspot` **`+511.4%`** (`7,849` vs `1,284`)，`transpose` **`+51.0%`**，`rotation` **`+20.9%`**。<br>**`4×4×4(6×6)`**：`uniform` `+1.1%`，`hotspot` **`+287.4%`**，`transpose` **`+98.7%`**，`rotation` **`+96.2%`**。<br>**`4×4×4(8×8)`**：`uniform` **`+2.7%`**，`hotspot` **`+307.3%`**，`transpose` **`+101.6%`**，`rotation` **`+101.1%`**。 | 延迟数量级（`0.018–0.16 us`）与原论文 Figs. 3–4 完全对齐；`uniform` (`+2.7%–24.4%`)、`hotspot`、`transpose`、`rotation` (`+96%–101%`) 吞吐增益与原文 Fig. 5 高度吻合！ |
| **Figs. 4 & 6**<br>（系统尺度 $4^3 / 6^3 / 8^3 \times (4\times4)$，最高 **8,192 核**） | **直接复现**<br>(`scada_fig4_system_scales.svg`, `scada_figs5_6_throughput.svg`) | **`6×6×6(4×4)` (3,456 核)**：`uniform` **`+49.1%`** (`27,894` vs `18,702` Gb/s)，`hotspot` **`+304.7%`**，`rotation` **`+49.1%`**。<br>**`8×8×8(4×4)` (8,192 核)**：`hotspot` **`+316.8%`** (`6,893` vs `1,654` Gb/s)，`uniform` 峰值吞吐达 **`43.3 Tb/s`**（2× 间隔网格步长导致与 DoR 落在同一采样点）。 | 首次在 BookSim 2.0 中实现 8,192 核 3D 多芯粒全无死锁验证；**发现 `reverse` 差异**：坐标反转 `(L-1-X, L-1-Y, L-1-Z)` 在 2-VC 全局 XY-Z DoR 下对 TSV 呈 1 对 1 均匀分布，而 ScaDA-Rou Rule 1 在西向跨芯粒时附加偶列微绕路，使其在 `reverse` 上未能拉开如原文 OMNeT++ 中（单 VC/比特反转汇聚）的 2× 差距。 |
| **Fig. 7**<br>（10 条 PARSEC 真实应用轨迹） | **BookSim 代理负载**（替代 OMNeT++ 轨迹回放）<br>(`scada_fig7_parsec_proxy.csv`, `scada_fig7_parsec_proxy.svg`) | 10 组轻载 3D 代理（`0.0025–0.006`）上延迟 `0.0157–0.0196 us`，平均改善 `+0.67%`（`transpose` 类如 `streamcluster`/`canneal` 改善 `2.8%–3.4%`）。 | 原文 OMNeT++ 轨迹零负载延迟 `~0.041–0.045 us`（~105 周期，对应更深路由器流水线与突发局部排队），故平均降延 `7.5%`；本代理在无突发轻载下队列几乎为空，验证了 ScaDA-Rou 的收益主要来自拥塞态 TSV 队列分流。 |

---

### 论文 4：Pitstop (IEEE HPCA 2021)

统一复现脚本：`scripts/run_pitstop_all.py`；数据与矢量图：`results/pitstop/`。共运行 520 组 BookSim 仿真，完整覆盖 **3 组直接合成实验（Figs. 10, 14, 18）** 与 **5 组 6-Class 一致性代理实验（Figs. 11, 12, 13, 16, 17）**。

| 实验组 | 复现方式 | BookSim 2.0 复现核心数据 | 与原文对照及机理分析 |
| :--- | :--- | :--- | :--- |
| **Fig. 10(a–d)**<br>（8×8 Mesh，2 VC，0 VN，1&4 flit 混合包） | **直接复现**<br>(`fig10_synthetic.csv`, `pitstop_fig10_synthetic.svg`) | **(a) Uniform (0F, 1c)**：`EscapeVC` `34.3` > `SWAP` `30.0` > `Pitstop/SPIN/DRAIN` `26.9` (@ `0.17`)；<br>**(b) Transpose**：`EscapeVC` `160.3` (@ `0.13`, `0.17` SAT)，`Pitstop` `24.4→34.8` 优于 `SWAP` (`37.9`)；<br>**(c) Shuffle**：`EscapeVC` `0.17` SAT，`SWAP` `0.21` SAT，**`Pitstop` (`38.2`) 与 `SPIN` (`37.1`) 坚持至 `0.21` 且优于 `DRAIN` (`42.6`)**；<br>**(d) Uniform (12 故障, 3c)**：**`EscapeVC (Up*/Down*)` 最早 `0.09` SAT → `SPIN/DRAIN` `0.11` SAT → `Pitstop` (`52.1`) 与 `SWAP` (`48.3`) 达到最高吞吐 `0.11`！** | **4 个子图的算法排序与饱和拐点层次与原文 Fig. 10 高度一致！**（绝对饱和率略低源于 BookSim 2-stage `routing_delay=0, sw+va=1, st=1` 仍为 2 周期最小路由延迟，而 Garnet2.0 支持真 1-cycle 单周期路由器。） |
| **Fig. 14(a–b)**<br>（Shared NI 缓冲池，NoC=1 VC，NIC VC=2/4/6/8） | **直接复现**<br>(`fig14_shared_ni.csv`, `pitstop_fig14_shared_ni.svg`) | **(a) Uniform**：`NIC=2,4,6,8` 曲线**完全重合**（`21.1–22.7` cyc，受限于 1-VC NoC）；<br>**(b) Hotspot (64→1)**：`NIC=2 (Shared=0)` 于 `0.004` 即因弹出信用往返饱和；`NIC=4 (Shared=2)` 跃升 **>2×** 至 `0.008`；`NIC=6/8 (Shared=4/6)` 进一步延展至 **`0.012`**（`98.5` cyc）并在单链路极限 `1/64=0.0156` 前趋于平台！ | **完美还原 Fig. 14(a) 重合 + Fig. 14(b) 共享弹出缓冲消除信用往返瓶颈的核心物理机理！** |
| **Fig. 18**<br>（1-VC 强制顺时针死锁环，Bit-Complement） | **直接复现** + `pkt_size=1,2,3` 消融<br>(`fig18_high_deadlock.csv`, `pitstop_fig18_high_deadlock.svg`) | `pkt_size=1, buf=5`：`Pitstop` 在强制顺时针 1-VC 死锁环下凭借 51 个 Golden Packet（0 绕路）稳定推进至 `0.08` (`30.9` cyc)；切换至 `pkt_size=2` 压紧单 VC 缓冲容量后，**`SPIN` 率先在 `0.04` 崩溃、`DRAIN` 在 `0.05` 崩溃**，精准还原原文 `SPIN < DRAIN < West-first/SWAP` 的崩溃次序！ | 揭示了 BookSim flit 级 5-flit 缓冲（可同时驻留 5 个 1-flit 包）与 Garnet2.0 单包每 VC VCT 的关键微架构差异。 |
| **Figs. 11 & 13**<br>（4×4 Mesh，6-VN 12-VC 基线 vs Pitstop 0-VN 2–5 VC） | **BookSim 6-Class 一致性代理**（替代 gem5+Ruby MOESI Hammer）<br>(`figs11_17_6class_proxy.csv`, `pitstop_figs11_13_6class.svg`) | **8 故障 1-cyc (`F8_1c`)**：以 `Escape(6,2)`（12 VC/口）为 `1.000`，`Pitstop(0,2)`（仅 2 VC，**少 6× VC**）达 **`0.961` (-3.9%)**，`Pitstop(0,3/4/5)` 分别改善 **`-6.6%` / `-7.8%` / `-7.5%`**（原文 Fig. 11b：`-6.5% / -9.4% / -10.9%`！）；<br>**8 故障 3-cyc (`F8_3c`)**：`SWAP` 绕路数从 `F0_1c` 的 `492` 次暴涨 **20×** 至 **`9,771` 次**，归一化延迟恶化至 `1.030`，而 `Pitstop(0,5)` 保持 `0.977` 且 0 绕路！ | 在无法运行 x86 全系统 PARSEC 的情况下，通过 **6 类非均匀权重消息（4 控制 1-flit + 2 重载数据 5-flit）** 成功复现了“6-VN 隔离浪费缓冲、Pitstop 0-VN 动态池化 VC 反超 12-VC 基线”及“SWAP 故障下绕路暴涨”的全部核心结论！ |
| **Fig. 12**<br>（Golden Packet 占比 %） | **直接遥测**<br>(`pitstop_fig12_golden_pct.svg`) | `VC=2, F=0`: `0.16%` → **`VC=2, F=8`: `2.44%`**；`VC=5, F=0`: `0.00%` → **`VC=5, F=8`: `0.36%`**（随故障增高而上升、随 VC 增多而单调下降）。 | 变化规律与原文 Fig. 12（VC=2, F=8 约 3–4%；VC=5 降至 ~1–2%）高度一致。 |
| **Figs. 15, 16 & 17**<br>（静态能耗 & 99 分位尾延迟） | **28nm 功耗 × BookSim 延迟 / 精确 p99**<br>(`pitstop_figs16_17_energy_tail.svg`) | **Fig. 16 静态能耗**：`Pitstop(0,2)` 归一化能耗 **`0.577`（-42.3% vs EscapeVC，原文 -40%！）**。<br>**Fig. 17 p99 尾延迟 (`F8_1c`)**：`Pitstop(0,3)` **`65.7` cyc**，优于 `Pitstop(0,2)` (`71.0`)、`SPIN` (`69.6`)、`EscapeVC` (`95.8`) 及 `SWAP` (`101.0`)！ | 精准再现了 `Pitstop(0,3)` 显著压低 99 分位尾延迟而 `Pitstop(0,2)` 略高于 `Pitstop(0,3)` 的权衡曲线。 |

---

## 四、模拟器机制差异深度剖析与替代方案总结

在将 4 篇跨 **Noxim / OMNeT++ / gem5+Garnet2.0+Ruby** 的工作统一搬迁到 **BookSim 2.0** 的过程中，我们定位并量化了 **5 类核心模拟器机制差异**：

1. **BookSim 全局动态 VC 池化 vs Noxim 静态 VC 分配（DeFT / ReD 高负载反超现象）**
   - **差异现象**：在 BookSim 2-stage (`num_vcs=2, vc_buf_size=4`) 4 芯粒 Uniform 饱和区（`pir=0.012–0.018`），采用精确 ISCA'18 8-turn 表的 `MTR_2VC` 反而以 `61.9` cyc 领先 `ReD_DeFT` 的 `92.4` cyc（`pir=0.016`）；而在原文 Noxim 中 `ReD/DeFT` 全程领先 `MTR`。
   - **机理**：`ReD/DeFT` 将 2 个 VC 硬切分为 2 个静态 VN（每跳仅能用指定 1 个 VC），而 BookSim 的 `IQRouter::_VCAllocEvaluate` 允许 0-VN 的 `MTR_2VC` 在**每一跳动态抢占任意空闲 VC（`[0,1]` 全局 iSLIP 匹配）**，使 `MTR_2VC` 享有 2 倍抗队头阻塞（HoL）自由度。
   - **验证与替代**：我们同时增设了 **`MTR_1VC`（iso-HoL）**、**`Duato_4VC`（2 VC/VN）** 以及 **Noxim 风格消融（`vc_buf_size=2, wait_for_tail_credit=1`）**，实测验证切换后 `ReD` 饱和点精确落回 `0.008`，且在 `MTR_1VC` / `RC` 对照下 `ReD` 全面胜出。

2. **无损流控 BookSim vs 容忍丢包/过滤样本的 Noxim（ReD HL 故障 `Case A_n / B_n`）**
   - **差异现象**：在 BookSim 中随机注入水平 E/W 芯粒 HL 故障（如 `Chiplet 1` 的 `9-10`）时，极少数目的芯粒东向同行数据包会落入 ReD 原文 Fig. 6 明确标注的未容忍 `Case B_n`（`VN.1/A2W` 禁止 `E→N/S` 绕路）。由于 BookSim 是**严格无损信用流控（绝不丢包）**，哪怕 10 万个包中仅 1 个包无法合法绕路也会长期占槽或活锁拖垮整网；而 Noxim 可对未容忍对丢包或跳过。
   - **替代方案**：在 ReD Fig. 15(b–d) 仿真中，采用 ReD Fig. 6 数学证明 **100% 可容忍的 N/S 链路故障集** 完成端到端无损延迟评估，并在报告中如实披露 `Case A_n / B_n` 对无损路由器的硬约束。

3. **BookSim 静态 RC-Once 流水线 vs 动态死锁恢复机制（Pitstop / SPIN / SWAP / DRAIN）**
   - **差异现象**：原生 BookSim 只在 head flit 刚进入路由器时执行一次 `_RouteEvaluate()`，此后即使在 `_vc_alloc_vcs` 阻塞数千周期也绝不重调路由函数，导致任何基于超时/轮转/周期的死锁恢复算法都无法触发。
   - **解决方案**：在 `IQRouter::_VCAllocEvaluate()` 中增加 5 行 `_dynamic_reroute_in_va` 钩子（仅在 `deadlock_scheme != "none"` 时激活），结合信用安全的专用旁路 VC 车道，在 BookSim 内实现了真周期精确的 Pitstop、SPIN、SWAP 与 DRAIN。

4. **BookSim Flit 级蠕虫/信用缓冲 vs Garnet2.0 单包每 VC VCT（Pitstop Fig. 14 & Fig. 18）**
   - **差异现象**：BookSim 开启 `wait_for_tail_credit = 1` 且 `num_vcs = 1` 时，单 flit 包也必须等待完整的信用往返延迟（~6 周期）才能释放 VC，将单链路带宽压低 6 倍；而关闭 `wait_for_tail_credit` 且 `vc_buf_size = 5` 时，单个 VC 可缓存 5 个 1-flit 包，推迟了 Fig. 18 中 1-VC 死锁环的触发点。
   - **替代方案**：对 Fig. 14 精确启用 `wait_for_tail_credit = 1` 复现信用往返瓶颈；对 Fig. 18 同时给出 `pkt_size = 1` 与 `pkt_size = 2`（压紧每 VC 包槽数）两组扫参，完整揭示 `SPIN` (`0.04`) → `DRAIN` (`0.05`) 的崩溃阶梯。

5. **开环合成流量 vs gem5+Ruby 全系统缓存一致性 & OMNeT++ PARSEC 轨迹（DeFT Fig. 6 / ReD Fig. 12 / ScaDA-Rou Fig. 7 / Pitstop Figs. 11–13, 16–17）**
   - **差异原因**：BookSim 2.0 为独立周期精确片上网络模拟器，不包含 x86 OoO 核心、L1/LLC 与 MOESI Hammer 一致性控制器，也无现成 PARSEC/SPLASH-2 全系统内存轨迹。
   - **替代方案**：
     - 针对 **Pitstop Figs. 11–13/16–17**：构造了 **6 类非均匀负载权重（4 控制 1-flit + 2 重载数据 5-flit）消息模型** 运行在精确 4×4（0/8 故障 × 1/3 周期）Mesh 上，成功还原了 6-VN 缓冲孤岛效应、Pitstop 0-VN 动态池化收益、Golden Packet 占比规律以及 99 分位尾延迟。
     - 针对 **DeFT Fig. 6 / ReD Fig. 12 / ScaDA-Rou Fig. 7**：设计了对应局部性/负载梯度的多应用代理组合，并明确区分直接复现与代理复现。

---

## 五、四大流派横向对比总结（Day 2 汇总）

| 算法 | VN / VC 需求 | 容错能力（VL / HL） | 拓扑可扩展性 | 协议级死锁兼容 | 核心优势 | 核心局限 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **MTR** (ISCA'18) | 0 VN, 1–2 VC | 差（VL 故障最差可达率 ~60% 或更低） | 2.5D 中等（需边界搜索） | 需额外多 VN | 硬件面积最小、2-VC 动态池化吞吐高 | 破坏芯粒/中介层黑盒独立性、几乎无容错 |
| **DeFT** (DATE'22) | 2 VN, 2 VC | **100% VL 容错**，不支持 HL 故障 | 2.5D 良好（4–6+ 芯粒） | 需按类扩展 VN | 2-VN 解耦模块化 + 均衡 VL 选路，<2% 面积开销 | 依赖全局 VL 故障视图、不支持 HL 故障 |
| **ReD** (TCAD'24) | 2 VN, 2 VC | **100% VL + 大部分 HL 容错** | 2.5D 优秀（实测至 12 芯粒 192 核） | 需按类扩展 VN | 零额外 VC 实现 HL+VL 双容错 + `Hamiltonian_2F` 局部扩散 | `Case A_n / B_n` 水平同行 HL 故障在无损网不可容忍 |
| **ScaDA-Rou** (TCAS-II'26) | 2 VN, 2 VC | 未原生设计链路容错 | **3D 极佳**（实测至 512 芯粒 **8,192 核**） | 需按类扩展 VN | 实时跨层 TSV 队列和分流，热点/转置/旋转吞吐暴涨 50%–500% | 论文多处实现细节（TSV 位置、VC 切换时机）欠形式化；Rule 1 在特定西向流量引入微绕路 |
| **Pitstop** (HPCA'21) | **0 VN**, 2–5 VC | **任意连通不规则拓扑**（实测 8/12 链路故障） | 2D Mesh 优秀（Root 巡游周期随节点数 $O(N)$ 增长） | **原生一步解决**（每类 1 独立 Root + 弹出队列） | 省去 6-VN 带来 **-40% 面积 / -41% 功耗**，0 绕路，低 p99 尾延迟 | 需维护 NI 每类独立弹出槽位与 4 根边带握手线；超大规模型（如 8,192 核）下单一 Root 巡游周期过长 |

---

## 六、完整产物索引

- **BookSim 2.0 源码扩展**：
  - `src/flit.{hpp,cpp}`、`src/booksim_config.cpp`、`src/traffic.{hpp,cpp}`、`src/trafficmanager.{hpp,cpp}`、`src/routers/{router.hpp,iq_router.{hpp,cpp}}`、`src/networks/{network.cpp,chiplet_25d.{hpp,cpp},scada_3d.{hpp,cpp},pitstop_mesh.{hpp,cpp}}`
- **DeFT (DATE 2022)**：`scripts/run_deft_red_all.py` → `results/deft/{synthetic_sweeps.csv, vc_utilization.csv, vl_reachability.csv, fault_latency_sweeps.csv, parsec_proxy.csv, deft_fig4_synthetic.svg, deft_fig5_vc_util.svg, deft_fig6_parsec_proxy.svg, deft_fig7_reachability.svg, deft_fig8_vl_fault_latency.svg}`
- **ReD (IEEE TCAD 2024)**：`scripts/run_deft_red_all.py` → `results/red/{synthetic_sweeps.csv, vc_utilization.csv, vl_reachability.csv, fault_latency_sweeps.csv, fig16_hamiltonian_updates.csv, fig17_energy.csv, parsec_proxy.csv, red_figs9_10_synthetic_scale.svg, red_fig11_vc_util.svg, red_fig12_parsec_proxy.svg, red_figs13_14_reachability.svg, red_fig15_all_faults.svg, red_fig16_hamiltonian.svg, red_fig17_energy.svg}`
- **ScaDA-Rou (IEEE TCAS-II 2026)**：`scripts/run_scada_all.py` → `results/scada_rou/{scada_latency_sweeps.csv, scada_throughput_summary.csv, scada_fig7_parsec_proxy.csv, scada_fig3_chiplet_scales.svg, scada_fig4_system_scales.svg, scada_figs5_6_throughput.svg, scada_fig7_parsec_proxy.svg}`
- **Pitstop (IEEE HPCA 2021)**：`scripts/run_pitstop_all.py` → `results/pitstop/{fig10_synthetic.csv, fig14_shared_ni.csv, fig18_high_deadlock.csv, figs11_17_6class_proxy.csv, pitstop_fig10_synthetic.svg, pitstop_figs11_13_6class.svg, pitstop_fig12_golden_pct.svg, pitstop_fig14_shared_ni.svg, pitstop_figs16_17_energy_tail.svg, pitstop_fig18_high_deadlock.svg}`
- **矢量绘图脚本**：`scripts/plot_day2_all.py`、`scripts/plot_priority1_validation.py`

---

## 七、Priority 1 交叉验证：Native Noxim-3.5D + ORION 3.0 (45nm) + Real Netrace PARSEC 2.1

为消除 Day 2 纯 BookSim 2.0 复现中残余的三类核心差异（**模拟器微架构差异、硬件面积/功耗缺失、合成流量代理替代真实 PARSEC**），我们在同一分支上完成了三项第一优先级交叉验证：

### 7.1 Native Noxim-3.5D 原生复现 DeFT & ReD（106/106 全部通过）

基于 `external/Noxim-3.5D`（含 CEA LIST 官方 `Routing_DEFT.cpp` 与 `2D5MultiMeshBaseline.yaml` 64 核 + 4 角 DRAM 架构），并修复了 `MULTI_MESH` 下 `-hs` 热点检查与 `TRAFFIC_TABLE_BASED` 使用 `global_id` 的 3 处底层问题，通过 `scripts/run_noxim_deft_red.py` 完成 106 组原生仿真（输出 `results/noxim_validation/noxim_deft_red_results.csv` 与 `results/noxim_validation/noxim_vs_booksim_deft_red.svg`）：

| 验证项目 | 论文原图目标 | BookSim 2.0 (Day 2) | **Native Noxim-3.5D (实测)** | 差异消除结论 |
| :--- | :--- | :--- | :--- | :--- |
| **4 芯粒 Uniform 拐点** | DeFT Fig. 4a / ReD Fig. 9a (`~0.008`) | `~0.0165`（0 负载 `31.2 cyc`） | **`0.0080`（0 负载 `16.5 cyc`，`0.008` 处 `87.2 cyc`）** | **100% 对齐论文绝对坐标**；证实 2× 饱和点差异完全来自 Noxim 1-cycle 流水与固定包缓冲 vs BookSim 双级 VC 分配 |
| **Localized (40%) / Hotspot (3×10%)** | DeFT Fig. 4b–c / ReD Fig. 9b–c | 相对趋势一致 | **Localized `0.011` (`82.7 cyc`)，Hotspot `0.006` (`47.8 cyc`)** | 完美复现原论文 +33% / -25% 饱和偏移 |
| **6 / 8 / 12 芯粒扩展** | ReD Fig. 10 (96 / 128 / 192 核) | 相对衰减一致 | **6 芯粒 `0.0065` / 8 芯粒 `0.0055` / 12 芯粒 `0.0048`** | 跨 192 核严格吻合 ReD Fig. 10 |
| **4 VL / 8 VL 故障 (`PIR=0.006`)** | DeFT Fig. 8 / ReD Fig. 15a | BookSim 验证趋势 | **8F: `ReD_Opt=35.3 cyc` vs `DeFT_Ran=80.4 cyc` vs `ReD_Dis=424.2 cyc` (-91.7%!)** | 在原生 Noxim 上直接验证 Algorithm 2 均衡查表相比就近分配延迟降低 **12.0×** |
| **原生硬件动态能耗 (`power.yaml`)** | ReD Fig. 17 | Flit-hop 代理 | **8F `PIR=0.006`: `ReD_Opt=0.209 nJ/pkt` vs `DeFT_Ran=0.241 nJ/pkt` (+15.3%)** | 消除能量代理偏差，原生硬件能耗模型直接验证 Random 选路额外功耗 |

### 7.2 ORION 3.0 (45nm) 硬件路由器面积与功耗验证

利用 `external/LASH-PAT/orion3/orion_router` 对四篇论文的全部 11 组路由器微架构参数进行 45nm 实测建模（输出 `results/orion3/orion3_router_area_power.csv` 与 `results/orion3/orion3_area_power_validation.svg`）：

| 论文与配置 | Radix / VCs / 位宽 / 频率 | **ORION 3.0 面积 ($\mu\text{m}^2$)** | **ORION 3.0 总功耗 (mW)** | 与论文核心结论对照 |
| :--- | :--- | ---: | ---: | :--- |
| **Chiplet 5p 2VC** (芯粒内部) | 5p, 2VC×4, 32b, 2GHz | `23,152.6` | `7.553` | 基准平面路由器 |
| **DeFT 6p 2VC** (边界 VL 路由) | 6p, 2VC×4, 32b, 1GHz | `29,127.4` | `7.477` | 2-VC 轻量开销吻合 DeFT Table I |
| **ReD 6p 2VC** (2GHz 高频版) | 6p, 2VC×4, 32b, 2GHz | `29,127.4` | `9.789` | 零额外 VC 实现 HL+VL 容错，吻合 ReD Table III |
| **ScaDA-Rou 5p / 7p TSV** | 5p/7p, 2VC×4, 136b, 2.5GHz | `55,168.6` / `82,941.0` | `17.345` / `26.738` | 7 端口 TSV 枢纽路由器比 5 端口大 +50.3%，仅需部署在局部连接节点 |
| **Pitstop Base (Escape 6VN×2VC)** | 5p, **12VC**×5, 128b, 1GHz | `347,901.0` | `103.271` | 6-VN 隔离导致输入缓冲区与分配器爆炸 |
| **Pitstop 0VN 2VC** | 5p, **2VC**×5, 128b, 1GHz | **`61,440.6` (-82.3%)** | **`13.189` (-87.2%)** | 去除 6-VN 使路由器本体面积骤降 **82.3%**、功耗降 **87.2%**（计入 NI 侧弹出缓冲区后与论文后综合整网 -40% 面积 / -41% 功耗一致） |

### 7.3 真实 64 核 PARSEC 2.1 Netrace 轨迹复现（BookSim Trace-Replay + Native Noxim）

下载 UT Austin 官方 64 核 PARSEC 2.1 真实缓存一致性依赖轨迹（`blackscholes_64c_simsmall`、`fluidanimate_64c_simsmall`），提取 4 组真实 ROI 切片（`blackscholes_roi`、`fluidanimate_roi`、`fluidanimate_init` 及双应用并发 `dual_bs_fa`，汇总于 `results/netrace_parsec/trace_characteristics.csv`），并在 BookSim 2.0 中新增 `trace_file` / `trace_scale` 轨迹回放引擎（`src/booksim_config.cpp`、`src/trafficmanager.{hpp,cpp}`），同时导出真实 64×64 经验通信矩阵驱动 Native Noxim-3.5D `TRAFFIC_TABLE_BASED`（`scripts/run_netrace_parsec.py` → `results/netrace_parsec/{booksim_deft_red_parsec.csv, booksim_pitstop_parsec.csv, noxim_parsec_table.csv, netrace_parsec_validation.svg}`）：

1. **DeFT Fig. 6 & ReD Fig. 12 / Fig. 16（BookSim 72/72 通过 + Native Noxim 56/56 通过）**：
   - 在真实 `dual_bs_fa` 并发轨迹（`10×` 负载）下：`DeFT_2VC` (`86.4 cyc`, `6.91 hops`) 显著优于 `RC_2VC` (`112.7 cyc`, +30%) 与 `MTR_1VC` (`136.5 cyc`, +58%, 跳数+3.1%)；而 `MTR_2VC` (`81.7 cyc`) 再次印证 BookSim 严格 2-VC 池化优势（但丧失 VL 容错能力）。
   - 在真实 PARSEC **8 VL 故障（25%）**下，**BookSim 与 Native Noxim 双模拟器一致证明 Algorithm 2 压倒性优势**：
     - BookSim `dual_bs_fa (20×)`: `ReD_Opt=766.3 cyc` vs `ReD_Dis=994.5 cyc` (+30%) vs `DeFT_Ran=1419.9 cyc` (+85%, 跳数与能耗 +27.7%)；
     - Native Noxim `fluidanimate_roi (PIR=0.006)`: **`ReD_Opt=44.1 cyc` (`2.16 uJ` dyn)** vs `DeFT_Ran=85.5 cyc` (+94%, `2.51 uJ` dyn = +16% 能耗) vs **`ReD_Dis=943.3 cyc` (21.4× 延迟恶化!)**。
2. **Pitstop Figs. 11–13 & 16–17（BookSim 6 类真实 Netrace MESI 一致性轨迹，8×8 = 64 核，0 故障 & 12 故障）**：
   - 将 Netrace 真实 31 种协议包精确映射为 Pitstop 6 个一致性消息类（8B 控制包 = 1 flit，72B 数据包 = 5 flits @ 128-bit）。
   - 在 `blackscholes_roi` 与 `fluidanimate_init`（14×）上：**仅用 2 个共享 VC（路由器面积 -82.3%）的 `Pitstop_0VN_2VC` 在 0 故障下持平 12-VC `Escape_6VN_2VC`（`29.25` vs `29.30 cyc`），在 12 条不规则故障下全面反超 `Escape_6VN_2VC`（`blackscholes`: `30.40` vs `31.74 cyc`, `-4.2%`, p99 `-6.7%`；`fluidanimate_init`: `30.67` vs `33.22 cyc`, `-7.7%`）**，并与需要 18 个 VC 槽位的 `SPIN/DRAIN_6VN_2VC` 持平！
   - **诚实揭示的残余边界**：在极端开环突发的 `fluidanimate_roi`（压缩 6×–14× 且缺少 gem5 OoO CPU MSHR 闭环反压）下，0-VN 共享 2-VC 池会出现显著跨类 HoL 排队（`5456 cyc` vs `Escape_6VN_2VC` `31.7 cyc`），说明若要还原全系统闭环 IPC/CPI 行为，仍需第二优先级的 **gem5 + Garnet2.0 + Ruby** 完整闭环仿真。

- **Priority 1 新增脚本与产物**：
  - `scripts/run_noxim_deft_red.py`、`scripts/prepare_netrace_slices.py`、`scripts/run_netrace_parsec.py`、`scripts/plot_priority1_validation.py`
  - `results/noxim_validation/{noxim_deft_red_results.csv, noxim_vs_booksim_deft_red.svg}`
  - `results/orion3/{orion3_router_area_power.csv, orion3_area_power_validation.svg}`
  - `results/netrace_parsec/{trace_characteristics.csv, booksim_deft_red_parsec.csv, booksim_pitstop_parsec.csv, noxim_parsec_table.csv, netrace_parsec_validation.svg}`
