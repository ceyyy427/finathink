"""Verify installed research method dependencies using their pinned metadata."""
from collections import Counter
from html import escape

from .asset_catalog import ResearchAssetCatalog
from .asset_contracts import AssetLoadError
from .lab_notebook import digest

BASE = "/research/method-check"


def inspect_assets(catalog):
    files = []
    availability = Counter()
    for ref in catalog.resources():
        availability[ref.availability] += 1
        if ref.availability == "PACKAGED":
            catalog.read_text(ref.resource_id, max_bytes=1048576)
            files.append({"resource_id": ref.resource_id, "sha256": ref.sha256,
                          "version": ref.version, "license": ref.license_id})
    checked = {item["resource_id"] for item in files}
    methods = []
    for skill in catalog.skills():
        needed = {skill.main_resource, skill.policy_ref, *skill.required_resources}
        missing = sorted(needed - checked)
        methods.append({"id": skill.skill_id, "name": skill.name, "missing_required": missing})
    files.sort(key=lambda item: item["resource_id"])
    return {"schema": "finathink.installed-methods.v1", "workflow": "github-maintainer",
            "status": "NEEDS_RESOURCES" if any(m["missing_required"] for m in methods) else "VERIFIED",
            "availability": dict(availability), "methods": methods, "files": files, "manifest_ref": digest(files)}


def route(app, method, path, query, body):
    api = path.startswith("/api/")
    if path not in (BASE, "/api" + BASE):
        return 404, "application/json", {"error": "没有这项资料检查。"}
    if method != "GET" or query:
        return (405 if method != "GET" else 422), "application/json", {"error": "请直接打开资料检查页。"}
    try:
        result = inspect_assets(ResearchAssetCatalog.packaged())
    except (AssetLoadError, OSError) as exc:
        identifier = exc.resource_id if isinstance(exc, AssetLoadError) else "安装目录"
        msg = f"无法核对资料 {identifier}。请用发布页中校验通过的安装包修复。"
        if api:
            return 409, "application/json", {"status": "UNVERIFIED", "error": msg}
        inner = f'<article class="lab-page"><h1>方法资料检查</h1><p class="lab-error" role="alert">{escape(msg)}</p></article>'
        return 409, "text/html; charset=utf-8", app.render_shell(BASE, "方法资料检查", inner, styles=("/assets/research-labs.css",))
    if api:
        return 200, "application/json", result
    rows = "".join(f'<tr><th scope="row">{escape(row["name"])}</th><td>'
                   + (escape("、".join(row["missing_required"])) if row["missing_required"] else "必需资料齐全")
                   + '</td></tr>' for row in result["methods"])
    optional = sum(count for state, count in result["availability"].items() if state != "PACKAGED")
    body = f'''<article class="lab-page"><header class="lab-intro"><h1>方法资料检查</h1>
<p>已逐份核对 {len(result["files"])} 份安装资料的内容指纹，并检查 {len(result["methods"])} 种方法的必需材料。</p></header>
<table><caption>工作流可用情况</caption><thead><tr><th>方法</th><th>必需资料</th></tr></thead><tbody>{rows}</tbody></table>
<details><summary>核对范围与清单指纹</summary><p>{optional} 项资料只在目录中登记，获取状态可在来源记录中核对。</p>
<code>{result["manifest_ref"]}</code><p><a href="/api/research/method-check">查看逐文件版本、许可和 SHA-256</a></p></details>
<p><a href="/library/methods">返回研究方法</a></p></article>'''
    return 200, "text/html; charset=utf-8", app.render_shell(BASE, "方法资料检查", body, styles=("/assets/research-labs.css",))
