"""Dispatch only the registered lab paths; leave existing research routes untouched."""

from importlib import import_module

WORKBENCHES = {"capabilities": ("capability_matrix", "研究能力矩阵"),
               "data-intake": ("lab_intake_routes", "多标的行情导入"),
               "screener": ("screening_lab_routes", "横截面筛选"),
               "stress": ("stress_lab_routes", "组合压力实验"),
               "model-access": ("model_access_routes", "模型连接与解释"),
               "csv-intake": ("csv_intake_routes", "导入 CSV 行情"),
               "rank-validation": ("forward_lab_routes", "排名后验检验"),
               "benchmark": ("portfolio_lab_routes", "自选基准比较"),
               "diversification": ("portfolio_lab_routes", "持仓分散化诊断"),
               "casebook": ("casebook_routes", "研究包复核"),
               "pitch": ("pitch_routes", "Pitch 研究与五池验证"),
               "practice": ("practice_routes", "研究实作课"),
               "strategy-selection": ("selection_routes", "候选策略比较"),
               "drawdown-recovery": ("drawdown_routes", "回撤与恢复"),
               "selection-replay": ("selection_replay_routes", "滚动重选"),
               "return-evidence": ("return_evidence_routes", "收益证据实验室"),
               "method-check": ("method_integrity", "方法资料检查"),
               "notebook": ("lab_notebook_routes", "研究实验档案")}
PAGES = {"/research/" + name: label for name, (_, label) in WORKBENCHES.items()}


def route(app, method, path, query, body):
    if path == "/api/research/capability-matrix":
        from .capability_matrix import route as matrix_route
        return matrix_route(app, method, path, query, body)
    if path == "/api/research/capabilities":
        return None  # Existing engine and framework diagnostics.
    base = path.removeprefix("/api") if path.startswith("/api/") else path
    if not base.startswith("/research/"):
        return None
    name, sep, _ = base[len("/research/"):].partition("/")
    if name not in WORKBENCHES:
        return None
    if name == "capabilities" and sep:
        return 404, "application/json", {"error": "未找到此能力入口。"}
    module, _ = WORKBENCHES[name]
    return import_module("." + module, __package__).route(app, method, path, query, body)
