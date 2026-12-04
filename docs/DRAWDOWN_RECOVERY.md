# 最大亏损和最长等待，是两段不同的经历

2005 年初，每 100 美元按既定规则在美国十个行业组合之间重选，到 2024 年末变成 850 美元。持有人在 2021 年 11 月创下一个前高，随后用了 13 个月跌到谷底，又用了 24 个月才收复本金的这次回撤。全期最深的一次亏损为 **57.74%**。而整段研究中，等待收复时间最长的一次有 **72 个月**。[三条路径的离线决策摘要](verification/drawdown-public.html) · [原研究中的选取规则与换选成本](ROLLING_SELECTION.md)

| 2005–2024 年的观察路径 | 最大回撤 | 前高 → 谷底 | 首次收复前高 | 2024 年末距历史前高 |
| --- | ---: | --- | --- | ---: |
| 计入换选成本的重选组合 | 57.74% | 2021-11 → 2022-12 | 2024-12 | 0.00% |
| 一直持有最初选中的能源行业 | 64.74% | 2014-06 → 2020-03 | 2022-03 | 10.48% |
| 重选组合相对固定能源的财富 | 79.74% | 2020-10 → 2022-12 | 截至期末仍在水下 | 51.17% |

第三行衡量每一元基准财富对应多少组合财富。2020 年 10 月，这个比值达到前高。到 2022 年 12 月，比值只剩此前高点的约五分之一。2024 年末，组合本身已创新高，相对能源行业的历史领先幅度仍有一半以上尚待收复。[精确数值与复核记录](verification/drawdown-public.json)

## 用自己的收益记录

1. 在「研究能力矩阵」搜索「回撤」，打开「亏得最深的一段，花了多久回到前高？」。默认展示三年合成月收益，可切换组合、基准和相对财富三条路径。键盘可以直接切换，下载的 HTML 也能离线操作。[打开本机工作台](http://127.0.0.1:8765/research/drawdown-recovery)
2. 有自己的月度或逐期简单收益表时，选择「用自己的收益表研究」。输入组合收益和可选基准收益，例如 1.5 表示 1.5%。生成收益证据后，打开「查看这份收益的回撤与恢复」。已有的滚动重选研究也提供直达入口。
3. 查看图下的历次回撤，按日期核对前高、谷底、首次收复和最后一次观察。完整报告附逐期回撤读数。分享摘要只保留各路径的指标与回撤历程。
4. 在新工作区，从「收益证据实验室」或「滚动重选」恢复原档案，再在「回撤与恢复」导入回撤结果 JSON 并复核。合成样例可以直接复核。报告中的来源指纹和方法版本说明结果对应哪份资料和算法。

## 数字怎样算

每个连续段从一单位本金起算。每一期乘上「1 加本期简单收益率」得到财富，当前财富除以此前最高财富，再从 1 中减去此比值，即为回撤。报告用正的百分数表示深度。前高相同的多个日期取最后一次，谷底并列取第一次。恢复日为首次重返或超过原前高的观测日。峰到终点的历时包含收复那一期，水下期数只数财富严格低于前高的观测。[PerformanceAnalytics 的几何回撤定义](https://search.r-project.org/CRAN/refmans/PerformanceAnalytics/html/findDrawdowns.html)

相对路径先将组合财富除以基准财富，再跟踪这个比值的前高。组合缺少基准的日期仍可研究自身回撤。月频记录缺月、明确标记新连续段或本路径缺收益时，图线在边界处断开，仍在水下的旧段标为资料中断。段首第一期就亏损时，报告把前高标为「该段期初」。连续段内本金损失 100% 后，后续正收益仍作用于零本金。分母归零时，相对财富留空。直接从滚动研究进入会沿用各路径可得的收益。从收益证据进入会沿用那份档案已冻结的样本、时点和配对筛选。

本案例使用 French 数据库 202609 版的月度市值加权行业组合与市场收益，以 2000–2004 年作为首个训练窗口。每年末选择此前 60 个月平均超额收益最高的行业，从次月开始持有一年。每次换选按期初本金计入 10 个基点的假设成本。数据是这一版原表的历史回顾。[French 美国十行业组合的构造说明](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_10_ind_port.html)

## 独立复算

在源码目录安装项目依赖，下载行业和市场两份原始 ZIP 后执行以下命令。脚本从原表的十进制数构造有理数财富序列，独立逐月核对 720 个读数和每次回撤的日期与历时，再到空工作区恢复并比较两份 HTML。[行业月表 ZIP](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/10_Industry_Portfolios_CSV.zip) · [市场月表 ZIP](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip) · [核算脚本](../scripts/check_drawdown_public.py)

```bash
python scripts/check_drawdown_public.py \
  --industry 10_Industry_Portfolios_CSV.zip \
  --market F-F_Research_Data_Factors_CSV.zip \
  --output drawdown-check.json --report drawdown-summary.html \
  --local-report drawdown-full.html
```

本机 JSON 接口为 `GET /api/research/drawdown-recovery`。传入 `return_ref` 或 `replay_ref` 可选择已保存的来源，省略时使用合成案例。同一路径下的 `/report` 返回完整 HTML，可用 `view=summary` 读取分享摘要。将导出的结果作为 `document` 发往 `POST /api/research/drawdown-recovery/verify` 并携带本机会话的 `_csrf`，可得到独立重算项数与差异路径。
