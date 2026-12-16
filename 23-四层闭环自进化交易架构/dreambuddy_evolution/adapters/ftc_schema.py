"""
ftc_schema — 金融思维链（Financial Thinking Chain）数据结构定义

FTC 三步基因类型:
  - condition: 可观测条件（执行）— 有 data_required + threshold
  - inference: 因果推理步骤（不执行，仅用于知识对齐+可解释）— 有 logic + knowledge_ref
  - action: 交易动作（执行）— 有 gene_ref (AC-*)

关键约束:
  - inference 步骤不参与回测执行，仅用于知识相似度对齐和人类可读的因果解释
  - condition + action 必须形成完整执行链
  - 每条 FTC 有 knowledge_alignment 字段，记录与金融知识锚点的相似度
"""

from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Literal, Optional

StepType = Literal["condition", "inference", "action"]
Track = Literal["exploit", "mixed", "explore", "discard"]
Source = Literal["experience_seed", "exploration", "ripple", "reflection", "mutation"]


@dataclass
class FTCStep:
    """FTC 的单一步骤"""

    step_id: str
    type: StepType
    description: str

    # condition 专用
    gene_ref: Optional[str] = None  # 如 "CD-VOL-SURGE"
    data_required: list[str] = field(default_factory=list)
    threshold: Optional[float] = None

    # inference 专用
    logic: Optional[str] = None  # 因果推理文本
    knowledge_ref: Optional[str] = None  # 关联的金融理论名

    # action 专用
    # action 也用 gene_ref (如 "AC-LONG")

    depends_on: list[str] = field(default_factory=list)  # 依赖的 step_id 列表

    def to_dict(self) -> dict:
        d = asdict(self)
        # 移除 None 值的可选字段，保持简洁
        return {k: v for k, v in d.items() if v is not None}


@dataclass
class KnowledgeAlignment:
    """FTC 与某个金融知识锚点的相似度"""

    theory: str
    similarity: float  # 0.0 - 1.0


@dataclass
class FTC:
    """金融思维链"""

    ftc_id: str
    name: str
    steps: list[FTCStep] = field(default_factory=list)
    knowledge_alignment: list[KnowledgeAlignment] = field(default_factory=list)
    source: Source = "experience_seed"

    # 运行时状态。ess/n_samples 保留旧含义（合成回测），新代码应优先使用
    # backtest_ess/n_backtest 以及分证据源的在线字段。
    ess: Optional[float] = None
    n_samples: int = 0
    track: Track = "exploit"  # 默认利用轨道，由编排器根据相似度重算
    is_active: bool = True

    # 合成回测证据（不得覆盖在线统计）
    n_backtest: int = 0
    backtest_ess: Optional[float] = None
    backtest_h: Optional[float] = None
    backtest_s: Optional[float] = None
    backtest_updated_at: Optional[str] = None

    # FTC 影子方向评价（独立 horizon 事件更新）
    n_live_direction: int = 0
    direction_h: Optional[float] = None
    direction_s: Optional[float] = None
    direction_ess: Optional[float] = None
    direction_updated_at: Optional[str] = None

    # 实际仓位覆盖结果（整笔决策全平后更新）
    n_live_execution: int = 0
    execution_h: Optional[float] = None
    execution_s: Optional[float] = None
    execution_ess: Optional[float] = None
    live_execution_pnl: float = 0.0
    live_execution_fees: float = 0.0
    live_execution_risk_adjusted_pnl: float = 0.0
    execution_updated_at: Optional[str] = None

    # 生命周期/审计。knowledge_track 与当前 track 分开，避免相似度淘汰
    # 把“新来源、尚无在线证据”的候选永久排除在观察池之外。
    knowledge_track: Optional[Track] = None
    observation_eligible: bool = False
    evidence_status: str = "insufficient"
    track_reason: str = ""
    evidence_source: str = "synthetic_backtest"
    rule_version: str = "ftc-state-v1"
    state_updated_at: Optional[str] = None
    legacy_unmapped: bool = False
    content_hash: Optional[str] = None

    def __setattr__(self, name: str, value: Any) -> None:
        old = self.__dict__.get(name)
        object.__setattr__(self, name, value)
        if name.startswith("_") or name == "state_updated_at" or old == value:
            return
        object.__setattr__(self, "_last_changed_field", name)
        callback = self.__dict__.get("_on_change")
        if callback is not None:
            callback(self)

    def set_change_callback(self, callback: Optional[Any]) -> None:
        object.__setattr__(self, "_on_change", callback)

    def to_dict(self) -> dict:
        data = {
            field.name: getattr(self, field.name)
            for field in fields(self)
            if field.name not in {"steps", "knowledge_alignment"}
        }
        data["steps"] = [s.to_dict() for s in self.steps]
        data["knowledge_alignment"] = [asdict(ka) for ka in self.knowledge_alignment]
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FTC":
        """反序列化新旧状态；旧 n_samples 只映射为合成回测样本。"""
        known = {f.name for f in fields(cls)}
        values = {key: value for key, value in data.items() if key in known}
        values["steps"] = [
            step if isinstance(step, FTCStep) else FTCStep(**step) for step in data.get("steps", [])
        ]
        values["knowledge_alignment"] = [
            item if isinstance(item, KnowledgeAlignment) else KnowledgeAlignment(**item)
            for item in data.get("knowledge_alignment", [])
        ]

        if "n_backtest" not in values:
            values["n_backtest"] = int(data.get("n_samples") or 0)
        if "backtest_ess" not in values and data.get("ess") is not None:
            values["backtest_ess"] = data["ess"]
        if "knowledge_track" not in values:
            values["knowledge_track"] = data.get("track")
        if "evidence_status" not in values:
            values["evidence_status"] = (
                "ready"
                if int(values.get("n_live_direction") or 0)
                + int(values.get("n_live_execution") or 0)
                > 0
                else "insufficient"
            )
        return cls(**values)

    @property
    def max_similarity(self) -> float:
        """返回与所有知识锚点的最高相似度"""
        if not self.knowledge_alignment:
            return 0.0
        return max(ka.similarity for ka in self.knowledge_alignment)

    @property
    def condition_steps(self) -> list[FTCStep]:
        return [s for s in self.steps if s.type == "condition"]

    @property
    def inference_steps(self) -> list[FTCStep]:
        return [s for s in self.steps if s.type == "inference"]

    @property
    def action_steps(self) -> list[FTCStep]:
        return [s for s in self.steps if s.type == "action"]

    def has_executable_chain(self) -> bool:
        """检查 condition + action 是否形成完整执行链"""
        return len(self.condition_steps) > 0 and len(self.action_steps) > 0


def gen_ftc_id(prefix: str = "FTC") -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8].upper()}"


def gen_step_id() -> str:
    return f"S{uuid.uuid4().hex[:4].upper()}"
