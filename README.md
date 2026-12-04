# Finathink · 投研室

回到一个投资判断形成的那一天，你手里有哪些证据？Finathink 让你用当时可见的资料提出策略想法，再用后来的行情检验它。你可以在自己的电脑上研究股票和 ETF，核对每笔纸面成交与费用，把研究保存为可离线阅读的 HTML 报告。

[首份报告](#在本机生成第一份报告) · [能力矩阵](docs/RESEARCH_CAPABILITY_MATRIX.md) · [下载安装包](https://github.com/ceyyy427/finathink/releases/latest)

<picture>
  <source media="(max-width: 700px)" srcset="docs/images/momentum-replication-mobile.webp">
  <img src="docs/images/momentum-replication.webp" width="1000" alt="1927 年 1 月至 2026 年 9 月的动量因子复算日历。横向为年份，纵向为月份。短横、圆点和菱形分别代表与公布值相差 0、0.005 和 0.010 个百分点。">
</picture>

取 Kenneth R. French 数据库中大、小盘赢家组合的平均月收益，减去两个输家组合的平均月收益，就能重算美国市场的月度动量因子。上图的每个记号对应一个月。在这两份原表覆盖的 1,197 个月里，564 个月与公布值相同，580 个月相差 0.005 个百分点，53 个月相差 0.010 个百分点。在「研究实作课」打开「学术因子复算」，放入两份原始 ZIP，即可下载每个月的计算结果。[原始公式](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_mom_factor.html) · [原表来源与复算记录](docs/verification/research-experience-evidence.json)

## 在本机生成第一份报告

在 macOS 或 Linux 上准备 Python 3.11 或更高版本。从发布页下载以 `.whl` 结尾的安装包，放进一个新文件夹，在该文件夹打开终端。[获取安装包](https://github.com/ceyyy427/finathink/releases/latest)

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install ./finathink-*.whl
finathink --offline --db ./workspace/app.sqlite3 --port 8765
```

保持终端运行，打开「第一份研究报告」，点「准备内置样例」。核对标的与日期，再点「生成离线报告」。完成后选择「下载独立 HTML」，关闭服务后仍能阅读。下次用同一路径启动，就能找回这份研究。[打开本机首份报告](http://127.0.0.1:8765/start) · [Windows 与源码安装](docs/QUICKSTART.md) · [升级和备份](docs/INSTALL_FIRST_REPORT.md)

## 从两份年报开始

在「研究实作课」的「机构持仓与资金」中选择「用两份年报核对持股变化」。海康威视的两份年报披露，高毅邻山 1 号远望基金的期末持股从 **427,000,000 股**变为 **385,950,050 股**，减少 **41,049,950 股**。两张股东表能回答持股数量变了多少，现金净流量一栏则保留为空。[2023 年报第 148 页](https://static.cninfo.com.cn/finalpage/2024-04-20/1219703072.PDF#page=148) · [2024 年报第 146 页](https://static.cninfo.com.cn/finalpage/2025-04-19/1223153152.PDF#page=146)

点「带着问题进入 Pitch」，原始证据随问题一起保留。你可以用本地规则或自己的模型提出候选公式，在训练期选定后，再看它在留出期扣除费用后的表现。若手头只有价格，而问题需要持仓披露，报告会指出还缺哪类证据。[研究实作与 Pitch 指南](docs/RESEARCH_CAPABILITY_MATRIX.md#从实作课进入-pitch)

远期观察保留五种入选来源，分别是自动 Pitch、机器强因子、人工选择、AI 方法精选和牛散公开方法。名单冻结后，在第 1、5、20、60 个观察点回看入选依据与后续结果。未到期的窗口会继续等待，同一只标的的多个入选理由也能一起核对。[策略与研究池](docs/STRATEGY_TEMPLATE_GUIDE.md)

<details>
<summary>展开自动 Pitch 的因子检验流程</summary>

```mermaid
flowchart TD
    evidence["资料与可用日期"] --> train["训练期挑选候选公式"]
    train --> test["固定公式，在留出期核对扣费表现"]
    test -->|符合入选条件| follow["冻结入选依据，逐期观察"]
    test -->|出现反证或资料不足| review["归档原因，供下次研究核对"]
    classDef source fill:#e8eff6,stroke:#526879,color:#172e3d
    classDef experiment fill:#e1f3ef,stroke:#46766e,color:#153c35
    classDef observed fill:#e7f1de,stroke:#647849,color:#253a16
    classDef reviewable fill:#faecd8,stroke:#956c39,color:#4d3417
    class evidence source
    class train,test experiment
    class follow observed
    class review reviewable
```

</details>

## 选择你的研究问题

首页的能力矩阵收录了 **7 个领域、41 个研究问题**。如果手里已有数据，可以从 CSV、JSON 或自己的 API 接入。导入 CSV 时，系统会识别标准列，把有歧义的必需字段留给你确认。[能力矩阵](docs/RESEARCH_CAPABILITY_MATRIX.md) · [用户数据接口](docs/USER_DATA_API_GUIDE.md)

| 研究问题 | 可以核对的证据 |
| --- | --- |
| 一个因子换段行情还成立吗？ | 从 10 个家族的 80 个独立公式中选题，检查来源、换手、衰减、样本外表现和失败记录。[因子定义库](docs/FACTOR_LIBRARY_GUIDE.md) · [稳健性评分卡](docs/FACTOR_VALIDATION_GUIDE.md) |
| 扣掉费用后，策略还剩多少收益？ | 在同一段行情比较策略与基准，沿股票和 ETF 的纸面账本查到成交、滑点和费用。[策略验证室](docs/STRATEGY_VALIDATION_GUIDE.md) |
| 跑赢基准，证据有多强？ | 给同一段超额收益计算两种置信区间，用市场、规模和价值等因子解释组合收益，再逐月核对损失是否突破当时估计的阈值。[收益证据实验室与真实月表](docs/RETURN_EVIDENCE_LAB.md) |
| 十个方案里挑出的第一名，后来还领先吗？ | 2000–2019 年，美国公用事业组合在十行业中领先市场最多。冻结这个选择后，它在后五年的月均收益落后市场 0.492 个百分点。可以换成自己试过的全部策略，复算排名、整组检验和留出表现。[候选策略比较与十行业实证](docs/STRATEGY_SELECTION.md) |
| 如果每年重选一次，换来换去值得吗？ | 用同一张收益表比较定期重选、固定持有和市场。逐月查看持有谁、何时换选、费用从哪一期本金扣除，也能把计费后的路径接到收益证据实验室。[美国十行业的二十次年度决定](docs/ROLLING_SELECTION.md) |
| 赚到期末收益之前，中间要承受多少亏损？ | 查看组合、基准和相对财富的峰谷，逐期核对何时收复前高，以及哪些亏损截至期末仍未恢复。[回撤与恢复](docs/DRAWDOWN_RECOVERY.md) |
| 组合的风险集中在哪里？ | 带入已有持仓，查看各项资产对波动的贡献，再比较市场冲击下的损失。[组合风险实作](docs/RESEARCH_CAPABILITY_MATRIX.md#从持仓到相对收益与波动贡献) |
| 一则金融事件或一条人物线索能说明什么？ | 对齐公告时间与行情，区分隔夜跳空和公告后的价格变化。研究人物时可以逐条核对署名原件、席位记录和转述。[事件与人物实作](docs/RESEARCH_CAPABILITY_MATRIX.md#从实作课进入-pitch) |
| 几位分析师为什么得出不同判断？ | 基本面、技术、情绪、新闻、学习五类分析师分别引用材料，研究经理汇总分歧。接入自己的模型或 Codex 时，可以先预览本次材料。[模型与 Codex 研究台](docs/MODEL_CODEX_WORKBENCH_GUIDE.md) |
| 换台电脑，能算回同一个结果吗？ | 打包冻结数据、公式与附件，在干净工作区复算，逐项对照原报告和差异。[跨工作区复现](docs/RESEARCH_REPRODUCTION_GUIDE.md) |

## 看一份研究怎样留下记录

![Finathink 的四个研究视图。总览定位实验，证据页追到原始行情，因子页展示动量公式，复盘页对照纸面策略与基准。](docs/images/research-atlas.webp)

从「证据」查看一条收盘价何时可用，在「因子实验」对照公式和计算窗口，再到「研究记录」逐日核对纸面净值。图中为内置示例。自己的实验会保留数据快照、参数和报告，方便日后回到同一次计算。[研究图册与账本复盘](docs/STRATEGY_SETTLEMENT_ATLAS_GUIDE.md)

<details>
<summary>更多研究指南与项目资料</summary>

- **量化学习**。从 12 条中文学习路径选择主题，用手算例题、公式和反例检查理解。[中文量化知识库](docs/QUANT_KNOWLEDGE_GUIDE.md) · [开源方法与出处](docs/SOURCE_INTAKE_GUIDE.md)
- **因子策略工作台**。从数据时点、因子和信号查到仓位、风控与纸面执行。[工作台指南](docs/FACTOR_STRATEGY_WORKBENCH_GUIDE.md) · [验证记录](docs/FACTOR_STRATEGY_WORKBENCH_VALIDATION.md)
- **复盘与学习审核**。用已结算结果提出修改，在同一份输入上复跑原版本和新版本。[复盘与版本对照](docs/PHASE8_LEARNING_REVIEW_GUIDE.md)
- **参与金融研究工具开发**。查阅数据字段约定、后台任务恢复机制和项目贡献流程。[时点面板与算子](docs/PANEL_RESEARCH_GUIDE.md) · [研究运行时](docs/RESEARCH_RUNTIME_GUIDE.md) · [贡献指南](CONTRIBUTING.md) · [MIT 许可证](LICENSE)

</details>
