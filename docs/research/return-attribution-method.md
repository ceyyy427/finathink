# 收益因子归因与独立复核

组合收益和因子按同一期对齐，单位均为简单收益百分点。每期以组合收益减去已提供的无风险收益为因变量。市场列 `mkt_rf` 已经扣除无风险收益，规模、价值、盈利、投资和动量列分别使用已实现的多空组合收益。各因子敞口表示对应因子变动一个百分点时，模型解释的组合超额收益变动幅度。截距和各敞口乘以相应因子样本均值，加上平均残差，可以逐项核对样本平均超额收益。[French 因子构造说明](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/f-f_5_factors_2x3.html)

| 模型 | 使用的因子 | 原始研究 |
| --- | --- | --- |
| CAPM | 市场超额收益 | [Jensen（1968），基金绩效的市场调整截距](https://doi.org/10.1111/j.1540-6261.1968.tb00815.x) |
| FF3 | 市场超额收益、规模、价值 | [Fama 与 French（1993），股票收益共同因子](https://doi.org/10.1016/0304-405X%2893%2990023-5) |
| Carhart 四因子 | FF3 加动量 | [Carhart（1997），共同基金绩效持续性](https://doi.org/10.1111/j.1540-6261.1997.tb03808.x) |
| FF5 | 市场超额收益、规模、价值、盈利、投资 | [Fama 与 French（2015），五因子定价模型](https://doi.org/10.1016/j.jfineco.2014.10.010) |

自动选择按照 FF5、Carhart 四因子、FF3、CAPM 的固定顺序，检查按时可用的训练行。每个候选模型都要求同一期组合、无风险收益和全部所需因子同时齐全，样本量多于参数数，且因子设计矩阵满秩、条件数合格。按顺序取首个符合要求的模型，并记录各候选的完整行数和未入选原因。若只有训练截止日以后发布的归档可用，系统仍能按全样本覆盖计算描述性归因，留出检验显示缺少当时可用的训练资料。选定模型后，仅使用同一期组合、无风险收益和全部所需因子均有数值的行。报告列示逐列缺失数量，完整观测须多于待估参数数。对含截距和标准化因子的设计矩阵检查秩和条件数，缺秩或条件数超过 $10^8$ 时报告敞口无法精确区分。超额收益恒定时，回归仍能估计截距，$R^2$ 显示为空。

全样本表描述历史平均收益。留出检验先按原始日期固定前 80% 为训练段，取整向下，再分别筛选完整观测。训练段提供发布时间时，只采用在训练段末日（UTC）结束前已披露且有时间戳的行。训练段没有发布时间时，检验记录为按日期排序的回顾。留出期将早期固定的敞口与当期已实现因子相乘，衡量因子表现实现后的解释误差。RMSE 使用百分点，留出 $R^2$ 以训练段平均超额收益作为固定参照。

标准误使用 Bartlett 权重和 Newey–West 协方差，滞后阶数采用 $\lfloor 4(n/100)^{2/9}\rfloor$，并乘以 $n/(n-p)$ 调整协方差。日历缺月、缺失行和输入段落边界都会切断滞后配对。每一阶实际使用的对数写入诊断，逐观测频率中的一阶表示相邻的一条观测。[Newey 与 West 原文](https://www.nber.org/papers/t0055) [statsmodels 带宽实现](https://www.statsmodels.org/stable/generated/statsmodels.stats.sandwich_covariance.cov_hac.html)

## 300 个月的独立复核

复核使用 French 数据库 202609 CRSP 版本。按 YYYYMM 联结 25 个市值与账面市值比组合中市值加权的 `SMALL HiBM`、美国研究因子和动量，固定选取 2000 年 1 月至 2024 年 12 月。CAPM、FF3 和 Carhart 采用三因子原表，FF5 采用五因子原表。两张因子表的 SMB 使用不同组合构造。原始文件列有数据库版本，未列逐期发布时间，因此本次计算使用回顾性日期排序。[组合构造](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/tw_5_ports.html) [原始数据与修订说明](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/data_library.html)

| 模型 | 月度截距（百分点） | 全样本 $R^2$ | 留出 RMSE（百分点） |
| --- | ---: | ---: | ---: |
| CAPM | 0.458286 | 0.539825 | 7.378786 |
| FF3 | 0.288947 | 0.859637 | 4.925708 |
| Carhart 四因子 | 0.295367 | 0.859717 | 4.950156 |
| FF5 | 0.262288 | 0.856294 | 4.991684 |

独立程序以 statsmodels 0.15.0 的 `OLS` 和五阶 Bartlett HAC（`use_correction=True`）复算系数、标准误和 $R^2$。另取 2000–2019 年 240 个月拟合，对 2020–2024 年 60 个月计算 RMSE 和相对训练均值的 $R^2$。四种模型的全部对照绝对差均小于 $2.1\times10^{-14}$。例如，FF5 的市场敞口为 0.932174，规模敞口为 0.986934，月度截距的 HAC 标准误为 0.113034 个百分点。

| French 原始 ZIP | 完整 SHA-256 |
| --- | --- |
| [25 个组合](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/25_Portfolios_5x5_CSV.zip) | `ec3a80f94edf98b730790e4fff4f30ed5f0a00494a665c20e15665f580e41557` |
| [三因子](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_Factors_CSV.zip) | `b03d39e4bb253dda0f14893db3b78e64b40b8d6549a0fc0fd4111dae84c98618` |
| [五因子](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Research_Data_5_Factors_2x3_CSV.zip) | `17d7a575e71d6764a70ddec3f8d887756c0eebf3a60f64d6ba95d2adde3fed26` |
| [动量](https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Momentum_Factor_CSV.zip) | `27ed60e5b2caa9ea334a261cddfa864a9926f6bf45e9677c95dfd835c5abb315` |
