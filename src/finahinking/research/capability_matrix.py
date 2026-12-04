"""Question-first inventory of executable workbenches with their data and evidence contracts."""

import sqlite3
from html import escape
from unicodedata import normalize
from urllib.parse import urlencode

from finahinking.data.snapshot_store import SnapshotStore

from .lab_notebook import latest_by_kind, require_ref

DOMAIN = {"data": "数据准备", "factor": "因子研究", "strategy": "策略验证", "risk": "组合风险",
          "agents": "模型协作", "learning": "知识与复盘", "evidence": "证据复现"}

# Each row describes the public entry point and the observable evidence produced there.
_ROWS = (
    ("pitch", "factor", "一个研究想法如何形成 Pitch，并在五池中验证？", "一个可证伪的问题、冻结行情与当时的选择依据", "用因子引擎比较受控公式，在留出样本核对费用和反证，再按决策来源追踪远期表现。", "Pitch、因子评分、逐来源的到期与待观察记录", "规则生成与 AI 自动挖掘分别标明。", "/research/pitch"),
    ("academic", "learning", "怎样动手复现学术研究中的动量因子？", "月度小盘和大盘赢家、输家组合收益", "按公开公式重算动量组合收益，并与所给参考序列核对。", "逐月贡献、差值和复算结果", "学术复现练习记录自己的数据范围。", "/research/practice?lesson=momentum"),
    ("open-strategy", "strategy", "复刻一个开源均线策略，费用会改变结论吗？", "按时间排序的行情与交易费用", "重建开源策略库中的均线信号，核对信号、成交时点与净收益。", "逐期信号、费用与比较", "用所选时段的纸面数据练习。", "/research/practice?lesson=sma"),
    ("event", "learning", "公告后有没有超过市场的收益？", "事件日期、公布时间、标的与基准行情", "对齐公告与可观察窗口，核对事件驱动实证中的市场调整收益。", "事件窗、有效观察与累计异常收益", "结果由使用的基准与事件窗决定。", "/research/practice?lesson=event"),
    ("investor", "learning", "从牛散公开材料能验证什么？", "带来源和披露时间的材料", "逐项拆解公开行为、身份依据、可证伪假设与反证。", "牛散蒸馏证据练习、可继续研究的问题", "林园、陈小群、章盟主、赵老哥、炒股养家、冯柳可分别选择。", "/research/practice?lesson=investor"),
    ("holdings", "learning", "机构披露的持仓变化说明了什么？", "两期有发布日期、数量与单位的持仓披露", "在当时可见的材料中比较持仓，检查单位与资料覆盖。", "数量差、时点和限制", "机构资金行为练习区分持仓变化与实际成交。", "/research/practice?lesson=holdings"),
    ("first", "data", "怎样拿到第一份报告？", "一段单标的行情或内置样例", "检查可用时间、动量和回撤，生成独立 HTML。", "报告、来源和快照指纹", "合成和用户输入分别标明。", "/start"),
    ("intake", "data", "我手上这批行情够用吗？", "带时区、币种和成交量单位的多标的 JSON", "预览每个标的的行数与日期，核对后冻结。", "覆盖表和输入指纹", "每批最多 20 个标的、5000 行日频行情。", "/research/data-intake"),
    ("csv", "data", "怎样直接使用手上的 CSV 行情表？", "带开高低收量与两个时间的 CSV 文件", "识别中英文列、映射自定义字段，核对后冻结。", "逐标的覆盖、预览凭据与行情指纹", "1.5 MB、5000 行、20 个标的，可保留未知状态。", "/research/csv-intake"),
    ("feed", "data", "怎样接入自己的数据接口？", "接口地址、字段映射和所需凭证", "显式试连、映射并捕获已授权行情。", "连接回执和快照", "字段、权限与可取得区间由数据源决定。", "/settings/data-connections"),
    ("panel", "data", "哪些字段在研究当时已经可见？", "冻结行情、数据附件及面板定义", "对齐标的、日历、历史字段和可用时间。", "面板契约与附件指纹", "缺失字段和未知口径保留在面板中。", "/research/panels"),
    ("catalog", "factor", "哪些因子适合现有数据？", "研究问题、可用字段和因子分类", "检索定义、来源和可执行配方，查阅版本。", "定义、配方与来源记录", "可计算性和样本外有效性分别审核。", "/research/factor-library"),
    ("discovery", "factor", "研究假设怎样变成可检验的因子？", "中文假设、冻结面板与研究约束", "生成受控候选，核对数据要求并跟踪审核。", "候选、定义与检验记录", "假设需由本次样本检验。", "/research/experiments"),
    ("factor-test", "factor", "哪些信号稳健，何时发生衰减？", "因子版本与覆盖其输入的研究面板", "比较截面 IC、分组收益和跨窗稳定性。", "评分卡、窗口与有效样本", "样本不足的统计量保留缺数。", "/research/factor-suites"),
    ("screen", "factor", "同一时点哪些股票或 ETF 值得继续研究？", "同口径的多标的行情、截点与权重", "按动量、低波动和流动性排名，列出每项贡献。", "逐标的得分、排除理由与实验档案", "排名覆盖所选冻结股票池和样本窗。", "/research/screener"),
    ("forward", "factor", "筛选时排名靠前的标的，后来表现如何？", "已归档的排名参数、多期行情和观察截止时间", "逐窗重建当时可见的排名并检查后续收益。", "分组收益差、命中率、秩相关与未到期窗口", "等权分组，受冻结股票池与可交易覆盖约束。", "/research/rank-validation"),
    ("ledger", "strategy", "策略假设如何落到逐笔纸面账本？", "策略模板、面板、成本与风控规则", "模拟持仓和成交，归因费用、滑点与净值。", "逐笔账本与基准轨迹", "按冻结的执行假设模拟。", "/research/strategies"),
    ("walk", "strategy", "改变参数或时期会怎样？", "已有策略账本、训练与样本外窗口", "冻结参数，逐个窗口比较候选和样本外表现。", "窗口表、稳健区与费用明细", "仅使用各自训练窗选参。", "/research/strategy-validation"),
    ("stress", "risk", "这些持仓在同一次冲击中会损失多少？", "持仓权重、现金、逐标的冲击与币种", "汇总压力损益、集中度与每一项贡献。", "情景归因表与实验档案", "单币种静态情景，现金收益取零。", "/research/stress"),
    ("benchmark", "strategy", "我的持仓比指定 ETF 或股票多赚了多少？", "持仓、现金、同币种基准及共同报价", "逐段比较组合与基准，并按标的分解超额。", "分段收益、跟踪误差和超额贡献", "按固定权重模拟，现金计零收益。", "/research/benchmark"),
    ("selection-family", "strategy", "试过多个策略，第一名的优势还有多强？", "同频的全部候选和基准收益", "在共同训练日期同步重抽候选，检验整组并对单项 p 值做 Holm 校正。", "全部候选均值、整组检验和逐项校正", "整组证据覆盖已提交的 2 至 20 个候选。", "/research/strategy-selection#selection-input"),
    ("selection-holdout", "learning", "冻结入选方案后，后来的收益还能领先吗？", "冻结候选清单和新一期收益", "锁定训练截止与入选方案，按原规则追加观测。", "不变的训练指纹、留出期均值与置信区间", "披露时间为空的来源标为回顾资料。", "/research/strategy-selection#selection-input"),
    ("rolling-selection", "strategy", "定期重选，能比一直持有最初的方案更好吗？", "候选月收益表或已冻结的月度候选研究", "逐次用当时可用的共同月份排名，从次月观察实际持有路径。", "每次的选择与覆盖、逐月收益、固定持有和市场对照", "同一组 2 至 20 个候选，历史回顾和披露时点逐期标示。", "/research/selection-replay#replay-input"),
    ("switch-cost", "strategy", "换选成本达到多少，重选优势就会消失？", "同一份月度候选研究与每次换选的假设成本", "按实际变化扣减本金，用两条完整路径的终值反解临界成本。", "换选次数、计费前后本金和盈亏平衡基点", "成本为情景假设；资料齐全且临界值可辨认时给出数值。", "/research/selection-replay#replay-input"),
    ("return-uncertainty", "strategy", "跑赢基准的结果有多大抽样误差？", "相同区间的组合和基准收益", "按连续段估计 Newey–West 均值区间，和配对平稳区块自举相互核对。", "平均收益差、两套区间和样本覆盖", "以每个观测期的百分点计。", "/research/return-evidence#uncertainty"),
    ("return-attribution", "factor", "组合收益有多少能用市场、规模和价值等因子解释？", "组合、无风险利率与同频因子收益", "估计因子敞口，用早期系数解释留出期的已实现收益。", "截距、因子贡献、拟合度和留出误差", "报告资料版本、缺失和共线性。", "/research/return-evidence#attribution"),
    ("recovery", "risk", "亏得最深的一段，花了多久回到前高？", "冻结收益或滚动重选的持有期记录", "从每段期初本金逐期追踪高点、谷底和首次收复。", "组合与基准的水下曲线、回撤深度和恢复期数", "根据观察频率计期，资料中断单独标出。", "/research/drawdown-recovery"),
    ("relative-recovery", "risk", "相对基准的领先优势，何时回吐最多？", "同区间配对的组合和基准简单收益", "追踪组合财富与基准财富的比值，计算相对前高的回撤。", "相对财富的峰谷、恢复历程与资料覆盖", "基准本金为零时，相对财富缺少可定义的分母。", "/research/drawdown-recovery?track=relative#drawdown-paths"),
    ("return-coverage", "risk", "当时给出的损失阈值，后来被突破了几次？", "按期排列的组合收益和可选公布时点", "用此前的连续窗口逐次计算 VaR 和 ES，检验越界比例和聚集性。", "逐期预测、越界次数和覆盖率检验", "标明小样本与回顾性资料。", "/research/return-evidence#tail"),
    ("diversification", "risk", "持仓真的分散了吗？哪些标的贡献了波动？", "持仓权重、现金与共同可见报价", "用同一日期样本计算相关、协方差与波动贡献。", "相关矩阵、分散比和逐项波动贡献", "报告有效区间与样本数，保留负贡献与缺数。", "/research/diversification"),
    ("tail", "risk", "历史尾部损失有多大？多强的冲击会触及预算？", "共同可见行情、组合和损失预算", "计算经验 VaR、ES，求冲击倍率和可行边界。", "有效区间、尾部样本与预算求解", "历史统计的精度取决于共同观察数。", "/research/stress"),
    ("agents", "agents", "五类分析师分别依据什么？", "冻结快照、角色映射和授权材料", "预览角色证据、调用已配置的提供商并核对回传。", "材料清单、调用日志与经理综合", "按本次运行显示实际参与的角色。", "/research/model-workbench"),
    ("codex", "agents", "怎样把研究问题交给 Codex？", "冻结的问题、输入范围及已配置的执行器", "领取研究任务，回传方案并校验交接。", "交接记录与回传回执", "交接状态与回传校验分别记录。", "/research/model-workbench"),
    ("models", "agents", "自己的电脑能解释这份证据吗？", "公开样例或快照；已安装的本地模型", "用本机推理解释选定材料，或显式测试官方连接。", "通道、模型、材料摘要与运行回执", "本机推理和官方账户授权分别展示。", "/research/model-access"),
    ("casebook", "evidence", "怎样将一项研究交给另一工作区独立复核？", "选定实验、来源档案和原始冻结行情", "审阅导出范围，在新工作区逐份复算，再选择恢复。", "逐档案摘要、差异与复核状态", "每包一份冻结行情，包含所选实验的来源链。", "/research/casebook"),
    ("knowledge", "learning", "这个方法该怎样学，如何找反例？", "中文关键词、方法或学习主题", "检索量化知识、研究方法与学习路径。", "条目、示例与来源", "检索结果按收录资料范围给出。", "/knowledge"),
    ("review", "learning", "复盘结论能经得起下一次验证吗？", "已结算的纸面结果、复盘和审核意见", "版本化记录结论，并对照原始研究成对复跑。", "审核回执与成对研究结果", "影响研究规则的变更需审核。", "/research/learning"),
    ("pool", "learning", "怎样持续观察一组候选？", "冻结研究池、观察日和决策引用", "按日期保留观察并跟踪入池理由。", "研究池版本与观察记录", "以当次冻结的成员为准。", "/research/pools"),
    ("evidence", "evidence", "一项结论能追溯到什么材料？", "已归档研究、面板或受控附件", "核对报告、决策与原始证据引用。", "来源链和核查状态", "展示本工作区已归档的证据。", "/research/atlas/evidence"),
    ("reproduce", "evidence", "不同工作区能复现原来的研究吗？", "研究包、冻结输入和可复算版本", "导出研究包，在干净工作区还原并核对差异。", "包清单与逐项复算结果", "按对应研究类型和版本验证。", "/research/compare"),
    ("notebook", "evidence", "两次实验为什么得出了不同的结论？", "已保存的筛选或组合压力实验", "比较输入与逐项结果，用原快照复算并导出 HTML。", "内容指纹、差异与复算回执", "同类、同快照、同时点的数值提供可比差额。", "/research/notebook"),
)
_FIELDS = ("id", "domain", "question", "inputs", "method", "evidence", "scope", "href")


def catalog(query):
    if set(query) - {"q", "domain"} or any(len(v) != 1 for v in query.values()):
        raise ValueError("请使用一个搜索词和一个研究领域。")
    term = normalize("NFKC", query.get("q", [""])[0]).strip().casefold()
    domain = query.get("domain", [""])[0]
    if len(term) > 80 or (domain and domain not in DOMAIN):
        raise ValueError("请输入 80 字以内的关键词，并选择已有研究领域。")
    entries = [dict(zip(_FIELDS, row)) for row in _ROWS if not domain or row[1] == domain]
    found = [r for r in entries if all(fragment in (DOMAIN[r["domain"]] + " " +
             " ".join(r.values())).casefold() for fragment in term.split())]
    return {"schema": "finathink.capabilities.v1", "total": len(_ROWS), "count": len(found),
            "domains": DOMAIN, "capabilities": found}


def route(app, method, path, query, body):
    api = path.startswith("/api/")
    if method != "GET":
        return 405, "application/json", {"error": "能力矩阵支持读取。"}
    try:
        reference = query.get("snapshot_ref", [""])
        if len(reference) != 1:
            raise ValueError("请选择一份快照。")
        ref = reference[0]
        result = catalog({k: v for k, v in query.items() if k != "snapshot_ref"})
        context = None
        if ref:
            require_ref(ref)
            root = app.artifact_root / "snapshots"
            if not root.is_dir():
                raise FileNotFoundError()
            snapshot = SnapshotStore(root).load(ref)
            seen = snapshot.available_observations()
            context = {"snapshot_ref": ref, "as_of": snapshot.as_of.isoformat(), "mode": snapshot.mode,
                       "instruments": len({r.instrument for r in seen}), "visible_rows": len(seen),
                       "dates": len({r.timestamp.tz_convert("UTC").date() for r in seen}),
                       "tradable_rows": sum(r.suspended is False for r in seen)}
        recent = latest_by_kind(app)
        result["context"] = context
        for r in result["capabilities"]:
            k = {"tail": "stress"}.get(r["id"], r["id"])
            if k in recent:
                r["latest_experiment"] = "/research/notebook?ref=" + recent[k]
            if ref and r["id"] in {"screen", "stress", "tail", "models", "forward", "benchmark", "diversification", "pitch"}:
                r["href"] += "?" + urlencode({"snapshot_ref": ref})
            elif ref and r["id"] == "open-strategy":
                r["href"] += "&" + urlencode({"snapshot_ref": ref})
    except FileNotFoundError:
        return 404, "application/json", {"error": "工作区找不到这份冻结行情。"}
    except (OSError, sqlite3.Error):
        return 503, "application/json", {"error": "暂时无法读取工作区的行情与档案。"}
    except (ValueError, TypeError):
        return 422, "application/json", {"error": "请检查搜索词和领域。"}
    if api:
        return 200, "application/json", result
    current = query.get("domain", [""])[0]
    options = "".join(f'<option value="{key}"{" selected" if key == current else ""}>{label}</option>'
                      for key, label in DOMAIN.items())
    term = escape(query.get("q", [""])[0], quote=True)
    blocks = []
    for key, domain in DOMAIN.items():
        rows = []
        for r in result["capabilities"]:
            if r["domain"] != key:
                continue
            receipt = (f'<p><a href="{r["latest_experiment"]}">查看本工作区最近的实验档案</a></p>'
                       if "latest_experiment" in r else "")
            rows.append(f'''<article class="lab-capability"><h3><a href="{escape(r['href'], quote=True)}">{r['question']}</a></h3>
<p>{r['method']}</p><details><summary>所需数据与证据</summary><dl><div><dt>需要</dt><dd>{r['inputs']}</dd></div><div><dt>可核对</dt><dd>{r['evidence']}</dd></div></dl><small>{r['scope']}</small></details>{receipt}</article>''')
        if rows:
            blocks.append(f'<section class="lab-domain"><h2>{domain}</h2><div>{"".join(rows)}</div></section>')
    context_html = (f'<p class="lab-note">当前快照 · {escape(context["mode"])} · 截至 {escape(context["as_of"])}，'
                    f'共有 {context["instruments"]} 个可见标的、{context["dates"]} 个观测日、{context["visible_rows"]} 条可见记录，'
                    f'其中 {context["tradable_rows"]} 条声明未停牌。用下方入口可在同一份快照上做筛选、后验检验、组合研究或模型解释。</p>'
                    if context else "")
    reset_href = "/research/capabilities" + ("?" + urlencode({"snapshot_ref": ref}) if ref else "")
    reset = f'<a href="{reset_href}">重置</a>' if current or term else ''
    inner = f'''<article class="lab-page"><header class="lab-intro"><h1>研究能力矩阵</h1><p>选一个你想回答的问题。想跟着例子学，可以从<a href="/research/practice">研究实作课</a>开始。</p></header>
<form action="/research/capabilities" method="get" class="lab-form lab-filter" role="search"><input type="hidden" name="snapshot_ref" value="{escape(ref)}"><label>研究问题或关键词<input type="search" name="q" value="{term}" maxlength="80" placeholder="如：回撤、ETF、复算"></label>
<label>研究领域<select name="domain"><option value="">全部领域</option>{options}</select></label><button>查找能力</button>{reset}</form>
<p class="lab-note" aria-live="polite">找到 {result['count']} 项，共 {result['total']} 项研究能力。</p>{context_html}
{''.join(blocks) or '<p class="lab-card">没有匹配的研究问题。试试“权重”或“数据”，或重置研究领域。</p>'}</article>'''
    return 200, "text/html; charset=utf-8", app.render_shell(path, "研究能力矩阵", inner, styles=("/assets/research-labs.css",))
