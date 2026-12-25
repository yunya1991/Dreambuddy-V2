"""65 标注台 API（FastAPI）。

面向人工标注的最小闭环：取任务 → 看原文 → 提交标签 → 跳过 → 看进度。
硬约束：
- blind=true 的任务，服务端剥离 item.objective_hint，不靠前端隐藏（SPEC C4）；
- 提交的标签必须过 64 口径校验（取值域 + 必填），失败返回 422。
"""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import median
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

BASE = Path(__file__).resolve().parents[1]
logger = logging.getLogger("uvicorn.error")

#: T4 盲态白名单：只保留展示必需的上下文键；预测类字段默认不下发。
BLIND_CONTEXT_ALLOW = frozenset(
    {
        "event_type_hint",
        "sub_type",
        "asset_classes",
        "as_of",
        "sample_count",
        "split",
        "frame_id",
        "body_available",
    }
)


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, BASE / rel)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


_store = _load("db65_store_api", "core/store.py")
_guard = _load("db65_guard_api", "core/schema_guard.py")
_agree = _load("db65_agree_api", "core/agree.py")
_gate = _load("db65_gate_api", "core/gate.py")

ANNOTATORS = ("A", "B", "C", "D")


class ReportingView:
    def __init__(self, tasks, records):
        self.tasks = {task["task_id"]: task for task in tasks}
        self.records = records

    def list_all_records(self, schema_version=None):
        if schema_version is None:
            return self.records
        keep = {
            task_id
            for task_id, task in self.tasks.items()
            if task.get("schema_version") == schema_version
        }
        return [record for record in self.records if record["task_id"] in keep]

    def get_task(self, task_id):
        return self.tasks.get(task_id)


#: N4 鉴权：可选 token 表。文件形如
#: ``{"annotators": {"A": "tok-a"}, "arbiters": {"X": "tok-x"}}``。
#: 未提供 auth_path 时不做校验（本地/测试模式）；生产启动必须传入。
def load_auth(path: str | Path) -> dict[str, dict[str, str]]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    annotators = payload.get("annotators") or {}
    arbiters = payload.get("arbiters") or {}
    if not annotators:
        raise ValueError("auth 文件缺少 annotators")
    return {
        "annotators": {str(token): str(name) for name, token in annotators.items()},
        "arbiters": {str(token): str(name) for name, token in arbiters.items()},
    }


# 盲标允许下发的上下文键（白名单）：未列入的一律剥离，避免模型预测/分层信息泄漏给标注员。
# 新增上下文键必须先判断它是否会泄漏答案或弱标签，否则不允许加入。
BLIND_CONTEXT_ALLOWLIST = {
    "event_type_hint",
    "sub_type",
    "asset_classes",
    "as_of",
    "sample_count",
    "split",
    "frame_id",
    "body_available",
}


class RecordIn(BaseModel):
    annotator: str
    labels: dict[str, Any]
    rationale: dict[str, str] = Field(default_factory=dict)
    provenance: dict[str, Any] = Field(default_factory=dict)
    confidence: float = Field(ge=0, le=1)
    elapsed_ms: int = Field(ge=0)
    label_source: str = "human_double"


class SkipIn(BaseModel):
    annotator: str
    reason: str = Field(min_length=2)


class ArbitrateIn(BaseModel):
    arbiter: str
    final_labels: dict[str, Any]
    rationale: dict[str, str] = Field(default_factory=dict)
    reason: str = Field(min_length=2)
    conflict_of_interest: bool = False


def create_app(
    db_path: str,
    instance_path: str | None = None,
    contract_path: str | None = None,
    auth_path: str | None = None,
) -> FastAPI:
    app = FastAPI(title="65 标注台", version="0.1.0")
    store = _store.Store(db_path)
    schema, digest = _guard.load_label_schema(instance_path, contract_path)
    index_html = BASE / "web" / "index.html"

    auth = load_auth(auth_path) if auth_path else None

    if auth is not None:

        @app.middleware("http")
        async def _auth_gate(request: Request, call_next):
            """写操作先验 token，再进端点。

            为什么用 middleware：FastAPI 的请求体校验发生在端点函数之前，若只在校验里
            判 token，无 token 的空请求会先返回 422（参数错误）而不是 401（未认证），
            既误导运维，也把字段结构暴露给未认证调用方。
            """
            if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path.startswith(
                "/api/"
            ):
                token = (request.headers.get("X-Annotator-Token") or "").strip()
                arbiter = (request.headers.get("X-Arbiter-Token") or "").strip()
                if token not in auth["annotators"] and arbiter not in auth["arbiters"]:
                    return JSONResponse(
                        {"detail": "缺少或无效的 token（X-Annotator-Token / X-Arbiter-Token）"},
                        status_code=401,
                    )
            return await call_next(request)

    def _require_annotator(annotator: str, request: Request | None = None) -> None:
        """名单校验 + （auth 启用且传入 request 时）token 校验。

        写操作必须传 request：否则任何人可把 annotator 声明成他人，
        使「不同标注者」这一 α/κ 前提失效。
        """
        if annotator not in ANNOTATORS:
            raise HTTPException(status_code=400, detail=f"未知标注员: {annotator}")
        if auth is None or request is None:
            return
        token = (request.headers.get("X-Annotator-Token") or "").strip()
        name = auth["annotators"].get(token)
        if name is None:
            raise HTTPException(status_code=401, detail="缺少或无效的 X-Annotator-Token")
        if name != annotator:
            raise HTTPException(
                status_code=403, detail=f"token 属于 {name}，不可代提交为 {annotator}"
            )

    def _require_arbiter(arbiter: str, request: Request) -> None:
        if auth is not None:
            token = (request.headers.get("X-Arbiter-Token") or "").strip()
            name = auth["arbiters"].get(token)
            if name is None:
                raise HTTPException(status_code=401, detail="缺少或无效的 X-Arbiter-Token")
            if name != arbiter:
                raise HTTPException(status_code=403, detail="仲裁凭证与当前身份不符")
        if arbiter not in ANNOTATORS:
            raise HTTPException(status_code=400, detail=f"未知仲裁人: {arbiter}")

    def _today() -> str:
        return datetime.now().strftime("%Y%m%d")

    def _metric_by_label() -> dict[str, str]:
        return {label["name"]: label.get("metric", "nominal") for label in schema["labels"]}

    def _public_task(task: dict[str, Any], annotator: str) -> dict[str, Any]:
        """按 blind 决定是否下发客观参考；blind 一律剥离（服务端行为）。

        T4：盲态用**允许列表**过滤 ``item.context``（只放展示必需键），不是黑名单——
        新加的预测字段（``p_mag_oof``/``strata``/``analog_*``/``pm_implied_bps``）
        默认不下发，避免「新增字段默认泄漏」。
        """
        view = {
            k: task[k]
            for k in (
                "task_id",
                "schema_id",
                "schema_version",
                "assignments",
                "blind",
                "status",
                "suggestions",
                "created_at",
            )
        }
        item = dict(task["item"])
        if task.get("blind"):
            item.pop("objective_hint", None)
            item["context"] = {
                key: value
                for key, value in (item.get("context") or {}).items()
                if key in BLIND_CONTEXT_ALLOWLIST
            }
            context = item.get("context")
            if isinstance(context, dict):
                item["context"] = {
                    key: value for key, value in context.items() if key in BLIND_CONTEXT_ALLOW
                }
        view["item"] = item
        view["my_labels_done"] = (
            task["my_labels_done"]
            if "my_labels_done" in task
            else any(
                record["annotator"] == annotator for record in store.list_records(task["task_id"])
            )
        )
        return view

    # ------------------------------------------------------------ 页面与元信息

    @app.get("/", response_class=HTMLResponse)
    def root() -> HTMLResponse:
        if index_html.is_file():
            return HTMLResponse(index_html.read_text(encoding="utf-8"))
        return HTMLResponse("<h1>65 标注台</h1><p>web/index.html 尚未生成</p>", status_code=200)

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {
            "ok": True,
            "schema_id": schema["schema_id"],
            "schema_version": schema["schema_version"],
            "schema_hash": digest,
            "db": str(db_path),
            "auth_required": auth is not None,
            "arbiter_read_auth": auth is not None,
        }

    @app.get("/api/schema")
    def get_schema() -> dict[str, Any]:
        return {
            "schema_id": schema["schema_id"],
            "schema_version": schema["schema_version"],
            "labels": schema["labels"],
            "units": schema.get("units", {}),
            "quality_gate": schema["quality_gate"],
        }

    # ------------------------------------------------------------ 任务

    @app.get("/api/tasks")
    def list_tasks(
        annotator: str = Query(...),
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        _require_annotator(annotator)
        rows = store.list_tasks(
            annotator=annotator, status=status, limit=5000, include_personal_completion=True
        )
        pending = [
            task
            for task in rows
            if task["status"] in {"pending", "assigned"} and not task["my_labels_done"]
        ]
        page = pending[offset : offset + limit]
        return {
            "tasks": [_public_task(task, annotator) for task in page],
            # remaining 保持「未标总数」语义（前端计数用），翻页进度看 has_more/offset
            "remaining": len(pending),
            "has_more": offset + len(page) < len(pending),
            "offset": offset,
            "total": len(rows),
        }

    @app.get("/api/tasks/{task_id}")
    def get_task(task_id: str, annotator: str = Query(...)) -> dict[str, Any]:
        _require_annotator(annotator)
        task = store.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}")
        return _public_task(task, annotator)

    # ------------------------------------------------------------ 标注提交

    @app.post("/api/tasks/{task_id}/records")
    def submit_record(task_id: str, payload: RecordIn, request: Request) -> dict[str, Any]:
        _require_annotator(payload.annotator, request)
        errors = _guard.validate_labels(schema, payload.labels)
        errors += _guard.validate_rationale(schema, payload.labels, payload.rationale)
        if errors:
            raise HTTPException(status_code=422, detail=errors)

        try:
            return store.submit_record(
                _today(),
                {"task_id": task_id, **payload.model_dump()},
                expected_schema=(schema["schema_id"], schema["schema_version"]),
            )
        except KeyError:
            raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}") from None
        except _store.SubmissionConflict as exc:
            logger.warning(
                "annotation_submission_conflict task_id=%s annotator=%s",
                task_id,
                payload.annotator,
            )
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/tasks/{task_id}/skip")
    def skip_task(task_id: str, payload: SkipIn, request: Request) -> dict[str, Any]:
        _require_annotator(payload.annotator, request)
        task = store.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}")
        if task["status"] in {"labeled", "exported"}:
            raise HTTPException(status_code=409, detail=f"当前状态 {task['status']} 不可跳过")
        store.audit(payload.annotator, "skip_task", {"task_id": task_id, "reason": payload.reason})
        store.update_status(task_id, "skipped", actor=payload.annotator)
        return {"task_id": task_id, "task_status": "skipped", "reason": payload.reason}

    # ------------------------------------------------------------ 一致性

    @app.get("/api/alpha")
    def alpha() -> dict[str, Any]:
        return _agree.summarize(
            store,
            [label["name"] for label in schema["labels"]],
            _metric_by_label(),
            schema_version=schema["schema_version"],
        )

    @app.get("/api/annotator-profiles")
    def annotator_profiles() -> dict[str, Any]:
        items = _agree.annotator_profiles(store, [label["name"] for label in schema["labels"]])
        return {"items": items, "count": len(items)}

    @app.get("/api/disagreements")
    def disagreements(request: Request, arbiter: str | None = None) -> JSONResponse:
        if auth is not None or arbiter is not None:
            try:
                _require_arbiter(arbiter or "", request)
            except HTTPException as exc:
                logger.warning("annotation_arbiter_read_denied status=%s", exc.status_code)
                raise
        items = _agree.list_disagreements(store)
        for item in items:
            task = store.get_task(item["task_id"]) or {}
            payload = task.get("item", {})
            item["text"] = payload.get("text")
            item["context"] = payload.get("context", {})
            # 仲裁视图允许看客观参考：盲标只约束标注环节
            item["objective_hint"] = payload.get("objective_hint", {})
        return JSONResponse(
            {"items": items, "count": len(items)}, headers={"Cache-Control": "no-store"}
        )

    @app.post("/api/tasks/{task_id}/arbitrate")
    def arbitrate(task_id: str, payload: ArbitrateIn, request: Request) -> dict[str, Any]:
        _require_arbiter(payload.arbiter, request)
        task = store.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}")
        if task["status"] not in {"assigned", "labeled"}:
            raise HTTPException(status_code=409, detail=f"当前状态 {task['status']} 不可仲裁")

        errors = _guard.validate_labels(schema, payload.final_labels)
        errors += _guard.validate_rationale(schema, payload.final_labels, payload.rationale)
        if errors:
            raise HTTPException(status_code=422, detail=errors)

        in_annotators = payload.arbiter in task["assignments"]
        if in_annotators and not payload.conflict_of_interest:
            raise HTTPException(
                status_code=400,
                detail="仲裁人同时在标注人中，必须显式声明 conflict_of_interest=true",
            )

        store.add_arbitration(task_id, payload.arbiter, payload.final_labels, payload.reason)
        store.add_record(
            {
                "record_id": store.next_record_id("20261224"),
                "task_id": task_id,
                "annotator": payload.arbiter,
                "labels": payload.final_labels,
                "confidence": 1.0,
                "elapsed_ms": 0,
                "label_source": "arbitrated",
                "arbiter": payload.arbiter,
                "reason": payload.reason,
                "rationale": payload.rationale,
            }
        )
        if in_annotators:
            store.audit(
                payload.arbiter,
                "arbitration_conflict_of_interest",
                {"task_id": task_id, "reason": payload.reason},
            )
        if task["status"] == "assigned":
            store.update_status(task_id, "labeled", actor=payload.arbiter)
        store.update_status(task_id, "arbitrated", actor=payload.arbiter)

        return {
            "task_id": task_id,
            "task_status": "arbitrated",
            "conflict_of_interest": bool(in_annotators and payload.conflict_of_interest),
        }

    # ------------------------------------------------------------ 进度

    @app.get("/api/progress")
    def progress(annotator: str = Query(...)) -> dict[str, Any]:
        _require_annotator(annotator)
        return store.stats_for_annotator(annotator)

    def _dashboard(tasks, records) -> dict[str, Any]:
        task_map = {task["task_id"]: task for task in tasks}
        assigned = {(task["task_id"], name) for task in tasks for name in task["assignments"]}
        completed = {}
        for record in records:
            key = (record["task_id"], record["annotator"])
            if key in assigned and record["label_source"] in {"human_double", "human_single"}:
                completed.setdefault(key, record)
        finished_by_task = Counter(task_id for task_id, _ in completed)
        pending = {
            (task_id, name)
            for task_id, name in assigned - completed.keys()
            if task_map[task_id]["status"] in {"pending", "assigned"}
        }
        differences = _agree.list_disagreements(ReportingView(tasks, list(completed.values())))

        def counts(pairs):
            return Counter(name for _, name in pairs)

        totals, done, remaining = map(counts, (assigned, completed, pending))
        return {
            "tasks": len(tasks),
            "by_status": dict(Counter(task["status"] for task in tasks)),
            "by_schema_version": dict(Counter(task["schema_version"] for task in tasks)),
            "assignments": len(assigned),
            "completed_assignments": len(completed),
            "pending_assignments": len(pending),
            "double_done": sum(value >= 2 for value in finished_by_task.values()),
            "pending_arbitration": sum(
                task_map[item["task_id"]]["status"] in {"assigned", "labeled"}
                for item in differences
            ),
            "median_elapsed_ms": (
                median(r["elapsed_ms"] for r in completed.values()) if completed else None
            ),
            "annotators": [
                {
                    "annotator": name,
                    "total": totals[name],
                    "done": done[name],
                    "pending": remaining[name],
                }
                for name in sorted(totals)
            ],
        }

    @app.get("/api/dashboard")
    def dashboard() -> dict[str, Any]:
        tasks, records = store.reporting_snapshot()
        tasks = [
            task
            for task in tasks
            if task["schema_id"] == schema["schema_id"]
            and task["schema_version"] == schema["schema_version"]
        ]
        keep = {task["task_id"] for task in tasks}
        records = [record for record in records if record["task_id"] in keep]
        return _dashboard(tasks, records)

    @app.get("/api/quality")
    def quality() -> dict[str, Any]:
        tasks, records = store.reporting_snapshot()
        view = ReportingView(tasks, records)
        summary = _agree.summarize(
            view,
            _metric_by_label(),
            _metric_by_label(),
            schema_version=schema["schema_version"],
        )
        result = _gate.evaluate(view, schema, summary)
        checks = result["checks"]
        for check in checks:
            if check["name"] == "G-leak" and not check["pass"]:
                check["detail"] = f"有 {check['value']} 条候选任务不来自 train 池"
        elapsed = _dashboard(tasks, records)["median_elapsed_ms"]
        return {
            "pass": result["pass"],
            "gold_count": result["gold_count"],
            "checks": checks,
            "has_records": bool(records),
            "median_elapsed_ms": elapsed,
        }

    return app
