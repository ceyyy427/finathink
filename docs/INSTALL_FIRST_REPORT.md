# Finathink 安装、升级与第一份研究报告

在 macOS 或 Linux 准备 Python 3.11 或以上版本。下面的命令使用 v0.4.6 发布包，可在任意新建的工作目录执行。研究数据和报告保存在你指定的本机工作区。

## 安装并启动

1. 从同一发布页下载 `finathink-0.4.6-py3-none-any.whl` 和 `SHA256SUMS` 到同一文件夹，在该文件夹打开终端。[GitHub 发布附件](https://github.com/ceyyy427/finathink/releases/tag/v0.4.6)
2. 在 macOS 执行 `shasum -a 256 finathink-0.4.6-py3-none-any.whl`，在 Linux 执行 `sha256sum finathink-0.4.6-py3-none-any.whl`。将结果与 `SHA256SUMS` 中该 wheel 的一行核对。
3. 执行下面的命令。首次安装时 pip 会获取运行依赖，之后可在本机离线研究。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install ./finathink-0.4.6-py3-none-any.whl
python -m pip check
finathink --offline --db "./workspace/app.sqlite3" --port 8765
```

保持终端运行，在浏览器打开首份报告页。下次启动仍使用同一个数据库路径。终端按 Ctrl+C 可关闭服务。[打开本机首份报告页](http://127.0.0.1:8765/start)

## 从数据到第一份报告

- **先走一遍示例。** 在首份报告页选择离线示例，生成 SAMPLE 快照。核对标的、日期与研究问题，查看就绪检查后提交。任务完成时可以打开和下载 HTML。把下载文件存到本机，关闭服务后仍可阅读。
- **使用自己的行情文件。** 在文件入口选择单个标的的 JSON，核对来源、价格币种、成交量单位、复权口径、取得时间和实际可用时间。导入后核对记录数、标的、截止日及快照指纹，再提交研究。发布附件 `first-report-prices.json` 是公开的合成行情，用来练习文件格式。文件入口显示的 CAPTURED 表示从使用者提供的输入取得快照。数据来源仍以你填写的说明为准。
- **使用已保存的数据 API。** 在「数据接口」保存自己的 HTTPS 地址、认证引用及字段映射，返回首份报告页选取连接并显式获取行情。数据请求使用你的授权。两条离线体验都使用本地研究流程。[本机数据接口](http://127.0.0.1:8765/settings/data-connections)

阅读报告时先看数据区间、可用时间和来源，再看收益、回撤与限制。研究任务页保留历史任务和报告链接。[本机研究任务](http://127.0.0.1:8765/research/jobs)

| 遇到的情况 | 可以怎么继续 |
| --- | --- |
| `python3 -m venv` 失败 | 用 `python3 --version` 检查版本。部分 Linux 发行版将 venv 单独打包，可安装与解释器版本匹配的 venv 包后重试。 |
| 浏览器打不开本机页面 | 检查启动终端是否仍在运行。端口占用时用 `--port 8766` 再启动，并把链接中的端口改为 8766。 |
| 行情文件被拒绝 | 按提示检查记录字段、标的、价格、日期及时区，对照发布附件中的 JSON。修正输入后重新导入。 |
| 页面刷新或服务重启 | 使用先前的数据库启动，回到同一个任务链接或从研究任务历史打开，查看原任务状态。 |
| 校验备份失败或输出位置已存在 | 保留原工作区和现有备份。检查存储空间、归档来源和新目标名称，再次校验或从另一份完整备份恢复。 |

## 从 v0.4.5 升级已有工作区

先等研究任务和已领取的外部执行结束，处理尚在有效期内的交接授权，然后关闭原应用。升级在新目录运行迁移。示例假设原数据库位于 `./workspace/app.sqlite3`，请替换成自己的路径。父目录应已存在，备份文件名和目标目录名都要选新的。

```bash
source .venv/bin/activate
python -m pip install --upgrade ./finathink-0.4.6-py3-none-any.whl
finathink-state upgrade --db "./workspace/app.sqlite3" --backup "./before-upgrade.zip" --to "./workspace-v046"
finathink-state verify --archive "./before-upgrade.zip"
finathink --offline --db "./workspace-v046/app.sqlite3" --port 8765
```

升级后打开一份旧报告，在任务详情核对原快照指纹，并在数据接口页核对已保存配置。需要证实报告逐字节相同时，分别下载升级前后的 HTML，用上述 SHA-256 命令比较。确认后将 `workspace-v046/app.sqlite3` 作为以后启动的数据库。若出现「输出已写到……目录同步失败」，先查看提示中的位置并校验已有归档，保留原工作区，待磁盘恢复正常后再选择新的输出位置。原目录保留，可用原版本重新打开。若已生成备份而迁移未完成，也可从该备份恢复到另一个新目录。

若已用 v0.4.5 保存滚动重选或收益证据，升级后打开原档案，进入回撤与恢复，按所选路径核对峰值、谷值与恢复日期。若旧工作区保存了候选比较，升级后从候选研究历史打开原档案，核对训练截止与入选策略。可以从该研究进入滚动重选，设置回看月数、持有月数及每次换选的假设成本，比较逐期重选与原冻结方案的表现。[本机候选研究历史](http://127.0.0.1:8765/research/strategy-selection)

## 日常备份和恢复

先关闭应用，再执行维护命令。下例从升级后的工作区备份，然后在一个尚不存在的目录中恢复。

```bash
finathink-state backup --db "./workspace-v046/app.sqlite3" --output "./research-backup.zip"
finathink-state verify --archive "./research-backup.zip" --json
finathink-state restore --archive "./research-backup.zip" --to "./workspace-restored"
finathink --offline --db "./workspace-restored/app.sqlite3" --port 8765
```

备份含主数据库、相邻连接与模型配置引用，以及同级 `artifacts` 中的快照和报告。请将归档作为私人研究资料保管。迁移到另一台机器后，按原引用名称设置相应的环境变量或系统凭证。新版维护工具也可校验和恢复 v0.4.5 生成的归档。

## 自愿参加首份报告试用

正常使用无需参加试用。愿意参加的用户可先在本机试用页确认同意，再按引导提交一次研究。页面可在本地生成匿名回执，记录是否拿到报告、成功报告的数据模式与发布指纹、遇阻环节，以及是否请维护者改过数据或代码。安装或启动时已遇阻，可下载发布附件 `first_report_blocker.html`，直接在浏览器中打开并记录该次经历。打开表单以及导出文件都在本地完成，是否交给试用组织者由本人决定。[本机自愿试用页](http://127.0.0.1:8765/start/trial)

组织者为每位已确认授权的试用者保留一个匿名编号，在 `participants.txt` 中每行写入一个由 32 位小写十六进制字符组成的编号。同一人重试时沿用原编号。把本人同意提交的回执放在私有目录中，在装好 Finathink 的环境运行汇总。回执是参与者本地导出的未签名观察，真人参与资格由组织者逐一确认。汇总时一并保留先前的安装阻断、失败记录和未完成记录，按人数检查「至少 5 人参加，其中至少 4 人无需维护者改数据或代码即可完成」的目标。

```bash
python -m finahinking.first_report_trial aggregate --roster participants.txt ./receipts/*.json
```

## 核对本次发布证据

发布附件 `finathink-return-evidence-example.json` 是由安装版导出的合成收益研究。在实验室的档案复核入口选择这份 JSON，可逐项比较本机复算与原始结果。`finathink-return-evidence-public.json` 列出公开 French 数据的来源、原始文件摘要和参考统计量。[本机收益证据实验室](http://127.0.0.1:8765/research/return-evidence)

发布附件 `finathink-strategy-selection-report.html` 可直接离线阅读。`finathink-strategy-selection-example.json` 是可在新工作区复核和恢复的合成候选研究。`finathink-strategy-selection-public.json` 保存十行业候选比较的整组检验、留出结果及空工作区复核回执。[重做这份候选比较](STRATEGY_SELECTION.md)

要核对定期换选的结果，下载 `finathink-rolling-selection-example.json`，在滚动重选页打开档案复核，选中该文件并复算。合成示例含 5 个持有窗口、60 个配对月和 1 次换选。恢复后可从研究历史重新打开。另两个发布附件 `finathink-rolling-selection-report.html` 与 `finathink-rolling-selection-public.json` 提供美国十行业的离线回顾报告、数据来源、整段收益与独立复算误差。[本机滚动重选](http://127.0.0.1:8765/research/selection-replay)

要查看一次完整的历史复盘，可以下载 `finathink-drawdown-report.html` 后离线打开。`finathink-drawdown-public.json` 记录原始档案编号、观测数、逐点核算误差及报告校验值。首次试用可从回撤与恢复页直接查看内置样例。[本机回撤与恢复](http://127.0.0.1:8765/research/drawdown-recovery)

同一发布页的 `install-macos.json` 和 `install-linux.json` 记录了 wheel 摘要、两条首跑报告、旧版实验复算、升级与恢复，以及 10,000 项检索耗时。两份回执的 `return_evidence` 记录 300 个月合成收益的样本量、留出误差和尾部突破次数。`rolling_selection` 记录旧档案生成的新研究、备份恢复后的报告摘要，以及两台机器分别复算同一份 Linux 导出档案的结果。`drawdown_recovery` 记录旧档案的路径摘要、恢复结果和 Linux 合成档案在两台机器上的核对结果。`first-report-browser.zip` 附有桌面、移动截图和浏览器测试结果。真人试用人数按授权回执单独统计。[GitHub 发布附件](https://github.com/ceyyy427/finathink/releases/tag/v0.4.6)

完成第一份报告后，可以用能力矩阵查找下一项研究。要把自己的股票与 ETF 一起比较，可从多标的行情导入进入筛选、组合压力与实验档案。[能力矩阵与实操指南](RESEARCH_CAPABILITY_MATRIX.md)
