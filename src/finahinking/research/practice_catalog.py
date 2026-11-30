"""Public method references and independently authored, falsifiable practice questions."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Lesson:
    title: str
    question: str
    description: str
    method: str
    boundary: str
    challenge: str
    pitch: str
    source_name: str
    source_url: str
    fields: tuple[str, ...]
    optional: tuple[str, ...] = ()


FRENCH = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/Data_Library/det_mom_factor.html"
BACKTRADER = ("https://github.com/mementum/backtrader/blob/"
              "b853d7c90b6721476eb5a5ea3135224e33db1f14/backtrader/strategies/sma_crossover.py")
MACKINLAY = "https://www.jstor.org/stable/2729691"
SEC = "https://www.sec.gov/rules-regulations/staff-guidance/frequently-asked-questions-about-form-13f"
DISTILLATION = ("https://github.com/yuanwang589-dev/deepseek-harness-quant/blob/"
                "9f72ab7e64799aecfc79cf3b913359acea1dd9b9/assets/skills")

LESSONS = {
    "momentum": Lesson(
        "学术因子复算", "同一份组合收益，能算回公布的动量因子吗？",
        "把小盘与大盘两个赢家组合的平均收益，减去两个输家组合的平均收益。逐月核对原表，找出差异。",
        "Mom = (小盘赢家 + 大盘赢家 − 小盘输家 − 大盘输家) ÷ 2。输入月收益以百分数填写，2.5 代表 2.5%。"
        "四组取自按规模和过去第 2 至 12 个月累计收益构建的六个市值加权组合。中间组在这个差值中的权重为零。",
        "这里复算月度因子合成这一步。个股入样、分组、市值加权与收益版本需要用相应底层数据另行验证。"
        "引用表若保留两位小数，两侧取整可产生约 0.015 个百分点的差异。",
        "找一个差值较大的月份，先检查赢家与输家列是否颠倒，再核对四组收益与参考值是否来自同一版数据。",
        "过去收益排名较高的标的，扣除交易成本后能否在留出区间持续领先？",
        "Kenneth R. French Data Library · 月度动量因子的构造", FRENCH,
        ("month", "small_high", "big_high", "small_low", "big_low"), ("reference",)),
    "sma": Lesson(
        "开源策略复刻", "收盘看见均线交叉，哪一笔交易真的来得及？",
        "逐根重算 Backtrader 双均线交叉的信号，分开看信号与下一次纸面成交，再扣除费用。",
        "快线上穿慢线后持有，下穿后空仓。均线相等时沿用最近一次非零相对位置，相对误差在万亿分之一以内按相等处理。默认窗口沿用原作的 10 根与 30 根。"
        "有开盘时间的行情在下一根开盘成交，冻结快照只给观测时间时按下一根收盘计价。每边费用按成交金额收取。",
        "本课独立重写信号规则，以可用的小数份额演示资金占用。不同的撮合、分红、拆股、停牌、滑点和仓位设定都会改变净值。",
        "把费用改成零，观察信号日期和净值分别怎样变化。检查最后一天出现的信号有没有被算进成交。",
        "均线由弱转强后的后续收益，在有费用的独立样本中是否仍高于基准？",
        "Backtrader · MA_CrossOver 源码（GPL-3.0，固定提交）", BACKTRADER,
        ("open_at", "close_at", "open", "close"), ("available_at", "tradable")),
    "event": Lesson(
        "事件驱动实证", "公告发出后，剩下的收益有多少超过同期市场？",
        "按材料公开和实际收到的时间定位首个完整可交易窗口，再用同一时段的基准剔除市场共同变化。",
        "逐期异常收益 AR = 标的收益 − 同期基准收益；窗口 CAR 是 AR 的算术和。第一期取首个可用开盘到收盘，"
        "后续各期取连续收盘到收盘。第一天的隔夜跳空单列。开盘前必须已经拿到材料，恰好同刻则顺延。",
        "采用市场调整法，基准系数固定为 1。结果描述这个事件窗口；事件重叠、未列交易日、基准选择都可能改变解释。",
        "把公告移到第一天收盘后，再看观察窗口向后挪了几天。比较首日跳空和可以观察到的后续变化。",
        "公告公开后的完整交易窗口，是否在留出样本中仍有超过同期基准的收益？",
        "A. Craig MacKinlay · Event Studies in Economics and Finance（1997）", MACKINLAY,
        ("open_at", "close_at", "open", "close", "market_open", "market_close"), ("available_at", "tradable")),
    "holdings": Lesson(
        "机构持仓与资金", "回到披露当天，能看到哪些持仓变化和明示资金流？",
        "用公布时间筛选报告，按机构、证券和期末配对。先读股数差，再看报告是否明确披露同期现金净流。",
        "同一报告期取截止时已公开的最新修订。两期股数只有在单位口径相同时才相减。现金净流只读取报告明示的金额及币种。",
        "期末股数是存量。拆股、调仓、合并报告和披露延迟都会影响解释；金额栏只展示用户材料中以该机构、证券和期间为口径的现金净流。",
        "把截止时点移到修订之前再运行。对比当时读得到的数字和修订后的数字，并试着移除报告中的净流金额。",
        "公开披露的持仓增加，在处理拆股与披露延迟后，能否解释公告之后的相对收益？",
        "美国 SEC · Form 13F 常见问题（季度持仓披露的一种实例）", SEC,
        ("manager", "instrument", "period_end", "published_at", "quantity", "basis", "source_ref"),
        ("reported_flow", "currency", "received_at")),
    "investor": Lesson(
        "牛散研究方法", "一条人物线索，能支撑怎样的可检验假设？",
        "先读材料发布时间、原文位置、署名和归因方式，再决定哪句话可以写进证据栏，哪句话只适合提问。",
        "先按研究时点筛材料，再分原始署名材料、无个人归属的公开观察和待追溯线索。"
        "核对原文的责任留在证据卡上。选取主题后，系统据此提出可被推翻的问题。",
        "样例人物名称只标示练习主题。示例行都是虚构的材料形态。用户材料的来源与署名按所填信息分类，身份仍需对照原件。",
        "加入一条与假设方向相反的公告，或把研究时点移到转载之前，看看可用的证据还剩多少。",
        "", "研究方法线索 · 固定版本", DISTILLATION + "/niu-san-distillation/SKILL.md",
        ("published_at", "source_kind", "identity", "subject", "observation", "source_ref"), ("instrument", "received_at")),
}

# Each lens names an exercise, never an attribution of holdings or trades to a person.
PEOPLE = {
    "linyuan": ("林园", "质量与现金流", "利润增长而经营现金流走弱的公司，后续表现是否落后于同行？",
                "检查同一报告期的经营现金流、净利润和原始披露日。", "把行业周期和一次性回款列作替代解释。"),
    "chenxiaoqun": ("陈小群", "席位披露的时差", "同类席位首次公开后，下一可交易时段的超额收益是否消失？",
                   "记录交易所公开信息中的席位名称、发布时间和题材分类。", "同一席位可服务多人，媒体转述单列。"),
    "zhangmengzhu": ("章盟主", "大额交易与容量", "大额成交占当日成交额的比例，是否比绝对金额更能解释后续波动？",
                    "核对成交披露和当日成交额的单位，并为流动性相近的证券配对。", "改变容量分组界限，检查结果是否只来自一笔极端交易。"),
    "zhaolaoge": ("赵老哥", "涨停与可成交性", "把次日无法成交的涨停事件一并保留后，观察收益还剩多少？",
                 "收集完整事件名单，保留停牌、封板和开板样本。", "把可成交价格与涨停价分列，核对漏掉的失败样本。"),
    "chaoguyangjia": ("炒股养家", "市场广度与情绪", "事先冻结的市场上涨家数占比，能否预测下一期截面收益差？",
                     "在信号日冻结股票池、上涨与停牌家数及计算口径。", "在下跌期复用同一阈值，再检查区分度。"),
    "fengliu": ("冯柳", "关注度与逆向质量", "低关注公司中，现金流稳定的一组在留出期能否优于低质量组？",
               "记录当时已公开的关注度口径、财报时间和总样本名单。", "为无人关注且继续恶化的公司保留位置，避免只研究反转赢家。"),
}

FIELD_LABELS = {
    "month": "月份", "small_high": "小盘赢家", "big_high": "大盘赢家", "small_low": "小盘输家",
    "big_low": "大盘输家", "reference": "参考动量", "open_at": "开盘时间", "close_at": "收盘时间",
    "open": "标的开盘", "close": "标的收盘", "available_at": "行情可用时间", "tradable": "可交易",
    "market_open": "基准开盘", "market_close": "基准收盘", "manager": "机构", "instrument": "标的",
    "period_end": "报告期末", "published_at": "公开时间", "quantity": "股数", "basis": "股数口径",
    "source_ref": "材料位置", "received_at": "材料取得时间", "reported_flow": "披露净流金额", "currency": "币种", "source_kind": "材料类型",
    "identity": "归因方式", "subject": "原文署名", "observation": "观察",
}
