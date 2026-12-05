# BookSim 芯粒路由实验

四个 3×3 芯粒连接到一张 6×6 interposer Mesh。每个芯粒有 3 条双向垂直链路，芯粒层共 36 个流量端点。两种策略共用同一拓扑，使用均匀随机流量、4-flit 包、4 个 VC 和每 VC 4 个 flit 的缓冲区。

- **DOR** 为每个芯粒固定一个网关，芯粒内和 interposer 内都按 X→Y 转发。固定网关取所选边界中度数最高的路由器。这是本实验定义的分层 DOR 基线。
- **LBDR** 按节点性能选择边界节点，用模拟退火做出站绑定，再枚举边界转向限制。以出站限制数优先、入站机会离散度次之来选方案，同分时优先保留绑定。本实验以允许的最短组合路径选择入站网关，同长时按节点编号选。生成器逐条检查物理链路，并验证两套路由各自覆盖 1,296 个有序端点对、全网信道依赖图无环。

在 Ubuntu 或 WSL 的 BookSim 工作副本根目录运行。需要 Python 3.10+、G++、Make、Flex 和 Bison。

```bash
make -C src -j4
python3 utils/chiplet_experiment.py --output chiplet-repeat \
  --rates 0.01 0.025 0.04 0.055 0.07 0.085 0.1 --seeds 1 2 3
```

如已安装 Matplotlib，可生成图表。延迟误差线为已收敛种子的样本标准差。

```bash
python3 utils/plot_chiplet_results.py chiplet-repeat/results.csv
```

本次 42 次运行的原始值在 `chiplet-results/results.csv`。两种策略在注入率 0.01 和 0.025 都收敛，LBDR 在 0.04 和 0.055 也达到 3/3 收敛，DOR 在这两档均未收敛。两者从 0.07 起均未收敛。扫描步长和 BookSim 的 500 周期延迟阈值限定了这个结果的精度。实验采用 BookSim 和自定义 DOR 基线，复现的是论文的路由设计与验证流程。

论文：[LBDR: A load-balanced deadlock-free routing strategy for chiplet systems](https://www.sciencedirect.com/science/article/pii/S0167926024000129)
