"""Opt-in local first-report trials, their bound research jobs and anonymous receipts."""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
from contextlib import closing, contextmanager

from . import __version__
from .trial_receipts import BLOCKERS, DATA_MODES, EDITS, SCHEMA, main, valid_id, validate_receipt

BASE = "/start/trial"


class TrialInputError(ValueError):
    """A fixed message safe to show to the person using the form."""


def _fields(values, expected):
    if set(values) != set(expected):
        raise TrialInputError("请填写页面列出的选项。回执仅接受匿名编号和固定选项。")


def _id(value):
    if not valid_id(value):
        raise TrialInputError("请输入 32 位小写十六进制匿名编号。")
    return value


class TrialStore:
    def __init__(self, app):
        self.app = app
        self.path = app.artifact_root / "first-report-trials.sqlite3"
        self.scope = app.config.session_id

    @contextmanager
    def connect(self, *, write=False, create=False):
        if self.path.is_symlink():
            raise OSError("unexpected trial database link")
        if create:
            flags = os.O_CREAT | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)
            os.close(os.open(self.path, flags, 0o600))
        elif not self.path.exists():
            raise KeyError("trial")
        uri = self.path.resolve().as_uri() + ("?mode=rw" if write else "?mode=ro")
        with closing(sqlite3.connect(uri, uri=True, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
            if create:
                db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                    scope TEXT NOT NULL, attempt TEXT NOT NULL, participant TEXT NOT NULL,
                    kind TEXT NOT NULL, release TEXT NOT NULL, queue_key TEXT NOT NULL,
                    job_id TEXT, receipt TEXT, PRIMARY KEY(scope, attempt), UNIQUE(scope, job_id)
                )""")
            yield db

    def _row(self, db, attempt):
        row = db.execute("SELECT * FROM attempts WHERE scope=? AND attempt=?",
                         (self.scope, _id(attempt))).fetchone()
        if row is None:
            raise KeyError("trial")
        return row

    def get(self, attempt):
        with self.connect() as db:
            return self._row(db, attempt)

    def recent(self):
        if not self.path.exists():
            return []
        with self.connect() as db:
            return db.execute("SELECT * FROM attempts WHERE scope=? ORDER BY rowid DESC LIMIT 50",
                              (self.scope,)).fetchall()

    def history(self, attempt):
        with self.connect() as db:
            row = self._row(db, attempt)
            records = db.execute("SELECT receipt FROM attempts WHERE scope=? AND participant=? "
                                 "AND release=? AND receipt IS NOT NULL ORDER BY rowid",
                                 (self.scope, row["participant"], row["release"]))
            return [validate_receipt(json.loads(item["receipt"])) for item in records]

    def enroll(self, values):
        _fields(values, ("trial", "participant", "kind", "consent"))
        attempt, participant = _id(values["trial"]), _id(values["participant"])
        if attempt == participant:
            raise TrialInputError("请为这次尝试和参与者分别使用各自的编号。")
        kind, consent = values["kind"], values["consent"]
        human = kind == "human" and (consent is True or consent == "yes")
        automated = kind == "automation" and (consent is False or consent == "no")
        if not (human or automated):
            raise TrialInputError("请先确认本人自愿记录本次试用，或返回普通首跑。")
        with self.connect(write=True, create=True) as db:
            previous = db.execute("SELECT * FROM attempts WHERE scope=? AND attempt=?",
                                  (self.scope, attempt)).fetchone()
            if previous is not None:
                if (previous["participant"], previous["kind"]) != (participant, kind):
                    raise TrialInputError("这次尝试已关联到另一个参与编号。")
                return previous
            incompatible = db.execute("SELECT 1 FROM attempts WHERE scope=? AND participant=? "
                                      "AND kind!=? LIMIT 1", (self.scope, participant, kind)).fetchone()
            if incompatible:
                raise TrialInputError("该编号已登记为另一类参与者。")
            active = db.execute("SELECT * FROM attempts WHERE scope=? AND participant=? AND release=? "
                                "AND receipt IS NULL LIMIT 1", (self.scope, participant, __version__)).fetchone()
            if active is not None:
                return active
            db.execute("INSERT INTO attempts(scope,attempt,participant,kind,release,queue_key) "
                       "VALUES(?,?,?,?,?,?)",
                       (self.scope, attempt, participant, kind, __version__, secrets.token_hex(24)))
            return self._row(db, attempt)

    def submit(self, values):
        from .first_report import QUESTION

        _fields(values, ("trial", "snapshot_ref", "instrument", "as_of", "question"))
        with self.connect(write=True) as db:
            row = self._row(db, values["trial"])
            if row["release"] != __version__:
                raise TrialInputError("这次尝试属于旧版本。请返回试用记录，沿用原参与编号开始当前版本的尝试。")
            if row["receipt"] is not None:
                raise TrialInputError("这次结果已保存。请沿用原参与编号开始一次新尝试。")
            inputs = {name: values[name] for name in ("snapshot_ref", "instrument", "as_of", "question")}
            service = self.app.research_service
            ready = service.readiness(inputs)
            if (inputs["question"] != QUESTION or not ready["can_submit"]
                    or ready["data_mode"] not in DATA_MODES):
                raise TrialInputError("请在首跑指南完成本地行情检查，再提交固定的研究问题。")
            # The private key makes a retry after a crash recover the same queue entry.
            job = service.submit({**inputs, "idempotency_key": row["queue_key"]})
            if row["job_id"] is not None and row["job_id"] != job["job_id"]:
                raise TrialInputError("对应的研究任务已改变，请重新查看原尝试。")
            db.execute("UPDATE attempts SET job_id=? WHERE scope=? AND attempt=?",
                       (job["job_id"], self.scope, row["attempt"]))
            return job

    def _verified_publication(self, row):
        from .first_report import QUESTION
        from .research.application_service import verify_research_receipt
        from .research.contracts import stable_digest
        from .research.job_queue import JobStatus

        if not row["job_id"] or row["release"] != __version__:
            raise TrialInputError("请从本次试用入口生成并打开完整报告，或记录阻断。")
        service = self.app.research_service
        record = service.queue.get(row["job_id"])
        # The application queue scopes its idempotency key before persisting the request.
        expected = stable_digest({"scope": self.scope, "key": row["queue_key"]})
        if record.idempotency_key != "application:" + expected[:40]:
            raise TrialInputError("本机任务与本次试用的提交记录不符，请核对原始工作区。")
        if record.status is not JobStatus.COMPLETED:
            raise TrialInputError("本次研究尚未发布。请检查进度，或记录遇到的阻断。")
        try:
            verified = verify_research_receipt(service.root, service.queue, record, record.result_ref)
            plan = verified["request"].research_plan
            spec = plan.validation_spec
            mode = verified["manifest"]["source_snapshot"]["data_mode"]
            if (spec["scope_id"] != self.scope or spec["data_mode"] != mode or mode not in DATA_MODES
                    or spec["execution_mode"] != "local-deterministic" or plan.hypotheses != (QUESTION,)):
                raise ValueError()
        except (ValueError, OSError, TypeError, KeyError, sqlite3.Error):
            raise TrialInputError("完整报告未通过本机校验。请检查报告，或记录打开报告时的阻断。") from None
        return mode, record.result_ref.removeprefix("research-result:")

    def finish(self, values):
        _fields(values, ("trial", "outcome", "maintainer_edits", "blocker"))
        outcome, edits = values["outcome"], values["maintainer_edits"]
        blocker = None if values["blocker"] == "" else values["blocker"]
        if not isinstance(edits, str) or edits not in EDITS:
            raise TrialInputError("请选择从安装至本次结果，维护者是否手工修改过数据或代码。")
        if outcome == "blocked":
            if not isinstance(blocker, str) or blocker not in BLOCKERS:
                raise TrialInputError("请选择本次停在哪一步。")
        elif outcome != "report-opened" or blocker is not None:
            raise TrialInputError("完成时请清空阻断原因，遇到问题时请选择保存阻断。")
        with self.connect(write=True) as db:
            row = self._row(db, values["trial"])
            if row["receipt"]:
                old = validate_receipt(json.loads(row["receipt"]))
                if (old["outcome"], old["maintainer_edits"], old["blocker"]) != (outcome, edits, blocker):
                    raise TrialInputError("这次结果已保存。重试时请使用同一参与编号开始新尝试。")
                return row
            mode, digest = self._verified_publication(row) if outcome == "report-opened" else (None, None)
            receipt = validate_receipt({
                "schema": SCHEMA, "release": row["release"], "source": "local-app",
                "participant_id": row["participant"], "attempt_id": row["attempt"],
                "participant_type": row["kind"], "consent": row["kind"] == "human",
                "outcome": outcome, "maintainer_edits": edits, "blocker": blocker,
                "data_mode": mode, "publication_digest": digest,
            })
            db.execute("UPDATE attempts SET receipt=? WHERE scope=? AND attempt=?",
                       (json.dumps(receipt, sort_keys=True), self.scope, row["attempt"]))
            return self._row(db, row["attempt"])


def route(app, method, clean, query, body):
    from .first_report_trial_page import render_attempt, render_error, render_landing

    json_type = "application/json"
    html_type = "text/html; charset=utf-8"
    store = TrialStore(app)
    resume = None
    download = clean.startswith((BASE + "/receipt/", BASE + "/history/"))
    try:
        if clean == BASE and method == "GET":
            if any(len(items) != 1 for items in query.values()) or set(query) not in (
                    set(), {"trial"}, {"participant"}):
                raise TrialInputError("请从首跑指南或本机已有尝试打开。")
            if "trial" in query:
                return 200, html_type, render_attempt(app, store.get(_id(query["trial"][0])))
            participant = _id(query["participant"][0]) if query else secrets.token_hex(16)
            return 200, html_type, render_landing(app, participant, store.recent())
        if download and method == "GET":
            token = clean.rsplit("/", 1)[-1].removesuffix(".json")
            if query or not valid_id(token) or clean not in {
                f"{BASE}/receipt/{token}.json", f"{BASE}/history/{token}.json",
            }:
                raise KeyError("trial")
            if clean.startswith(BASE + "/history/"):
                return 200, json_type, store.history(token)
            row = store.get(token)
            if not row["receipt"]:
                raise KeyError("receipt")
            return 200, json_type, validate_receipt(json.loads(row["receipt"]))
        commands = {BASE + "/enroll", BASE + "/submit", BASE + "/finish"}
        if clean not in commands and clean != BASE and not download:
            return 404, json_type, {"error": "找不到这个试用入口。"}
        if method != "POST" or clean not in commands:
            return 405, json_type, {"error": "请使用试用页面提供的操作。"}
        denied = app._data_write_guard(body)
        if denied is not None:
            return denied
        if query:
            raise TrialInputError("请使用试用页面提供的表单。")
        values = {key: value for key, value in body.items() if key != "_csrf"}
        resume = values.get("trial") if valid_id(values.get("trial")) and clean != BASE + "/enroll" else None
        if clean == BASE + "/submit":
            return 202, json_type, store.submit(values)
        row = store.enroll(values) if clean == BASE + "/enroll" else store.finish(values)
        return 200, html_type, render_attempt(app, row)
    except KeyError:
        status, message = 404, "找不到本机这次试用或已保存的结果。"
    except TrialInputError as exc:
        status, message = 422, str(exc)
    except (ValueError, TypeError, OverflowError):
        status, message = 422, "研究输入或试用记录未通过校验，请检查所选快照与本次尝试。"
    except (OSError, sqlite3.Error):
        status, message = 503, "本机记录暂时无法读取，请检查磁盘空间后重试。"
    if clean == BASE + "/submit" or download:
        return status, json_type, {"error": message}
    return status, html_type, render_error(app, message, resume)


if __name__ == "__main__":
    raise SystemExit(main())
