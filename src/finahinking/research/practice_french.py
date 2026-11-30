"""Read the monthly value-weighted section and align two unmodified French Library CSVs."""

import csv
import io
import re

from .practice_inputs import PracticeInputError

LEGS_URL = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/6_Portfolios_ME_Prior_12_2_CSV.zip"
MOM_URL = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/F-F_Momentum_Factor_CSV.zip"


def _section(document, labels, *, value_weight=False):
    if not isinstance(document, str) or not 0 < len(document.encode("utf-8")) <= 650_000:
        raise PracticeInputError("请提供解压后的月度 CSV 原文，每份最多 650 KB。")
    found_section = not value_weight
    in_table = False
    data = {}
    try:
        for values in csv.reader(io.StringIO(document.lstrip("\ufeff")), strict=True):
            row = [v.strip() for v in values]
            if not in_table:
                if len(row) == 1 and " ".join(row[0].lower().split()) == "average value weighted returns -- monthly":
                    found_section = True
                if found_section and row == labels:
                    in_table = True
                continue
            if not row or not row[0]:
                break
            if not re.fullmatch(r"[0-9]{6}", row[0]) or len(row) != len(labels) or row[0] in data:
                raise PracticeInputError("月度原表内含重复月份或不完整的收益列。")
            data[row[0]] = row[1:]
            if len(data) > 2000:
                raise PracticeInputError("月度原表太长，本课每个原表最多读取 2000 个月。")
    except csv.Error:
        raise PracticeInputError("原始 CSV 引号或换行不完整。请使用未经编辑的月度文件。") from None
    if not data:
        raise PracticeInputError("找不到约定的月度表头。请使用六组市值加权组合和 Mom 的 CSV 原文件。")
    return data


def aligned_months(portfolios, reference, first_month="", last_month=""):
    labels = ["", "SMALL LoPRIOR", "ME1 PRIOR2", "SMALL HiPRIOR", "BIG LoPRIOR", "ME2 PRIOR2", "BIG HiPRIOR"]
    legs = _section(portfolios, labels, value_weight=True)
    ref = _section(reference, ["", "Mom"])
    for bound in (first_month, last_month):
        if bound and (not isinstance(bound, str) or not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", bound)):
            raise PracticeInputError("月份范围请按 YYYY-MM 填写。")
    if first_month and last_month and first_month > last_month:
        raise PracticeInputError("开始月份晚于结束月份。")
    start, end = first_month.replace("-", ""), last_month.replace("-", "")
    left = {m for m in legs if (not start or start <= m) and (not end or m <= end)}
    right = {m for m in ref if (not start or start <= m) and (not end or m <= end)}
    months = sorted(left & right)
    coverage = {"first_requested": first_month, "last_requested": last_month, "common": len(months),
                "portfolios_only": sorted(left - right), "reference_only": sorted(right - left)}
    if not months:
        raise PracticeInputError("两份月度文件在所选范围内没有共同月份。")
    if len(months) > 1200:
        raise PracticeInputError("所选区间超过 1200 个月，请设置开始或结束月份。")
    return [{"month": m[:4] + "-" + m[4:], "small_high": legs[m][2], "big_high": legs[m][5],
             "small_low": legs[m][0], "big_low": legs[m][3], "reference": ref[m][0]} for m in months], coverage
