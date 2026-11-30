"""Small, attributed facts from issuer filings and an on-record interview."""

FILING_2023 = "https://static.cninfo.com.cn/finalpage/2024-04-20/1219703072.PDF#page=148"
FILING_2024 = "https://static.cninfo.com.cn/finalpage/2025-04-19/1223153152.PDF#page=146"
FENG_INTERVIEW = "https://www.gyasset.com/p/site/investTeamNewsArticle?id=112&type=9"
PUBLIC_LINKS = {
    FILING_2023: "海康威视 2023 年报 · 股东表，PDF 第 148 页",
    FILING_2024: "海康威视 2024 年报 · 股东表，PDF 第 146 页",
    FENG_INTERVIEW: "上海证券报采访 · 2016 年 10 月 10 日，高毅资产刊载",
}
PUBLIC_CLOCK = "原件注明披露日期。为便于按时点复核，本例统一到北京时间披露日结束才使用。"


def holdings_facts():
    return [{"manager": "上海高毅资产管理合伙企业（有限合伙）－高毅邻山1号远望基金", "instrument": "002415 海康威视",
             "period_end": f"{year}-12-31", "published_at": disclosed + "T23:59:59.999999+08:00",
             "quantity": shares, "basis": "年报期末人民币普通股股数", "source_ref": source}
            for year, disclosed, shares, source in (
                (2023, "2024-04-20", 427_000_000, FILING_2023), (2024, "2025-04-19", 385_950_050, FILING_2024))]


def feng_interview():
    return [{"published_at": "2016-10-10T23:59:59.999999+08:00", "source_kind": "一手访谈", "identity": "具名受访",
             "subject": "冯柳", "observation": "安仲文的采访记录了冯柳对市场负面预期与价格下跌之间区别的看法。",
             "source_ref": FENG_INTERVIEW}]
