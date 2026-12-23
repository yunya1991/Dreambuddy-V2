"""adapter 契约：64 只做胶水，不参与调参（SPEC C14）。

为什么要有能力声明 ``requires_context``：
23 域需要 history/regime/transition/availability 等上下文才能复现生产表现。
历史上「评测时喂了、生产时没喂」是假改善的主要来源之一，
所以 adapter 必须把依赖显式声明出来，由 64 在编排时校验，而不是藏在实现里。
"""

from __future__ import annotations

from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

REQUIRED_METHODS = ("prepare", "train", "predict", "evaluate")


@runtime_checkable
class TrainingAdapter(Protocol):
    """域内训练的唯一对外接口。实现留在各域，64 只按此契约调用。"""

    domain: str
    adapter_id: str
    requires_context: tuple[str, ...]

    def prepare(self, spec: Mapping[str, Any]) -> Any:
        """按 spec 准备数据集（只读，不写生产表）。"""

    def train(self, spec: Mapping[str, Any], dataset: Any) -> Mapping[str, Any]:
        """训练并返回产物描述（artifact_uri/artifact_format 等）。"""

    def predict(self, artifact: Mapping[str, Any], rows: Sequence[Mapping]) -> Sequence[float]:
        """产出概率/分值，长度必须与 rows 一致。"""

    def evaluate(self, predictions: Sequence[float], labels: Sequence[int]) -> Mapping[str, Any]:
        """返回主指标；不得自行改写判据。"""


def validate_adapter(adapter: Any) -> None:
    """校验 adapter 是否满足契约，不合规直接 ValueError。"""
    for attribute in ("domain", "adapter_id"):
        value = getattr(adapter, attribute, None)
        if not isinstance(value, str) or not value:
            raise ValueError(f"adapter 缺少合法 {attribute}")

    domain = adapter.domain
    if not (len(domain) == 2 and domain.isdigit()):
        raise ValueError(f"adapter.domain 必须是两位域号，当前 {domain!r}")

    if not hasattr(adapter, "requires_context"):
        raise ValueError(
            f"adapter {adapter.adapter_id} 缺少 requires_context 声明"
            "（生产上下文依赖必须显式，禁止隐式）"
        )
    context = adapter.requires_context
    if not isinstance(context, (tuple, list)):
        raise ValueError("requires_context 必须是 tuple/list")
    for item in context:
        if not isinstance(item, str):
            raise ValueError(f"requires_context 只能含字符串，发现 {item!r}")

    for method in REQUIRED_METHODS:
        if not callable(getattr(adapter, method, None)):
            raise ValueError(f"adapter {adapter.adapter_id} 缺少方法 {method}")
