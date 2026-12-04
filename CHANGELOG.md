# Changelog

All notable changes are recorded here. Entries describe user-visible
research, reproducibility, or governance changes and link to the relevant
phase gate where possible.

The P8.1 entry below is the historical local work-in-progress record. The
reviewed P8.2B branch was published without force and is now merged into the
renamed repository's remote `main` through PR #2.

## Unreleased

- Autonomous factor-research delivery: added an AST-checked factor DSL and
  bounded candidate miner; deterministic IC/ICIR, quantile, turnover/cost,
  decay, admission and append-only registry evidence; and a ResearchCharter
  loop with explicit freeze-before-test/OOS visibility.
- Added secret-free provider readiness at `/api/research/providers` and
  `/settings/providers`. User-owned credentials are referenced by environment
  variable/keychain name only; raw API-key values never enter the UI, logs,
  prompts, checkpoints, or HTML reports.
- Added factor research evidence to the server-owned workbench payload,
  keyboard-readable research page, and self-contained offline HTML report.
  The complete execution scope and release gates are in
  `docs/FINATHINK_AUTONOMOUS_EXECUTION_REPORT.md` and
  `docs/FINATHINK_AUTONOMOUS_VALIDATION.md`.

- P8.2B education and mathematics layer: added the six-unit flagship knowledge
  catalog, Crossref-audited literature metadata, precedence-aware MathML/LaTeX
  rendering, code/math/data traces, context-aware learning routes, typed
  widgets, local KaTeX CSS/fonts, scoped learning evidence, and `finathink`
  distribution/CLI identity while preserving `finahinking` imports.
- P8.2B final local gate: 332 Python tests passed with one environment skip,
  32 focused tests passed, frontend tests/build/performance passed, Crossref
  citation audit passed, and the clean wheel install passed. Browser-level
  assistive-technology verification remains explicitly unverified.
- Normalized experiment result fingerprints to 14 significant digits to avoid
  cross-platform NumPy floating-point noise. Dataset fingerprints and stored
  numeric result values remain unchanged; new regression coverage guards the
  stable-hash contract.
- Published the reviewed P8.2B commit on
  `codex/finathink-p82b-release` and merged it into `main` through PR #2;
  no force push or hosted deployment was used. The branch carries a
  non-destructive history bridge to the renamed repository's `main`.

- P8.2 local conditional checkpoint: added Finathink-owned research/market
  contracts with PIT-aware timezone validation, bounded parameter sweeps,
  deterministic ML fallback, ML/Parameter Lab routes, and a same-origin
  Lightweight Charts + ECharts bundle with a server-rendered table fallback.
- Added isolated capability records and smoke scripts for vectorbt 1.1.1
  (sandbox-only) and Qlib 0.9.7 on Linux/amd64 Python 3.12 (in-memory
  LightGBM/OOS smoke only). QMT remains a disconnected, read-only,
  token-bounded bridge boundary with no order/account methods.
- Added P8.2 reference, architecture, security, performance, dependency, UI,
  QMT, Qlib, vectorbt, and final validation records. Browser-level E2E,
  native Qlib provider/PIT data, live QMT, and optional-license admission are
  explicitly deferred; P8.2B is recorded in the education final validation
  report.
- P8.1 product polish: added a shared responsive shell with Home, Events,
  Explore, Knowledge, Quant, Strategy Lab, Workspace, Inspector context,
  semantic status tokens, actionable empty/error states, progressive knowledge
  depth, staged research language, and reduced-motion-aware launch frames.
- Added the two user-provided Finathink launch assets under `site/assets/` and
  packaged optimized copies for the local application. The animation is a
  finite CSS crossfade/gradient welcome cue, not a financial chart.
- Recorded the actual canonical GitHub audit: authenticated remote is healthy
  with successful CI and a published `v1.3.0`, but local and remote histories
  are unrelated. No force push, silent overwrite, or false public-beta claim
  was made.
- Repaired the optional-quant import-boundary test to run in a fresh
  interpreter, removing order dependence in the `.venv-quant` full suite.
- Prepared the P8 public-beta distribution surface: source-install quickstart,
  public contribution contracts, privacy/security/limitations documentation,
  issue templates, CI and release workflow definitions, and reproducible P8
  gate evidence. A GitHub release is not claimed until a maintainer publishes
  the tagged artifact.

## 0.4.6 - 2026-12-03

- 新增回撤与恢复研究。沿用收益实验或滚动重选的冻结记录，逐期查看组合、基准和相对财富从前高下跌、触底和收复的过程。
- 公开算例提供美国十行业 240 个持有月的离线报告与独立核算记录。安装验收覆盖从 v0.4.5 升级、恢复旧档案，以及在两台机器上重做同一研究。[安装和复核步骤](docs/INSTALL_FIRST_REPORT.md)

## 0.4.5 - 2026-12-02

- 新增滚动重选。可从一份已冻结的候选研究回看当时可用的共同月份，定期重选策略，并与最初入选方案及市场基准比较。逐次决定记录入选者、换选成本和持有期覆盖。[滚动方法与公开算例](docs/ROLLING_SELECTION.md)
- 发布附件提供可离线阅读的美国十行业回顾报告，以及可在空白工作区复算的合成档案。升级工具保留 v0.4.4 的候选研究，可从旧档案直接发起滚动重选。[安装、升级与复核](docs/INSTALL_FIRST_REPORT.md)

## 0.4.4 - 2026-12-02

- 新增候选策略比较。可在同一组训练日期比较 2 至 20 个候选，核对整组 White Reality Check 和各候选 Holm 校正结果，冻结选择后逐期追加留出收益。
- 支持自带收益 CSV 和 French 美国十行业、市场月表。留出期可直接进入收益证据实验室，完整档案可跨工作区复核并导出离线报告。[方法与公开算例](docs/STRATEGY_SELECTION.md)

## 0.4.3 - 2026-11-30

- 收益证据实验支持用同一份组合收益表估计相对基准收益的不确定性、逐项核对因子贡献，并按历史窗口回测尾部损失。
- 因子表报告全样本敞口、稳健标准误和固定早期系数的留出误差。公开 French 组合的 300 个月结果已用 statsmodels 独立复算。[因子方法与参考数值](docs/research/return-attribution-method.md)
- 收益研究可保存后重新打开，导出的研究记录可在另一工作区逐项复核。

## 0.4.2 - 2026-11-29

- 研究想法可以冻结为带证据与失效条件的 Pitch，按五种决策来源分别核对后续交易日的表现。
- 研究实作课用可替换数据练习动量因子复算、开源均线策略、公告后收益、机构披露和六个人物研究主题。
- CSV 自动识别列名，文件选择可以撤回。研究页按任务展开输入，共用键盘反馈、颜色主题与减少动态效果设置。

## 0.4.1 - 2026-11-29

- CSV 行情支持中文与自定义列映射，确认预览后生成与同内容 JSON 一致的行情快照。
- 筛选结果可继续做逐窗排名后验检验。纸面持仓可对比指定基准，并按同一观察区间分解相关性和波动贡献。
- 研究包收录所选实验、其来源链与冻结行情，可在干净工作区逐项复算并恢复。[阶段计划与验收](docs/superpowers/plans/2026-11-29-phases-41-45.md)

## 0.3.0 - 2026-11-29

- 新增中文研究能力矩阵与多标的行情导入。可按问题找到研究入口，先检查数据覆盖，再冻结行情。
- 同一份快照可做动量、低波动和流动性横截面筛选，并把选中的标的带入含现金的组合，核对尾部损失、逐项归因与反向压力。
- 可显式调用本机模型解释冻结材料，按通道核对真实回执。两种定量实验都可保存、比较、复算和下载离线 HTML。

## 0.2.9 - 2026-11-28

- 新用户从「第一份研究报告」选择离线示例、自有行情文件或已保存的数据连接，核对研究范围后生成、打开并下载 HTML。
- 工作区维护命令支持单独校验备份和在新目录升级旧工作区。发布流程分别在 macOS 与 Linux 安装同一份 wheel，核对升级及恢复前后的历史报告和连接配置。
- 试用者可在本地自愿记录完成情况、遇阻环节和维护者协助情况，并自行导出匿名回执。[安装、升级与试用指南](docs/INSTALL_FIRST_REPORT.md)

## 0.2.8 - 2026-11-27

- 模型与 Codex 研究台支持按角色预览发送材料，核对模型与预算后授权单次研究。任务记录分别展示传输状态、用量、原始证据匹配与需复核的观察。
- Codex 可以领取已授权的冻结任务，回传带证据引用和否证条件的纸面研究方案。手动文件交接与执行器共用任务归属、类型和内容摘要校验。重启后可查询回执。[研究台使用指南](docs/MODEL_CODEX_WORKBENCH_GUIDE.md)

## 0.2.7 - 2026-11-27

- 纸面策略使用固定顺序计算收益、波动率和资产共线性，同一组冻结输入在 Linux 和 macOS 上可接受同一份原始策略、验证方案与学习审批指纹。
- 发布前将 Linux 构建的 wheel 和六份示例传到独立的 macOS 环境，核对研究包、逐项复算回执和归档报告的 SHA-256。使用步骤见[研究迁移与复现指南](docs/RESEARCH_REPRODUCTION_GUIDE.md)。

## 0.2.6 - 2026-11-26

- 研究对比工作台支持选择已发表的数据和工作流材料。在新工作区可以重算普通研究、已冻结并发表的因子测试、策略账本和策略验证室结果。
- 方法交接产生的因子提案，在验证和冻结测试均发表后，可携带当时接受的 DSL 公式、逐时点字段和方法清单，在新工作区用原费用、切分和代码版本逐项重算九步结果。外部提案的生成过程只作归档。
- 已批准的普通学习对照和策略政策对照可以携带审批记录，在同一组冻结输入上重新执行两个版本，核对原始观察、政策指纹、各侧产物与差值。
- 复算回执逐项记录覆盖、版本、差异与依赖；原有 v1 研究包继续可读。操作步骤见[研究迁移与复现指南](docs/RESEARCH_REPRODUCTION_GUIDE.md)。

## 0.2.5 - 2026-11-25

- 新增策略验证室。可从已发布纸面账本冻结参数网格、三个滚动样本外窗口、费用、滑点和成交量上限，并在后台复跑和保留各窗结果。
- 策略报告现可核对原账本的持仓、现金、公司行动、费用、滑点、行业与因子覆盖、压力情景和有界权重。网页与离线 HTML 共用相同证据。
- 研究记录、解释、复现包和差异对比可识别验证任务，追溯原始策略与冻结方案。

## 0.2.4 - 2026-11-25

- 研究图册提供总览、可交互的证据图、双窗口动量实验和逐期账本复盘。界面与新导出的离线 HTML 采用纸张色和松绿配色。
- 股票、ETF 与混合纸面策略可观察已结算的可比窗口，审核有作用范围与生效时间的政策，核对原始策略与批准版本的冻结复跑。
- [图册与结算指南](docs/STRATEGY_SETTLEMENT_ATLAS_GUIDE.md) · [界面规范](DESIGN.md)。

## 0.2.3 - 2026-11-24

- 多候选因子研究按问题与反例组织公式，预览时显示去重、方向、费用、字段和试验预算。
- 后台保留全部登记候选并提供评分、排序和全家族 Holm 校正。冻结候选后可读取一次保留测试，并按确切范围记录公式研究审核。
- 工作台和离线 HTML 报告展示候选来源、试验结果和冻结证据。

## 0.2.2 - 2026-11-24

- 研究面板支持用已保存的 API 连接获取原始行情和规则附件，预览字段的时点覆盖后保存并复用。
- 已保存面板可进入因子定义、因子评分、策略和自然语言研究。后台报告保留面板指纹。
- 行情可在保留历史快照的前提下追加新日期。财务附件保留公告和修订时刻。

## 0.2.1 - 2026-11-13

- 已保存的用户快照可直接用于收盘动量或收盘均值回归的样本外检验。报告记录公式、输入和结果指纹，可在原工作区复跑。

## 0.2.0 - 2026-11-11

- 中文量化研究工作台统一检索 206 个独立对象，提供 12 条已验收的研究路径。
- 自然语言研究支持数据就绪检查、冻结计划、五类分析师、经理综合、显式模型授权和离线证据报告。
- 因子定义库收录十个家族的 80 个独立公式，支持时点面板、预登记验证、稳健性评分和冻结样本外测试。
- 12 个策略模板和 12 条风险规则接入股票与 ETF 统一纸面账本。研究池记录五类决策来源及冻结窗口观察。
- 来源更新按文件比较和审核。历史证据随报告保留，安装验收覆盖备份恢复和索引重建。
- 使用入口见 [量化知识与研究工作台指南](docs/QUANT_KNOWLEDGE_GUIDE.md)。验收基线与后续安排见 [阶段 29–35 规划](docs/FINATHINK_ROADMAP_PHASE_29_35.md)。

## 0.1.0 - 2026-10-03 (source candidate; no GitHub release published)

- Prepared the governed P0–P7 research foundation and local-first P7.5 product
  direction as a `0.1.x` source-beta line. The package does not execute trades
  or provide investment advice.

- Added P7 private continuity: an owner-scoped knowledge graph, explainable
  mastery evidence, learning/research/strategy history, explicit fingerprinted
  projections, and room-scoped evidence-linked posts/comments.
- Added additive migration 003, a parameterized SQLite adapter, P7 vertical
  slice tests, independent A–J review documents, and a P8 readiness report.
- Repaired P6.6 threshold/rank/window/configuration semantics and explicit
  panel-paper behavior. No plugin, broker SDK, or live execution path was added.

- Revalidated and hardened the P0–P3 research foundation (historical): all role contracts
  are governed, the build backend is pinned, ECB provider failures fail closed,
  and feature/factor edge cases are tested. No plugin or research integration
  was installed.

- Added governed P0–P4 research infrastructure, including data provenance,
  feature/factor evaluation, deterministic ResearchRun execution, and local
  JSON persistence.
- Recorded all gates as passed; the project is waiting for human review before
  any P5 scope is considered.
- Added the P4 final architecture review, deferred provenance improvement
  proposal, P5 gate design, and P5 dependency comparison. These documents do
  not implement P5 or install P5 dependencies.
- Added the P4 architecture freeze, philosophy review, P5 readiness review, and
  explicit dependency decision. The repository remains stopped at P4 awaiting
  human approval for P5.
- Completed the P4.5 Research OS validation across architecture, ResearchRun,
  experiment lifecycle, provenance, quantitative validity, user workflow, P5/P6,
  future agent boundaries, and dependencies. P4 remains frozen; P5 remains
  unimplemented pending human approval.
- Began the approved P5 Quant Engine Foundation with component admission,
  dependency policy, and a P5-specific gate review. The runtime remains
  research-only and keeps external quant dependencies out of the core runtime.
- Completed the P5 Quant Engine Foundation with domain contracts, an in-house
  deterministic backtest engine, evaluation/risk metrics, portfolio validation,
  a ResearchRun-linked vertical slice, and lazy optional adapter seams. P6 is
  held for human approval.
- Admitted `statsmodels==0.15.0` only in the isolated `.venv-quant` adapter
  sandbox, with a clean dependency check and normalized OLS smoke result; the
  project manifest remains unchanged.
- Completed P5.5 stabilization: frozen Finahinking-owned quant contracts,
  validity/OOS metadata, explicit realism warnings, and the deterministic
  cross-sectional momentum vertical slice. Gate A passed and P6 was authorized.
- Completed P6 guided quant research and learning: typed task classification,
  explicit hypotheses and assumption review, plan-bound tool gateway, grounded
  explanations, predict → reveal → explain, learning cards, minimal learning
  state, and an isolated regression-learning workflow. The project stops at
  the P6 Gate Review; P7 remains waiting for explicit human approval.
