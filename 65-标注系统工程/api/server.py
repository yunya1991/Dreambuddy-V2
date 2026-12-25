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
import numbers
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
_enum = _load("db65_enum_api", "core/enum_registry.py")
_gate = _load("db65_gate_api", "core/gate.py")
_target = _load("db65_target_api", "core/target.py")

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

    def list_tasks(self, limit=100000, **_kwargs):
        """门禁（G-target-leak）需要扫任务输入；只读视图直接回内存快照。"""
        return list(self.tasks.values())[:limit]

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


class ImportLlmIn(BaseModel):
    """机器预标批量导入。labels 只允许契约内标签；category/impact/reasoning/claims 存 provenance。"""

    records: list[dict[str, Any]]
    annotator: str = "LLM"


class AdoptPrelabelIn(BaseModel):
    """人工采纳/改判千问预标 → 记为人工记录（human_single），才可能进 gold。"""

    annotator: str
    labels: dict[str, Any] | None = None
    rationale: dict[str, str] | None = None
    confidence: float = Field(default=0.8, ge=0, le=1)
    elapsed_ms: int = Field(default=0, ge=0)


class PrelabelVerdictIn(BaseModel):
    """人工裁决千问预标：adopted 写人工记录，edited 只记台账（记录由标注台提交），rejected 记原因。"""

    annotator: str
    verdict: str
    note: str = ""
    confidence: float = Field(default=0.8, ge=0, le=1)
    elapsed_ms: int = Field(default=0, ge=0)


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
    calibration_dir: str | None = None,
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
            # P2 派生结果存放位：blind 响应必须物理剥离，否则等于把答案发给标注员
            item.pop("target", None)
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
        # 千问预标：随任务下发供人工对照/采纳。机器来源不进 α、不进 gold（gate.GOLD_SOURCES），
        # 因此展示它不违反盲态——盲态防的是「泄漏真实收益/预测值」，预标本身是要被检验的对象。
        view["prelabel"] = _prelabel_of(task["task_id"])
        return view

    def _prelabel_of(task_id: str) -> dict[str, Any] | None:
        """取该任务的机器预标（label_source=llm_coldstart）。多条时取最新一条。"""
        records = [
            record
            for record in store.list_records(task_id)
            if record.get("label_source") == "llm_coldstart"
        ]
        if not records:
            return None
        latest = max(records, key=lambda record: record.get("created_at") or "")
        provenance = latest.get("provenance") or {}
        return {
            "record_id": latest["record_id"],
            "annotator": latest.get("annotator"),
            # 展示用完整三标签（含 direction），入库 labels 只含契约允许人工的标签
            "labels": provenance.get("labels_all") or latest.get("labels"),
            "rationale": provenance.get("rationale_all") or latest.get("rationale"),
            "confidence": latest.get("confidence"),
            "category": provenance.get("category"),
            "impact": provenance.get("impact"),
            "reasoning": provenance.get("reasoning"),
            "claims": provenance.get("claims"),
            "claims_verdict": provenance.get("claims_verdict"),
            "event_type_novel": provenance.get("event_type_novel"),
        }

    _market_cache: dict[str, Any] = {"stamp": None, "rows": {}}

    def _market_rows() -> dict[str, dict[str, Any]]:
        """读 calibrate claims 产出的 corpus-*.jsonl，按 task_id 索引断言的兑现结果。

        市场裁决=「推理链声称的传导是否被价格兑现」，不是方向标签。没有产出（未跑
        claims / 该事件无断言）就返回空，前端显示「未结算」，**禁止**伪造命中。
        """
        dirs = [Path(db_path).resolve().parent, BASE / "runtime" / "calibration"]
        paths: list[Path] = []
        for folder in dict.fromkeys(dirs):
            paths.extend(sorted(folder.glob("corpus-*.jsonl")))
        stamp = tuple((str(path), path.stat().st_mtime) for path in paths)
        if stamp == _market_cache["stamp"]:
            return _market_cache["rows"]
        rows: dict[str, dict[str, Any]] = {}
        for path in paths:
            try:
                text = path.read_text(encoding="utf-8")
            except OSError:
                continue
            for line in text.splitlines():
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                task_id = str(item.get("task_id") or "")
                if task_id:
                    rows[task_id] = item
        _market_cache.update({"stamp": stamp, "rows": rows})
        return rows

    # ------------------------------------------------------------ 页面与元信息

    @app.get("/", response_class=HTMLResponse)
    def root() -> HTMLResponse:
        # 页面每次请求都从磁盘读，但浏览器会缓存 HTML：不给 no-store 就会出现
        # 「代码改了、页面还是旧版」的假象（2026-12-25 实测踩到）。
        headers = {"Cache-Control": "no-store, must-revalidate"}
        if index_html.is_file():
            return HTMLResponse(index_html.read_text(encoding="utf-8"), headers=headers)
        return HTMLResponse(
            "<h1>65 标注台</h1><p>web/index.html 尚未生成</p>", status_code=200, headers=headers
        )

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

    @app.get("/api/local-session")
    def local_session(request: Request) -> dict[str, Any]:
        """本机开发便利：回传 annotators.json 的 token，供标注台自动填充。

        只对 loopback 客户端开放（非本机一律 403）：token 是标注身份凭证，
        发给远端等于允许冒名提交，α/κ 前提直接失效。
        """
        host = (request.client.host if request.client else "") or ""
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise HTTPException(status_code=403, detail="仅本机可获取本地凭证")
        if auth is None:
            return {"enabled": False, "annotators": {}, "arbiters": {}}
        return {
            "enabled": True,
            "annotators": {name: token for token, name in auth["annotators"].items()},
            "arbiters": {name: token for token, name in auth["arbiters"].items()},
        }

    @app.get("/api/schema")
    def get_schema() -> dict[str, Any]:
        # 扩展枚举（预置六大类 + 千问自建分类）随口径一起下发：不改契约版本，
        # 但人工必须能在页面上选到这些类别，否则「自动扩容」只对机器开放、人工无法抽检。
        extras: dict[str, list[dict[str, Any]]] = {"event_type": []}
        for item in _enum.list_items():
            if str(item.get("status")) not in _enum.USABLE_STATUSES:
                continue
            extras["event_type"].append(
                {
                    "name": item["name"],
                    "status": item.get("status"),
                    "category": item.get("category") or "",
                }
            )
        return {
            "schema_id": schema["schema_id"],
            "schema_version": schema["schema_version"],
            "labels": schema["labels"],
            "units": schema.get("units", {}),
            "quality_gate": schema["quality_gate"],
            "extra_values": extras,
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
        errors = _guard.validate_labels(
            schema, payload.labels, {"event_type": _enum.usable_values()}
        )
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

    # ------------------------------------------------------------ 机器预标（千问）

    @app.post("/api/import-llm")
    def import_llm(payload: ImportLlmIn, request: Request) -> dict[str, Any]:
        """导入千问预标，落库为 label_source=llm_coldstart。

        为什么不进 gold / 不进 α：契约与 gate.GOLD_SOURCES 都排除该来源，
        agree.records_by_task 也只取人工来源——预标只是待检验对象，不是标注结论。
        """
        if auth is not None:
            token = (request.headers.get("X-Arbiter-Token") or "").strip()
            if token not in auth["arbiters"]:
                raise HTTPException(status_code=401, detail="导入预标需要有效仲裁 token")
        ok: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        for item in payload.records:
            task_id = str(item.get("task_id") or "")
            labels_all = item.get("labels") or {}
            # 契约 v1.2.0 起 direction 是派生标签（来源仅 market_outcome/rule），
            # 机器预标不得写入；只把契约允许人工出现的标签入库，其余放 provenance 供展示。
            human = _guard.human_label_names(schema)
            labels = {k: v for k, v in labels_all.items() if k in human}
            # 自行分类的 event_type → 自动注册扩展枚举（pending_review），不降级 unknown
            et_values = next(
                (set(lab["values"]) for lab in schema["labels"] if lab["name"] == "event_type"),
                set(),
            )
            et = labels.get("event_type")
            if et and et not in et_values:
                _enum.ensure_types([et], schema_id=schema["schema_id"], task_id=task_id)
            errors = _guard.validate_labels(schema, labels, {"event_type": _enum.usable_values()})
            rationale_all = dict(item.get("rationale") or {})
            rationale = {k: v for k, v in rationale_all.items() if k in human}
            errors += _guard.validate_rationale(schema, labels, rationale)
            if errors:
                failures.append({"task_id": task_id, "reason": errors})
                continue
            raw_conf = item.get("confidence")
            if isinstance(raw_conf, dict):
                values = [float(v) for v in raw_conf.values() if isinstance(v, numbers.Real)]
                confidence = sum(values) / len(values) if values else 0.6
            else:
                try:
                    confidence = float(raw_conf)
                except (TypeError, ValueError):
                    confidence = 0.6
            try:
                result = store.submit_record(
                    _today(),
                    {
                        "task_id": task_id,
                        "annotator": payload.annotator,
                        "labels": labels,
                        "rationale": rationale,
                        "confidence": max(0.0, min(1.0, confidence)),
                        "elapsed_ms": int(item.get("elapsed_ms") or 0),
                        "label_source": "llm_coldstart",
                        # 契约外字段全部放 provenance，避免与 64 契约标签名冲突
                        "provenance": {
                            "category": item.get("category"),
                            "impact": item.get("impact"),
                            "reasoning": item.get("reasoning"),
                            "claims": item.get("claims"),
                            "claims_verdict": item.get("claims_verdict"),
                            "event_type_novel": item.get("event_type_novel"),
                            "model": item.get("model"),
                            # 完整三标签（含契约禁写的 direction）留作展示与对照
                            "labels_all": labels_all,
                            "rationale_all": rationale_all,
                        },
                    },
                    expected_schema=(schema["schema_id"], schema["schema_version"]),
                )
                ok.append({"task_id": task_id, **result})
            except Exception as exc:  # noqa: BLE001 — 单条失败不该中断整批导入
                failures.append({"task_id": task_id, "reason": f"{type(exc).__name__}: {exc}"})
        return {
            "imported": len(ok),
            "failed": len(failures),
            "ok": ok,
            "failures": failures,
        }

    @app.post("/api/tasks/{task_id}/adopt-prelabel")
    def adopt_prelabel(task_id: str, payload: AdoptPrelabelIn, request: Request) -> dict[str, Any]:
        """采纳（或改判）预标，写一条人工记录；未改判时把预标内容记为 provenance。"""
        _require_annotator(payload.annotator, request)
        prelabel = _prelabel_of(task_id)
        result = _adopt_as_record(
            task_id,
            payload.annotator,
            payload.labels,
            payload.rationale,
            payload.confidence,
            payload.elapsed_ms,
        )
        store.set_prelabel_verdict(
            task_id, payload.annotator, "adopted", "标注台采纳预标", prelabel["record_id"]
        )
        return result

    def _adopt_as_record(
        task_id: str,
        annotator: str,
        labels: dict[str, Any] | None,
        rationale: dict[str, str] | None,
        confidence: float,
        elapsed_ms: int,
    ) -> dict[str, Any]:
        """把预标（或人工改后的版本）落成人工记录。采纳与「裁决=采纳」共用同一条写入口。"""
        prelabel = _prelabel_of(task_id)
        if prelabel is None:
            raise HTTPException(status_code=404, detail="该任务没有千问预标可采纳")
        # 采纳时同样受契约约束：direction 为派生标签，人工也不能写
        human = _guard.human_label_names(schema)
        labels = {k: v for k, v in (labels or prelabel.get("labels") or {}).items() if k in human}
        rationale_all = rationale or (prelabel.get("rationale") or {})
        rationale = {k: v for k, v in rationale_all.items() if k in human}
        errors = _guard.validate_labels(schema, labels, {"event_type": _enum.usable_values()})
        errors += _guard.validate_rationale(schema, labels, rationale)
        if errors:
            raise HTTPException(status_code=422, detail=errors)
        original = {k: v for k, v in (prelabel.get("labels") or {}).items() if k in human}
        try:
            return store.submit_record(
                _today(),
                {
                    "task_id": task_id,
                    "annotator": annotator,
                    "labels": labels,
                    "rationale": rationale,
                    "confidence": confidence,
                    "elapsed_ms": elapsed_ms,
                    "label_source": "human_single",
                    "provenance": {
                        "adopted_from": prelabel["record_id"],
                        "prelabel_labels": prelabel.get("labels"),
                        "changed": labels != original,
                        "category": prelabel.get("category"),
                    },
                },
                expected_schema=(schema["schema_id"], schema["schema_version"]),
            )
        except KeyError:
            raise HTTPException(status_code=404, detail=f"任务不存在: {task_id}") from None
        except _store.SubmissionConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # ------------------------------------------------------------ 人工裁决预标

    @app.get("/api/prelabels")
    def list_prelabels(annotator: str = Query(...), status: str = "pending") -> dict[str, Any]:
        """人工裁决队列：有千问预标、按裁决台账过滤出待裁决/已裁决。

        裁决不改变 gold 口径——采纳走 adopt 入口写 human_single；驳回只进台账，
        任务不会自动进 gold（gold 仍由门禁按来源挑选）。
        """
        if annotator not in ANNOTATORS:
            raise HTTPException(status_code=400, detail=f"未知标注员: {annotator}")
        verdicts = store.prelabel_verdicts()
        market = _market_rows()
        # 已有人工记录 = 已经裁决过（采纳/改判都会写人工记录）：台账可能因历史原因缺失，
        # 不能因此把已采纳的题重新塞回待裁决队列（否则点击采纳必 409）。
        ruled: dict[str, dict[str, Any]] = {}
        for record in store.list_all_records():
            if record.get("label_source") not in _guard.HUMAN_SOURCES:
                continue
            provenance = record.get("provenance") or {}
            ruled[record["task_id"]] = {
                "task_id": record["task_id"],
                "annotator": record.get("annotator"),
                "verdict": "adopted" if provenance.get("adopted_from") else "edited",
                "note": "历史人工记录（台账回溯）",
                "created_at": record.get("created_at"),
            }
        items: list[dict[str, Any]] = []
        tasks = store.list_tasks(annotator=annotator, limit=10000)
        prelabeled_total = 0
        for task in tasks:
            prelabel = _prelabel_of(task["task_id"])
            if prelabel is None:
                continue
            prelabeled_total += 1
            verdict = verdicts.get(task["task_id"]) or ruled.get(task["task_id"])
            if status == "pending" and verdict is not None:
                continue
            if status == "done" and verdict is None:
                continue
            view = _public_task(task, annotator)
            settled = market.get(task["task_id"])
            view["market"] = (
                {
                    "claim_verdict": settled.get("claim_verdict"),
                    "claim_hit_rate": settled.get("claim_hit_rate"),
                    "claim_detail": settled.get("claim_detail"),
                    "target_window": settled.get("target_window"),
                }
                if settled
                else None
            )
            view["verdict"] = verdict
            items.append(view)
        pending = (
            sum(1 for view in items if view["verdict"] is None)
            if status == "all"
            else (len(items) if status == "pending" else 0)
        )
        return {
            "items": items,
            "pending": pending,
            "total": len(items),
            # 队列为空时前端要能说清「是没任务还是没预标」——空态不能只显示 0 题
            "tasks_total": len(tasks),
            "prelabeled_total": prelabeled_total,
        }

    @app.post("/api/tasks/{task_id}/prelabel-verdict")
    def prelabel_verdict(
        task_id: str, payload: PrelabelVerdictIn, request: Request
    ) -> dict[str, Any]:
        """三态裁决：adopted（写人工记录）/ edited（记录由标注台提交后补记）/ rejected（记原因）。"""
        _require_annotator(payload.annotator, request)
        if payload.verdict not in _store.Store.PRELABEL_VERDICTS:
            raise HTTPException(
                status_code=400,
                detail=f"非法裁决: {payload.verdict}（可选 {_store.Store.PRELABEL_VERDICTS}）",
            )
        prelabel = _prelabel_of(task_id)
        if prelabel is None:
            raise HTTPException(status_code=404, detail="该任务没有千问预标可裁决")
        note = payload.note.strip()
        if payload.verdict == "rejected" and len(note) < 2:
            raise HTTPException(
                status_code=422, detail="驳回必须写原因（≥2 字），否则无法复盘教师模型错在哪"
            )
        record = None
        if payload.verdict == "adopted":
            record = _adopt_as_record(
                task_id, payload.annotator, None, None, payload.confidence, payload.elapsed_ms
            )
        verdict = store.set_prelabel_verdict(
            task_id, payload.annotator, payload.verdict, note, prelabel["record_id"]
        )
        return {"verdict": verdict, "record": record}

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

    # ------------------------------------------------------------ 复盘（只读）

    def _calibration_dir() -> Path | None:
        """定位 calibrate 产物目录：显式传入优先，否则按「库同目录 → 其 calibration 子目录 → 仓内默认」。"""
        if calibration_dir:
            folders = [Path(calibration_dir)]
        else:
            root = Path(db_path).resolve().parent
            folders = [root, root / "calibration", BASE / "runtime" / "calibration"]
        for folder in folders:
            if folder.is_dir() and any(folder.glob("cross-detail*.jsonl")):
                return folder
        return None

    def _review_row(row: dict[str, Any], tau: float) -> dict[str, Any]:
        """把 cross-detail 的一行转成复盘视图：目标值 + 篮子收益 + LLM/客观一致性。"""
        window = str(row.get("primary_window") or "T0")
        risk = row.get(f"risk_on_{window}")
        macro = row.get(f"macro_{window}")
        derived = _target.derive_direction(risk, tau)
        llm = row.get("direction")
        consistent = (
            None
            if derived == "unknown" or llm not in {"positive", "negative", "neutral"}
            else derived == llm
        )
        symbols = ["risk_on", "macro", "safe_haven", "usd", *_target.cross_asset.BASKET]
        returns = {
            window_key: {
                symbol: row[f"{symbol}_{window_key}"]
                for symbol in symbols
                if row.get(f"{symbol}_{window_key}") is not None
            }
            for window_key in ("T0", "T1")
        }
        # M2 口径随响应一起下发：语义、SIGN_MAP、主窗口同向判定都由后端给，
        # 前端只渲染不重算（复合口径与 10 标的必须分开，不能把 risk_on 等复合键混进资产表）。
        basket = _target.cross_asset.BASKET
        signs = _target.cross_asset.SIGN_MAP
        assets = []
        for symbol, semantic in basket.items():
            sign = int(signs.get(symbol, 1))
            primary = row.get(f"{symbol}_{window}")
            aligned = (
                "na"
                if sign == 0 or primary is None
                else ("same" if primary * sign > 0 else "reverse")
            )
            assets.append(
                {
                    "symbol": symbol,
                    "semantic": semantic,
                    "sign": sign,
                    "ret_T0": row.get(f"{symbol}_T0"),
                    "ret_T1": row.get(f"{symbol}_T1"),
                    "aligned": aligned,
                }
            )
        return {
            "task_id": row.get("task_id"),
            "as_of": row.get("as_of"),
            "ts": row.get("ts"),
            "text": row.get("text"),
            "event_type": row.get("event_type"),
            "window": window,
            "target_risk_on_24h": risk,
            "target_macro_24h": macro,
            "neutral_tau": tau,
            "derived_direction": derived,
            "llm_direction": llm,
            "consistent": consistent,
            "reasoning": row.get("reasoning"),
            "returns": returns,
            "assets": assets,
        }

    @app.get("/api/review/targets")
    def review_targets(
        limit: int = Query(default=50, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        """复盘只读视图：读校准产物 cross-detail.jsonl，路由内**不重算**。

        为什么只读缓存：复盘是「当时判定的证据」，重算会随缓存更新漂移，与 AUDIT 引用
        的数字对不上；要重算走 `scripts/calibrate.py cross`。缓存缺失时给空态 + 复现命令。
        """
        hint = "python3 65-标注系统工程/scripts/calibrate.py cross --refresh"
        folder = _calibration_dir()
        if folder is None:
            return {
                "ok": True,
                "source": None,
                "count": 0,
                "total": 0,
                "offset": offset,
                "limit": limit,
                "tau": _target.DEFAULT_TAU,
                "min_members": _target.cross_asset.MIN_MEMBERS,
                "items": [],
                "hint": hint,
            }
        path = sorted(folder.glob("cross-detail*.jsonl"))[0]
        tau = _target.DEFAULT_TAU
        summary_path = folder / "cross.json"
        if summary_path.is_file():
            try:
                tau = float(json.loads(summary_path.read_text(encoding="utf-8")).get("tau") or tau)
            except (ValueError, OSError):
                tau = _target.DEFAULT_TAU
        rows: list[dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        page = rows[offset : offset + limit]
        return {
            "ok": True,
            "source": str(path),
            "count": len(page),
            "total": len(rows),
            "offset": offset,
            "limit": limit,
            "tau": tau,
            "min_members": _target.cross_asset.MIN_MEMBERS,
            "items": [_review_row(row, tau) for row in page],
        }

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
