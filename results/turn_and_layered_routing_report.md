# 转弯限制与分层无死锁路由研究与复现报告（5 篇代表性论文全实验组 × BookSim 2.0）

本报告系统汇总了分支 `turn-restriction-and-depth-first` 下针对 **静态无死锁路由（转弯限制、边界搜索优化、3.5D 分层确定性路由、不规则片间网分层自适应最短路）** 这一技术脉络中 **5 篇代表性论文** 的完整复现工作、核心量化数据对比，以及 **BookSim 2.0 与原论文模拟器（gem5/Garnet2.0、Noxim-3.5D、Python 离线模型、spcl/BookSim2）之间的微架构与算法机制差异深度剖析**。

---

## 一、5 篇工作的统一技术演进脉络

这 5 篇论文均属于 **事前死锁避免（Deadlock Avoidance）** 流派中的 **转弯限制与虚拟层划分** 方向，但在拓扑场景、求解复杂度与选路自由度上层层递进：

| 论文 | 年份 / 会议期刊 | 适用架构 | 核心无死锁机制 | 原论文模拟器 |
| :--- | :--- | :--- | :--- | :--- |
| **1. MTR** (Yin et al.) | ISCA 2018 | 2.5D 异构芯粒 + 主动中介层 | 抽象节点 `x` 建模 + 边界转弯限制（BTR）实现芯粒/中介层模块化组合无死锁 | gem5 + Garnet 2.0 (2-stage) |
| **2. Presort-TRA** (Chen, Yin et al.) | IEEE D&T 2022 | 2.5D 芯粒边界搜索 | 按 `AD/AR` 预排序转弯限制组合，对 MTR 的 RCT 搜索进行大幅剪枝 | 离线图搜索（Python/C++） |
| **3. ETRS** (Cao et al.) | J. Supercomputing 2024 | 2.5D 芯粒边界搜索 | 阶段一 $D_4$ 对称约简（SBPA）+ 阶段二 NSGA-II 多目标搜索转弯限制 | Python 离线评估 |
| **4. Depth-First** (Million et al.) | IEEE JETCAS 2025 | 3.5D 多级堆叠（Interposer-IOD-Chiplet） | 基于拓扑层级深度的 2-VC/1-VC 分层确定性路由（免转弯限制、免全局表）+ MILP 垂直链路选择 | Noxim-3.5D + SciPy HiGHS |
| **5. LASH-PAT** (Iff & Hoefler) | arXiv Nov 2026 | 2.5D 不规则片间互连（10 种 ICI 拓扑） | 单一跨层 CDG 上增量构造最短路基础路由 + 多路径插入（`All`/`CDG` 代价）+ 信用感知自适应选路 | spcl/BookSim2 |

---

## 二、BookSim 2.0 统一复现平台基础设施扩展

为在同一周期精确模拟器内无损还原 2.5D/3.5D 异构芯粒与 10 种不规则 ICI 拓扑，我们对 BookSim 2.0 进行了以下通用扩展（完全兼容原有全部内置网络）：

1. **通用外部路由表与信用感知自适应选择函数（SF）**：
   - `src/booksim_config.cpp`：新增配置项 `routing_table_file`、`anynet_quiet`（静默拓扑日志）、`table_sf_mode`。
   - `src/routers/router.hpp`、`src/routers/iq_router.{hpp,cpp}`：为 `IQRouter` 暴露 `GetFreeCreditForVC(o, vc)` 与 `IsVCAvailable(o, vc)`，支持路由阶段查询下游端口及指定 VC 的精确空闲信用。
   - `src/networks/anynet.{hpp,cpp}`：实现 `table_adapt_anynet`，支持 4 级回退查表 `(cur_r, dst_node, prev_r, in_vc)` 与信用感知选择函数，并为 `OutputSet::sSetElement` 分配严格互异的非负优先级（规避 BookSim `std::set` 按 `pri` 去重导致丢弃同分候选端口的陷阱）。
2. **每链路精确利用率统计（`LINK_ACT`）**：
   - `src/flitchannel.hpp` 与 `src/networks/anynet.cpp`：当开启 `print_activity=1` 时，在 `AnyNet::~AnyNet()` 中输出每条定向路由器间链路的 `LINK_ACT <sr> <dr> <busy> <sim_time> <util>`，用于 MTR Fig. 7 链路负载均衡热力图量化分析。
3. **专用 2.5D / 3.5D 芯粒网格模型**：
   - `src/networks/chiplet_mesh.cpp` / `chiplet_35d.cpp`：内置 Naive-XY、Up\*/Down\*、MTR、Presort-MTR、Depth-First、Global-2VC、DeFT、VDA 以及 3.5D 多级垂直链路故障删减与 Nearest/Optimized VL 选择。

---

## 三、5 篇论文全实验组复现结果与原文对照

### 论文 1：MTR — *Modular Routing Design for Chiplet-based Systems* (Yin et al., ISCA 2018)
- **复现配置**：完整对齐原文 Sec. V-A（2-stage router：`routing_delay=0, speculative=1`；4 VCs × 4 flits；`packet_size=8`；4×(4×4) 芯粒 + 4×4 主动中介层）。
- **核心脚本与产物**：`scripts/run_mtr_complete.py` → `results/mtr_complete/` 下的 `mtr_complete_results.csv`、`mtr_fig5_complete.svg`、`mtr_fig7_link_utilization.{csv,svg}`、`mtr_fig8_guidelines.svg`、`mtr_fig9_sensitivity.svg`。
- **死锁验证**：修复 `Nue` 构造器为「BFS 生成树预置无环 CDG + 通道图负载均衡反向 Dijkstra + Kahn 拓扑排序强制验证」后，**全部 299 组仿真 0 死锁**。

| 实验组 | BookSim 2.0 复现核心数据 | 与原文对照及分析 |
| :--- | :--- | :--- |
| **Fig. 5(a) Uniform**（6 方案） | `composable` 32.3 cyc / `max_ok_PIR=0.0205` (`acc=0.1641`)；`shortest_path` 30.7 cyc / `0.0165` (`0.1412`)；`segbased` 31.7 cyc / `0.0145` (`0.1229`)；`updown` 31.0 cyc / `0.0125` (`0.1181`)；`Nue` 31.0 cyc / `0.0125` (`0.1150`)；`VC-based` 31.9 cyc / `0.0085` (`0.0850`)；全部 **0 死锁** | **高度一致**：同为 4 VC 下 `composable` 吞吐达 `VC-based` 的 **1.93×**、超过 `updown` **+39%**，且高负载下借中介层 XY 均衡超过中心热点的确定性 `shortest_path`。 |
| **Fig. 5(b) Bitcomp**（6 方案） | `composable` `max_ok_PIR=0.0120` (`acc=0.1068`) >> `shortest_path` (`0.0060`, `0.0671`)、`VC-based` (`0.0060`, `0.0598`)、`segbased` (`0.0040`, `0.0570`)、`Nue` (`0.0040`, `0.0431`)、`updown` (`0.0040`, `0.0387`) | **高度一致**：100% 跨芯粒流量下 `composable` 负载均衡优势放大至 1.6–2.8×。 |
| **Fig. 7(a,b,c) 链路利用率代理**（`Uniform`, `PIR=0.0105` 等负载） | 中介层链路统计（均值 / 峰值 / 变异系数 CV）：<br>• `updown`：均值 **20.2%** / **峰值 72.4%**（根节点 `R69` 强热点）/ **CV=0.834**；<br>• `shortest_path`：均值 **19.8%** / **峰值 54.6%** / **CV=0.650**；<br>• `composable`：均值 **25.0%** / **峰值 42.0%** / **CV=0.340** | **精准复现核心机理**：定量揭示了 `updown` 根节点拥塞（72.4% 峰值）与 `composable` 虽均值略高（略微绕路）但峰值链路压降 **42%**（相对 `updown`）与 **23%**（相对 `shortest_path`）的物理原因。 |
| **Fig. 8(a) 边界路由器数** | `2-BR`: 34.6 cyc / `0.0125` (`0.1048`)；`4-BR`: 32.3 cyc / `0.0185` (`0.1500`)；`8-BR`: 30.9 cyc / `0.0185` (`0.1477`) | **完全一致**：2→4 带来显著收益，4→8 边际收益消失（受限中介层端口集中与转弯限制加剧）。 |
| **Fig. 8(b) 目标函数** | `proposed (AD/AR)` (`acc=0.1500`, 32.3 cyc) 优于 `min_avg_dist` (`0.1462`, 中心聚集) 与 `max_avg_reach` (`0.1474`, 33.9 cyc) | **完全一致**。 |
| **Fig. 8(c) 边界位置** | `proposed` `[1,4,11,14]` (`0.0185`, `acc=0.1500`) >> `arbitrary` 聚集 `[0,1,4,5]` (`0.0145`, `0.1204`) | **完全一致**：任意布局虽无死锁但吞吐损失 ~20%。 |
| **Fig. 9(a–d) 敏感性** | 9(a) 4×32-CU：`composable` `0.0100` >> `updown` `0.0065`；9(b) 8×16-CU：`composable` `0.0100` (`0.0892`) > `shortest_path` (`0.0805`) >> `updown` (`0.0554`)；9(c) 双蝴蝶中介层：`composable` `0.1301` ≈ `shortest_path` `0.1294`；9(d) 异构芯粒（Mesh+Ring+Butterfly+Tree）：`composable` `0.1164` > `shortest_path` `0.1151` > `updown` `0.1083` | **完全一致**：成功复现 Fig. 9(d) 著名结论——异构芯粒下 `composable` 反而优于理想 `shortest_path`。 |

> *说明：原文 Fig. 6 为 gem5+AMD GPU 闭环全系统执行时间（Rodinia/Pannotia），Fig. 7 原图为 gem5 GPU 基准链路利用率；我们在 BookSim 2.0 中通过等负载 `Uniform (PIR=0.0105)` 合成代理还原了 Fig. 7(a,b,c) 的链路利用率分布。*

---

### 论文 2：Presort-TRA — *Design Challenges of Intrachiplet and Interchiplet Interconnection* (Chen, Yin et al., IEEE Design & Test Dec 2022)
- **脚本与产物**：`scripts/run_presort_tra_exp.py` → `results/presort_tra/presort_tra_results.csv`、`presort_tra_iterations.svg`。
- **复现结果**：在 4×4 芯粒上（3 BR / $L=4$ 与 4 BR / $L=6$），Presort-TRA 在保证找到完全相同最优目标值 $\phi$ 的前提下，将 RCT 搜索迭代次数从 `1027.7 → 75`（**-92.7%**）与 `16723.7 → 304`（**-98.2%**），充分验证了原文 Fig. 4 预排序剪枝加速结论。

---

### 论文 3：ETRS — *Efficient Turn Restrictions Setting Method for Boundary Routers in Chiplet-Based Systems* (Cao et al., J. Supercomputing 2024)
- **复现配置**：3×3（$m=9, k=3$）与 4×4（$m=16, k=4$）芯粒，$r \in \{0.3, 0.4, 0.5, 0.6, 0.7\}$，NSGA-II 参数完全对齐原文（`gen=50`, `pop=3*max_n`, $p_c=0.8, p_m=0.2$），对比 BF / Sym / FTRA / ETRS；并额外将 4×4 精确解导入 BookSim 2.0 进行周期精确端到端验证。
- **脚本与产物**：`scripts/etrs_solver.cpp`、`scripts/run_etrs_all.py`、`scripts/plot_etrs_figs14_16.py` → `results/etrs/` 下的 `etrs_results.csv`、`etrs_figs14_16_turn_diagrams.svg`、`etrs_figs17_19_metrics.svg`、`etrs_fig20_runtime.svg`、`etrs_booksim_validation.{csv,svg}`。

| 实验组 | 复现核心数据 | 与原文对照及新发现 |
| :--- | :--- | :--- |
| **Table 2 公式校验** | 3×3 `BR=(0,1,4)` 5 条转弯限制：`AD=1.89`（原文 `1.90`），`AR=0.81`（原文 `0.83`） | 发现原文 Eqs. (1)–(3) 字面书写存在边界歧义（死胡同会令 `AD` 坍缩），实际等价于含垂直跳的 MTR Floyd-Warshall 距离（`dist(x, b)=1`）。 |
| **Stage 1 SBPA 约简** | 3×3：`84 → 16`（**5.25×**）；4×4：`1820 → 252`（**7.22×**） | 精确吻合 $D_4$ 二面体群 8 重对称性约简。 |
| **Figs. 14–16 转弯拓扑图** | 绘制 3×3 在 $r=0.3, 0.5, 0.7$ 下 Sym / FTRA / ETRS 的 9 面板网格与红色禁止转弯箭头图（`etrs_figs14_16_turn_diagrams.svg`） | 直观展示 Sym 与 ETRS 均选择中轴列 `BR={1,4,7}` 并保持高度对称的转弯分布，而 FTRA 被强制锁死在局部边界上。 |
| **Figs. 17–19 指标质量** | 3×3（$r=0.3\text{–}0.7$）：ETRS `AD/AR` (`2.09→4.00`) **100% 追平精确解 Sym**，优于 FTRA (`2.67→4.64`)；4×4：ETRS `AD/AR` (`2.32→4.63`) **100% 追平 Sym**，优于 FTRA (`3.02→6.48`)，`AR` 高出 FTRA 22%–59% | **完全一致**：避免 FTRA 过度剪枝带来的可达性损失。 |
| **Fig. 20 运行时间** | 评估量提速（ETRS vs Sym）：3×3 **2.7×–12.2×**；4×4 **263×–2531×**；BF/Sym 呈倒 U 型（$r=0.5$ 达峰），ETRS 近似水平 | **完全一致**。 |
| **增值验证：BookSim 2.0 端到端仿真** | 4×4 解导入 BookSim 2.0（0 死锁）：$r=0.7$ 时 ETRS 接受吞吐超 FTRA **+17%**（Uniform）/ **+11%**（Bitcomp）；但 $r=0.3$ 时 FTRA 的 `free_bound` 捷径使实际吞吐与 ETRS 几乎持平（`0.1765` vs `0.1742`） | **重要洞察**：离线静态指标 `AD/AR` 在重约束下与真实吞吐强一致，但在轻约束下未反映 `free_bound` 局部无阻塞通道的动态排队收益。 |

---

### 论文 4：Depth-First — *A Deterministic and Scalable NoC Routing Protocol for 3.5D Packaged Architectures* (Million et al., IEEE JETCAS Dec 2025)
- **复现配置**：对齐原文 Table I（`packet_size=8`, `vc_buf_size=4`, `warmup=2000`, Local Adaptivity Enabled），并增加 2×2 路由器微架构因子消融与精确最小费用流（MILP-MCF）求解器。
- **脚本与产物**：`scripts/run_depth_first_all.py`、`scripts/run_fig11_microarch_ablation.py` → `results/depth_first/` 下的 `depth_first_results.csv`、`depth_first_figs11_to_15.svg`、`depth_first_fig16_runtime.{csv,svg}`、`fig11_microarch_ablation.{csv,svg}`。

| 实验组 | 复现核心数据（BookSim 2.0） | 与原文（Noxim-3.5D）对照 |
| :--- | :--- | :--- |
| **Fig. 11(a,b) 2.5D 对比** | 默认 4-stage `buf=4`：Depth-First (`0.010`) vs DeFT/VDA (`0.016`)，差距 37%；经 2×2 消融切至 2-stage + `buf=8` 后：Depth-First (`0.020`) vs DeFT/VDA (`0.022`)，差距收窄至 **~9–10%** | **完全解释原文差异**：原文 Noxim-3.5D 差距为 11%（`0.008` vs `0.009`），消融实验定量定位了 4-stage credit RTT 与半包缓冲导致的 1-VC 尾阻塞放大效应。 |
| **Fig. 12 3.5D 局部流量比例** | Uniform (`0.012`) = 25% Intra (`0.012`) < 50% Intra (`0.016`) < 75% Intra (`0.020`)，零负载时延 40.3 → 29.2 cyc | **完全一致**。 |
| **Fig. 13(a–d) VL 删减容错** | Interposer-IOD 删减 75%：Uniform `0.012→0.006`（-50%），50% Intra `0.016→0.008`；IOD-Chiplet 删减 75%：Uniform `0.012→0.008`（-33%），50% Intra `0.016→0.012` | **完全一致**：底层汇聚垂直链路对故障显著更敏感。 |
| **Fig. 14(a,b) 堆叠扩展性** | 3→4→5 IODs（72→96→120 节点）：Uniform `0.012→0.008→0.006`（ZLL 39.6→47.7 cyc）；50% Intra `0.016→0.012→0.010` | **完全一致**。 |
| **Fig. 15 VL 选择策略** | 50% 非对称 VL 下，Optimized VL 相比 Nearest VL 在 Uniform（`0.004→0.006`, +50%）与 50% Intra（`0.008→0.010`, +25%）均显著推迟饱和 | **完全一致**（原文 50% Intra 提升 25%）。 |
| **Fig. 16 离线 VL 优化耗时** | 基于凸分段线性目标的精确 **MILP-MCF** 求解器：与小规模穷举全局最优误差 `<1e-9`，`4x4-4` 加速 **1.29×10^7×**，`11x11-32` 仅 **0.20s**（原文 HiGHS MILP 需 332.8s） | **完全一致且实现多项式级最优加速**。 |

---

### 论文 5：LASH-PAT — *Deadlock-Free Adaptive Shortest-Path Routing for Inter-Chiplet Interconnects* (Iff & Hoefler, arXiv Nov 2026)
- **复现配置**：精确对齐原文 Sec. V-C（BookSim2，64-bit flit，`packet_size=4`, `num_vcs=4`, `vc_buf_size=8`，4-cycle router，1 cyc/2mm + 2-cyc PHY；10 种 ICI 拓扑 × 10 种路由算法 × Uniform/RP）；全部图表采用 **5 独立随机种子 `[42, 137, 256, 512, 1024]` + 1,000 次非参数 95% Bootstrap 置信区间**。
- **核心算法改进**：将 Step 1（`ConfigureCustomBaseRouting`）升级为「目的节点优先 + 底层优先打包（layer-packed）」，在 10/10 拓扑 × 5 种子共 50 组主实验中全部实现 **`FALLBACK = 0/50`** 与 **`NON_SP = 0/50`**（100% 严格最短路、零回退），同时为 Step 2 留出干净的高层通道空间。
- **脚本与产物**：`scripts/lash_pat_builder.cpp`、`scripts/run_lash_pat_all.py` → `results/lash_pat/` 下的 `lash_pat_all_results.csv`、`lash_pat_table3_summary.csv`、`lash_pat_fig2_add_paths.svg`、`lash_pat_fig3_cost_fn.svg`、`lash_pat_fig4_throughput.svg`、`lash_pat_fig5_zll.svg`、`lash_pat_fig6_lul.svg`、`lash_pat_fig7_energy.svg`、`lash_pat_fig8_workload_proxy.svg`、`lash_pat_fig9_rt_vs_tp.svg`、`lash_pat_figs10_11_vc_ablation.svg`。
- **死锁验证**：全部 **3,350 组 BookSim2 评估中死锁次数 = 0**！

| 实验组 | 5 种子 BookSim 2.0 复现核心数据（含 95% Bootstrap CI） | 与原文对照 |
| :--- | :--- | :--- |
| **Fig. 2 附加路径数 (`0..8`)** | 10 拓扑均值（RP）：`0→1` 暴涨 **3.16×**（`0.0476 → 0.1504`）；`2→3→4` 增至 `0.2217 → 0.2409 → 0.2513`；`5..8` 饱和略降（`0.2499 → 0.2375`） | **完全一致**：验证了 3–4 条附加路径为最佳收益拐点。 |
| **Fig. 3 代价函数消融** | 20 拓扑-流量对均值：**`CDG` (`0.3279`) > `All` (`0.2915`) > `VC` (`0.2829`) > `PC` (`0.2554`) > `Len` (`0.2294`)** | **高度一致**：证实保持 CDG 稀疏度是提升多路径吞吐的最核心因子。 |
| **Figs. 4–7 & Table III（10 RF × 10 拓扑）** | **IVC 兼容性**：`A-LASH` 仅在 **2/10 拓扑**（`M`, `HM`）可行（与原文 **一模一样**！）；`DFSSSP` 仅 4/10 可行；`LASH-PAT` **10/10 全部无死锁最短路**（14/20 获吞吐第一）。<br>**Table III 相对提升（5 种子几何平均）**：<br>• vs `Prefix`：SatTP **+486.6%** / ZLL **-34.4%** / 能耗 **-67.2%**<br>• vs `Up*/Down*` / `Left/Right` / `L-Turn`：SatTP **+60.0%–+64.9%** / ZLL **-9.3%–-10.0%** / LUL **-8.5%–-12.2%** / 能耗 **-22.1%–-23.6%**<br>• vs `SCB`：SatTP **+14.85%** / ZLL **-5.08%** / LUL **-2.61%** / 能耗 **-8.77%**<br>• vs `LASH` / `A-LASH` / `DFSSSP` / `LASH-TOR`：SatTP **+141.8% / +100.1% / +113.2% / +57.6%** / 能耗 **-19.3%–-34.1%**<br>• vs `Best`：SatTP **+12.31%** / LUL **-1.04%** / 能耗 **-7.67%** | **全部方向与排序完全一致**；引入底层打包 Step 1 后 `vs SCB` 吞吐优势从 +5.0% 大幅提升至 **+14.85%**，`vs Best` 从 +2.4% 提升至 **+12.31%**。 |
| **Fig. 8 负载代理（8 种 64 节点拓扑）** | BookSim 合成 CPU（`transpose`）与 GPU（`bitcomp`）代理 @ `0.06 flits/ep/cyc`（排除 61 节点 `HM`/`FHT`）：`LASH-PAT` 时延相对 `Up*/Down* / Left/Right / L-Turn` 降 **10.6%–11.7%**，相对 `LASH` 降 **16.4%**，相对 `SCB` 降 **3.0%** | **趋势一致**（注：原文使用外部 Netrace `blackscholes` 与 ATLAHS `Llama-7B` 真实 trace，此处为 BookSim 合成流量代理）。 |
| **Fig. 9 吞吐 vs 路由表大小** | 10 拓扑 × 1–4 层带 95% CI 误差棒与 **黄色帕累托最优光环**；`LASH-PAT` 随层数 1→4 持续推高帕累托前沿（表长 ~3.6–4.6 Kbits/router），`LASH-TOR` 仅 1 层占优 | **完全一致**。 |
| **Figs. 10 & 11 VC 数消融 (`1,2,4,8`)** | `FT`：`LASH-PAT` 吞吐 `0.062→0.114→0.242→0.388`（8 VC 超 `SCB` **+42.6%**），能耗呈 U 型（`4.83→4.23→3.85→3.99 nJ`）；`BD`：`LASH-PAT` 在 2/8 VC 领先 `SCB`，**唯独在 1 VC 处逊于 `SCB`（`0.035` vs `0.042`）** | **精准复现原文 Sec. V-H 特例**（*"sole exception of ButterDonut when using a single VC"*）。 |

---

## 四、跨模拟器与实现机制差异深度剖析（4 大核心洞察）

将原本分别跑在 **gem5/Garnet2.0**、**Noxim-3.5D**、**Python 离线评估器** 与 **spcl/BookSim2** 上的 5 篇论文统一迁入 **BookSim 2.0** 后，我们实证剖析出导致数值差异的 **4 大底层机制根因**：

1. **路由器流水线深度 × 缓冲深度 × Credit RTT（BookSim 2.0 vs Noxim-3.5D — Depth-First Fig. 11）**
   - **差异现象**：直接用 BookSim 默认 4-stage + `vc_buf_size=4, pkt=8` 复现 Fig. 11，Depth-First（中介层 1 VC）与 DeFT/VDA（2 VC）饱和吞吐相差 **37%**（`0.010` vs `0.016`），显著高于原文 Noxim-3.5D 的 **11%**（`0.008` vs `0.009`）。
   - **机理与消融验证**：BookSim 4-stage `IQRouter` 的 credit 往返延迟（RTT）更长；当 `vc_buf_size=4 < packet_size=8` 时，单包跨两个路由器存储，中介层仅 1 VC 会因下游释放滞后引发严重的队头/尾部气泡阻塞。通过 2×2 微架构因子消融（`fig11_microarch_ablation.svg`）切换为 Noxim 风格的 2-stage + 全包缓冲（`buf=8`），二者差距收窄至 **~9–10%**（`0.020` vs `0.022`），完整解释了模拟器差异。

2. **开环合成流量 vs 闭环全系统一致性（BookSim 2.0 vs gem5+Garnet — MTR Figs. 5–7）**
   - **差异现象**：BookSim Fig. 5 中 `composable` 在高负载下饱和吞吐高于理想多 VC 的 `shortest_path`（`0.1641` vs `0.1412`），而原文 gem5 GPU 闭环负载（Fig. 6b）中二者端到端执行时间仅差 ~1%。
   - **机理与 Fig. 7 实证**：我们在 BookSim 中通过 `LINK_ACT` 实测了 MTR Fig. 7 链路利用率，直接证实确定性 APSP `shortest_path` 在开环高负载下会将流量集中到中介层中心链路（峰值 **54.6%**, CV=0.650），而 `composable` 的 XY 中介层将峰值压降至 **42.0%**（CV=0.340）；开环源端无背压限流会把这一瓶颈指数放大为饱和拐点差，而闭环 gem5 受 MSHR/请求-响应依赖自动限流，突发不会长期停留在饱和区。

3. **离线静态图论代理指标 vs 周期精确排队动态（Python 离线评估 vs BookSim 2.0 — ETRS）**
   - **差异现象**：ETRS 原文用离线静态指标 `AD/AR` 得出在 $r=0.3\text{–}0.7$ 全面压倒 FTRA；但在 BookSim 2.0 端到端仿真中，仅在重约束 $r=0.7$ 下 ETRS 领先 +17%，在轻约束 $r=0.3$ 下 FTRA 实际吞吐竟与 ETRS 持平（`0.1765` vs `0.1742`）。
   - **机理**：FTRA 强制保留 1 个无任何转弯限制的 `free_bound` 边界路由器，虽拉低了全体边界平均可达率 `AR`，但在轻负载/轻约束下为跨芯粒流量提供了极低跳数捷径，弥补了静态指标劣势；说明静态 `AD/AR` 代理指标无法完全替代周期精确排队仿真。

4. **VC 分配器联合匹配粒度与 BookSim 采样窗口效应（spcl/BookSim2 vs 本仓库 `table_adapt_anynet` — LASH-PAT）**
   - **现象 A（`LASH-PAT vs SCB` 差距：+14.85% vs 原文 +31.9%）**：本仓库 `table_adapt_anynet` 在路由阶段将 Turn-based 算法（如 `SCB`）的所有合法候选端口与全部 4 个 VC（`[0,3]`）联合交给 `IQRouter::_VCAllocEvaluate` 做全局最大信用匹配，赋予了 `SCB` 极高的跨端口×跨 VC 并行自由度；而 `LASH-PAT` 每层仅 1 VC，其每条候选路径绑定特定 `(port, vc)`。此外，将 Step 1 从随机源优先改为底层打包后，`vs SCB` 差距已从 `+5.0%` 扩大近 3 倍至 `+14.85%`，印证了构建策略与 SF/VA 粒度的双重影响。
   - **现象 B（长链路物理延迟下的采样窗口边界效应）**：在 1 cycle/2mm + 2-cycle PHY 设定下，Folded Torus / ButterDonut 零负载时延高达 87–120 周期；若 `sample_period` 过短（如 350×2=700 周期），测量窗口结束时仍有 ~13% 在途 flit 未被接收，会触发 `Accepted < 90% Offered` 假饱和误判。将采样窗调整为 `sample_period=500, max_samples=5` 并按物理链路公式估算 `z_ref` 后，该边界伪影彻底消除。

---

## 五、第一优先级差异消除实验（官方工具链实测与因果归因）

在配置完成 `.venv` 科学计算环境（`numpy`, `scipy`, `networkx`, `matplotlib`, `pymoo`, `pyroaring`, `pymetis`, `shapely`）并拉取编译官方 `spcl/LASH-PAT`（含官方 `BookSim2` 与 `Orion 3.0`）后，我们针对 3 处关键差异完成了定量因果验证：

1. **Depth-First Fig. 16：原版 `scipy.optimize.milp` (HiGHS) vs 精确凸 MCF（`scripts/run_depth_first_highs_vs_mcf.py`）**
   - 在全部 8 种规模（`2x2-4` 至 `11x11-32`）完全一致的测试实例上，SciPy HiGHS MILP 与我们的精确 MCF **最优目标值完全一致（最大误差 `1.42e-14`）**。
   - **新发现**：采用全幺模（Totally Unimodular）L1 上镜图线性化建模后，SciPy HiGHS 在根节点 LP 松弛即可直接得到整数最优解，`11x11-32` 仅需 **`0.0968s`**（MCF 为 `0.109s`）；对比原文 HiGHS 需 `332.8s`，说明原论文在 Fig. 8 中采用了非全幺模的二次/大-M 线性化约束，导致分支定界树急剧膨胀。
   - 产物：`results/depth_first/depth_first_fig16_highs_vs_mcf.{csv,svg}`。

2. **ETRS Fig. 20：原生 Python + `networkx` + `pymoo` (NSGA-II) 实测验证（`scripts/run_etrs_pymoo_verification.py`）**
   - 按原文完全相同的 NSGA-II 超参数（`gen=50`, `pop=3*max_n`, $p_c=0.8, p_m=0.2$）在 3×3 全 16 个 SBPA 类上实跑 $r \in \{0.3, 0.4, 0.5, 0.6, 0.7\}$，**原生 `pymoo` 与我们 C++ 求解器的 `AD/AR` 差异全部为 `0.0000`**（`2.0870, 2.3182, 2.5714, 3.1667, 4.0000`）。
   - 实测原生 Python 耗时：3×3 为 **`3.95s–5.75s`**（C++ 为 `0.10s`，加速 40–58×），4×4 折算为 **`119s–245s`**（C++ 为 `3.25s–3.96s`），精准落在原文 Fig. 20 报告的 Python 耗时量级区间。
   - 产物：`results/etrs/etrs_pymoo_verification.csv`。

3. **LASH-PAT：三阶段因果分解（`table_sf_mode=2` 还原官方 `adaptive_selection.cpp`）+ 官方 `Orion 3.0` 校准（`scripts/run_lash_pat_official_diff.py`）**
   - 直接阅读 `external/LASH-PAT/booksim2/src/networks/adaptive_selection.cpp` 与 `config.py`，锁定官方实现与我们 `table_adapt_anynet` 的关键微架构区别：官方选择函数在 RC 阶段**仅返回单个贪心 `(out_port, vc, vc)`**（不把 `SCB` 的 4 个 VC 交给 `IQRouter::_VCAllocEvaluate` 做联合匹配），且采用 `separable_input_first`、`credit_delay=0`、`2×ZLL` 饱和判定。
   - 在全部 10 拓扑 × 5 种子（20 个拓扑-流量对）上做严格控制变量三阶段分解：
     - **Stage 0（联合 4-VC SF，`islip`，`cd=1`，`3×ZLL`）**：`LASH-PAT vs SCB = +14.85%`（14/20 胜）；
     - **Stage 1（仅切为官方单 VC SF `table_sf_mode=2`）**：**跃升至 `+27.32%`**（16/20 胜）——仅这一项就贡献了 **+12.47 个百分点（占与原文 `+31.9%` 差距的 73%！）**；
     - **Stage 2（叠加官方 `separable_input_first` + `cd=0` + `2×ZLL`）**：**进一步收敛至 `+28.11%`**（**18/20 胜**，逼近原文 `+31.9%` / 19/20 胜）。
   - **官方 Orion 3.0（45nm → 7nm DeepScaleTool ×0.2473）校准**：实测单路由器 7nm 功耗为 `3.01 mW`（Radix 3）至 `22.44 mW`（Radix 13），显著低于我们此前的解析估算（`46–186 mW`），证明在 7nm 工艺下片间长物理链路能耗（`0.1 pJ/bit/mm`）占比更高；同时代码审计还发现官方 `run_orion.py`（L65/L83）存在对 `count` 重复相乘一次的细节缺陷。
   - 产物：`results/lash_pat/lash_pat_official_vs_custom_diff.{csv,svg}`。

---

## 六、第二优先级跨模拟器实测：官方 SystemC `Noxim-3.5D` vs `BookSim 2.0`

我们在 `external/Noxim-3.5D/` 下零 `sudo` 从源码编译安装了 `yaml-cpp 0.6.0`、`SystemC 2.3.4`（C++14）与论文作者开源的官方 **`CEA-LIST/Noxim-3.5D`** 模拟器，使用论文原版 YAML 配置直接重跑 **Figs. 11(a,b)、12、15**（`scripts/run_depth_first_noxim_vs_booksim.py`），并与 `BookSim 2.0` 结果同图对照（`results/depth_first/depth_first_noxim_vs_booksim.{csv,svg}`）：

| 实验组 | 官方 `Noxim-3.5D`（SystemC 原生实测） | `BookSim 2.0`（4-stage `buf=4` → 2-stage `buf=8`） | 跨模拟器机制差异归因 |
| :--- | :--- | :--- | :--- |
| **Fig. 11(a) 2.5D Uniform** | `Depth-First`：ZLL **16.3 cyc** / `sat_PIR=0.0080`；<br>`DeFT` / `VDA`：ZLL **16.3–16.4 cyc** / `sat_PIR=0.0090`；<br>**差距恰好 11.1%（与原文 0.008 vs 0.009 精确一致！）** | 默认 4-stage `buf=4`：ZLL 45 cyc，`0.010` vs `0.016`（37% 差距）；<br>切为 2-stage `buf=8` 后：ZLL 30 cyc，`0.020` vs `0.022`（**9–10% 差距**） | 代码审计定位 3 大微架构差异：① Noxim 路由器仅 **1 周期流水（2 cyc/hop）**，故零负载仅 16.3 cyc（BookSim 4-stage 为 45 cyc）；② Noxim 开启 **`enable_vc_reallocation: true`**（被阻塞时释放并重分配 VC，大幅缓解 1-VC 队头阻塞）；③ 原版 2.5D YAML 在中介层四角配置了 **4 个 DRAM 节点**（共 68 PE）。 |
| **Fig. 11(b) 2.5D 50% Local** | `Depth-First`：ZLL **12.1 cyc** / `sat_PIR=0.0130`；<br>`DeFT` / `VDA`：ZLL **12.1–12.2 cyc** / `sat_PIR=0.0140`（差距 7.1%） | `0.014` vs `0.020`（排序完全一致） | 同上，局部流量比例越高，1-VC 中介层瓶颈占比越小。 |
| **Fig. 12 3.5D 局部流量比例** | `Uniform` (`0.0050`, 25.6 cyc) < `25%` (`0.0060`, 21.0 cyc) < `50%` (`0.0080`, 16.5 cyc) < `75%` (`0.0140`, 12.0 cyc) | `0.012` = `0.012` < `0.016` < `0.020` | 趋势完全一致；官方 3.5D YAML 包含更多芯粒（300+ 路由器），因而单节点绝对饱和 PIR 更低。 |
| **Fig. 15 3.5D VL 选择优化** | Uniform：`Nearest 0.0010 → Optimized 0.0020`（**+100%**）；<br>50% Local：`Nearest 0.0060 → Optimized 0.0080`（**+33%**, 峰值吞吐 +31%） | Uniform `0.004→0.006`（+50%）；50% Local `0.008→0.010`（+25%） | 两大模拟器共同证实非对称 VL 布局下优化 VL 映射带来 25%–100% 吞吐增益。 |

---

## 七、完整文件与图表索引

- **BookSim 2.0 源码扩展**：
  - `src/booksim_config.cpp`、`src/flitchannel.hpp`、`src/routers/router.hpp`、`src/routers/iq_router.{hpp,cpp}`、`src/networks/anynet.{hpp,cpp}`、`src/networks/chiplet_mesh.cpp`、`src/networks/chiplet_35d.cpp`
- **MTR（ISCA 2018）**：
  - `scripts/run_mtr_complete.py` → `results/mtr_complete/{mtr_complete_results.csv, mtr_fig5_complete.svg, mtr_fig7_link_utilization.csv, mtr_fig7_link_utilization.svg, mtr_fig8_guidelines.svg, mtr_fig9_sensitivity.svg}`
- **Presort-TRA（IEEE D&T 2022）**：
  - `scripts/run_presort_tra_exp.py` → `results/presort_tra/{presort_tra_results.csv, presort_tra_iterations.svg}`
- **ETRS（J. Supercomputing 2024）**：
  - `scripts/etrs_solver.cpp`、`scripts/run_etrs_all.py`、`scripts/plot_etrs_figs14_16.py`、`scripts/run_etrs_pymoo_verification.py` → `results/etrs/{etrs_results.csv, etrs_pymoo_verification.csv, etrs_figs14_16_turn_diagrams.svg, etrs_figs17_19_metrics.svg, etrs_fig20_runtime.svg, etrs_booksim_validation.csv, etrs_booksim_validation.svg}`
- **Depth-First（IEEE JETCAS 2025）**：
  - `scripts/run_depth_first_all.py`、`scripts/run_fig11_microarch_ablation.py`、`scripts/run_depth_first_highs_vs_mcf.py`、`scripts/run_depth_first_noxim_vs_booksim.py` → `results/depth_first/{depth_first_results.csv, depth_first_figs11_to_15.svg, depth_first_fig16_runtime.csv, depth_first_fig16_runtime.svg, depth_first_fig16_highs_vs_mcf.csv, depth_first_fig16_highs_vs_mcf.svg, depth_first_noxim_vs_booksim.csv, depth_first_noxim_vs_booksim.svg, fig11_microarch_ablation.csv, fig11_microarch_ablation.svg}`
- **LASH-PAT（arXiv Nov 2026）**：
  - `scripts/lash_pat_builder.cpp`、`scripts/run_lash_pat_all.py`、`scripts/run_lash_pat_official_diff.py` → `results/lash_pat/{lash_pat_all_results.csv, lash_pat_table3_summary.csv, lash_pat_official_vs_custom_diff.csv, lash_pat_official_vs_custom_diff.svg, lash_pat_fig2_add_paths.svg, lash_pat_fig3_cost_fn.svg, lash_pat_fig4_throughput.svg, lash_pat_fig5_zll.svg, lash_pat_fig6_lul.svg, lash_pat_fig7_energy.svg, lash_pat_fig8_workload_proxy.svg, lash_pat_fig9_rt_vs_tp.svg, lash_pat_figs10_11_vc_ablation.svg}`
