"""65 标注台 API（FastAPI）。

面向人工标注的最小闭环：取任务 → 看原文 → 提交标签 → 跳过 → 看进度。
硬约束：
- blind=true 的任务，服务端剥离 item.objective_hint，不靠前端隐藏（SPEC C4）；
- 提交的标签必须过 64 口径校验（取值域 + 必填），失败返回 422。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

BASE = Path(__file__).resolve().parents[1]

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

ANNOTATORS = ("A", "B", "C", "D")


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
        if arbiter not in ANNOTATORS:
            raise HTTPException(status_code=400, detail=f"未知仲裁人: {arbiter}")
        if auth is None:
            return
        token = (request.headers.get("X-Arbiter-Token") or "").strip()
        name = auth["arbiters"].get(token)
        if name is None:
            raise HTTPException(status_code=401, detail="缺少或无效的 X-Arbiter-Token")
        if name != arbiter:
            raise HTTPException(status_code=403, detail=f"仲裁 token 属于 {name}，不可代仲裁")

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
        view["my_labels_done"] = any(
            record["annotator"] == annotator for record in store.list_records(task["task_id"])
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
        rows = store.list_tasks(annotator=annotator, status=status, limit=5000)
        pending = [task for task in rows if task["status"] in {"pending", "assigned"}]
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
        task = store.get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}")
        if task["status"] == "exported":
            raise HTTPException(status_code=409, detail="该任务已导出，不可再改")

        errors = _guard.validate_labels(schema, payload.labels)
        errors += _guard.validate_rationale(schema, payload.labels, payload.rationale)
        if errors:
            raise HTTPException(status_code=422, detail=errors)

        record_id = store.next_record_id(_today())
        store.add_record(
            {
                "record_id": record_id,
                "task_id": task_id,
                "annotator": payload.annotator,
                "labels": payload.labels,
                "rationale": payload.rationale,
                "provenance": payload.provenance,
                "confidence": payload.confidence,
                "elapsed_ms": payload.elapsed_ms,
                "label_source": payload.label_source,
            }
        )

        records = store.list_records(task_id)
        done_annotators = {record["annotator"] for record in records}
        all_done = set(task["assignments"]) <= done_annotators
        if task["status"] in {"pending", "assigned"}:
            store.update_status(
                task_id, "labeled" if all_done else "assigned", actor=payload.annotator
            )

        return {
            "record_id": record_id,
            "task_status": "labeled" if all_done else "assigned",
            "done_annotators": sorted(done_annotators),
        }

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
        )

    @app.get("/api/annotator-profiles")
    def annotator_profiles() -> dict[str, Any]:
        items = _agree.annotator_profiles(store, [label["name"] for label in schema["labels"]])
        return {"items": items, "count": len(items)}

    @app.get("/api/disagreements")
    def disagreements() -> dict[str, Any]:
        items = _agree.list_disagreements(store)
        for item in items:
            task = store.get_task(item["task_id"]) or {}
            payload = task.get("item", {})
            item["text"] = payload.get("text")
            item["context"] = payload.get("context", {})
            # 仲裁视图允许看客观参考：盲标只约束标注环节
            item["objective_hint"] = payload.get("objective_hint", {})
        return {"items": items, "count": len(items)}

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

    return app
