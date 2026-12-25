"""65 · LLM 预标注器（校准实验用）：影响裁决 + 推理链 + 三标签。

定位（硬约束）：
- **不直接进 gold**：产出 `label_source=llm_coldstart`，只能进「待人审队列」（64 C10）；
- **推理链不含未来收益**：`reasoning` 是学生模型要学的内容，`forward_return_24h` 只作校验元数据，
  由 `calibrate.py verify` 单独读取，绝不进入 prompt 或 assistant；
- 后端为本地 MLX（`Qwen3.5-4B-MLX-4bit`），贪婪解码保证可复算。

输出结构（assistant 侧）：
    impact:    {has_impact, scope, channel, horizon}
    reasoning: 「主体+工具 → 中间变量 → 受影响资产类 → 时滞」四段推理链（≤300 字）
    labels:    {event_type, direction, importance}
    rationale: 每标签一句可复核判据（≤120 字）
    confidence:{event_type, direction, impact}
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable

MODEL_ID = "mlx-community/Qwen3.5-4B-MLX-4bit"

ALLOWED: dict[str, tuple[str, ...]] = {
    "category": (
        "macro_policy",
        "macro_data",
        "geopolitics",
        "tech_innovation",
        "industry_news",
        "single_asset",
        "other",
    ),
    "event_type": ("monetary_policy", "macro_data", "fiscal_policy", "unknown"),
    "direction": ("positive", "negative", "neutral"),
    "importance": ("1", "2", "3", "4", "5"),
}

#: 64 契约标签名。category（L1 大类）是归档维度，只能放顶层 ——
#: 混进 labels 会被契约判「未定义的标签」，整条预标作废。
LABEL_KEYS = ("event_type", "direction", "importance")

#: L1 大类 → 中文与典型 L2 细类（写进 prompt 供模型参照；L1 固定枚举，未知归 other）
CATEGORY_HINTS: dict[str, str] = {
    "macro_policy": "宏观经济政策（货币/财政/监管：加息降息、QE、赤字、税收、证券法规）",
    "macro_data": "宏观经济数据（CPI、非农、GDP、PMI、零售、失业率等统计发布）",
    "geopolitics": "地缘（战争、制裁、选举、贸易战、外交冲突、能源供给中断）",
    "tech_innovation": "技术创新（AI 突破、协议升级、量子计算、密码学、基础设施技术风险）",
    "industry_news": "行业内新闻（交易所动态、资金流、并购合作、行业人事、行业丑闻）",
    "single_asset": "单独代币或个股（上币、解锁、单一标的被黑、财报、项目方动作）",
    "other": "以上都不属于的真噪音（纯营销文案、纯社交话题）",
}

SCOPES = ("single_asset", "multi_asset", "market_wide", "none")
CHANNELS = ("liquidity", "risk_appetite", "regulation", "fundamentals", "technicals", "none")
HORIZONS = ("minutes", "hours", "days", "none")

#: 可验证断言的资产取值域与期望方向。与 ``core/cross_asset.BASKET`` 必须一致，
#: 由 ``tests/test_llm_labeler.py`` 的同步断言守住（不一致即测试失败，不靠人记）。
CLAIM_ASSETS = ("SPY", "QQQ", "IWM", "HYG", "TLT", "GLD", "UUP", "USO", "BTC-USD", "ETH-USD")
EXPECTS = ("up", "down", "flat")
#: 单条事件最多几条断言：多了模型会凑数，且验证成本上升
MAX_CLAIMS = 6
#: 自行分类的命名规范：英文小写蛇形，2-24 字符（不接受中文/空格，便于后续归并与契约扩展）
_NOVEL_EVENT_TYPE = re.compile(r"^[a-z][a-z0-9_]{1,23}$")

SYSTEM = (
    "你是金融事件标注专家。只输出一个 JSON 对象，不要解释、不要 Markdown 围栏、不要多余文字，"
    "不要输出思考过程。所有文本字段用中文（枚举值除外）。"
    "你**不知道**事件之后的价格走势，必须只依据事件本身推理，禁止猜测「实际涨跌」。"
)

RULES = """第零步 先归档分类（不同类别的验证口径不同，必须先分类）：
   - category 只能取：[macro_policy, macro_data, geopolitics, tech_innovation, industry_news, single_asset, other]
     macro_policy=货币/财政/监管政策；macro_data=CPI/非农/GDP/PMI 等统计发布；
     geopolitics=战争/制裁/选举/贸易战/能源中断；tech_innovation=AI/协议升级/量子/密码学等技术事件；
     industry_news=交易所动态/资金流/并购合作等行业新闻；single_asset=单一代币或个股（上币/解锁/被黑/财报）；
     other=纯营销文案/纯社交话题等真噪音。
   - 归类决定后续口径：宏观类（macro_policy/macro_data）必须给跨资产断言；地缘类看避险资产（GLD/UUP/TLT）；
     单资产类只写该标的本身。
第一步 裁决影响：这条新闻是否会改变风险资产（crypto）的价格预期？
   - 常规披露、营销活动、无新增信息的复述 → has_impact=false，direction=neutral，
     importance 取 1-2，reasoning 写清「为何无影响」。
第二步 若有影响，给出结构化裁决：
   - channel ∈ [liquidity, risk_appetite, regulation, fundamentals, technicals]
   - scope ∈ [single_asset, multi_asset, market_wide]
   - horizon ∈ [minutes, hours, days]
第三步 写推理链（≤300 字），必须按四段：
   「主体+工具 → 中间变量 → 受影响资产类别 → 时滞」
   例：美联储降息50bp → 无风险利率下行、贴现率下降 → crypto 等高 beta 风险资产估值抬升 → 1-4 小时先反应
   禁止空话（如「市场情绪良好」「影响较大」），每一段都要能复核。
第四步 先判「作用对象」，再给可验证断言 claims（1-6 条，推理链的「谁受益/谁受损」必须落成可检验条目）：
   - asset 只能取：SPY/QQQ/IWM/HYG/TLT/GLD/UUP/USO/BTC-USD/ETH-USD
   - expect ∈ [up, down, flat]：该资产在事件窗口内的**方向**（不是幅度）
   - mechanism：一句话说明传导机制（如「实际利率上行压低久期资产」）
   - horizon ∈ [minutes, hours, days]
   - 作用对象分派（决定必须写哪类资产）：
     a) 宏观型：主体是央行/统计口径/财政（加息降息、非农、CPI、FOMC、财政赤字等）→
        至少 2 条断言必须落在宏观资产 TLT/UUP/SPY/QQQ/GLD 上（这类信息天然跨资产）；
     b) 单类别型：只作用于某一资产类别（如「量子计算威胁比特币」「加密交易所被黑」
        「某条链的协议漏洞」）→ 只写该类别的资产（BTC-USD/ETH-USD），不要硬套宏观资产；
     c) 判不准的一律按 b) 处理（宁少不乱）。
   - 只写你有机制依据的资产；无依据的资产不要列（宁缺勿凑）
第五步 三标签按规则判定：
1. event_type ∈ [monetary_policy, macro_data, fiscal_policy, unknown] 或**自行分类**：
   - 按「主体 + 工具」判：央行用利率/准备金 → monetary_policy；财政部/税/预算/赤字 → fiscal_policy；
     就业/CPI/GDP 等统计 → macro_data；
   - 说话人不等于主体（财政部长评论降息 → monetary_policy）；
   - 上述三类都不贴切时，**允许你自行分类**，给出蛇形命名的新类别（如 security_incident、
     tech_risk、exchange_event、regulatory_enforcement、protocol_upgrade），并置 event_type_novel=true；
     命名用英文小写+下划线，2-24 字符，不要用中文或空格；
   - unknown 只用于「与市场定价无关」的真噪音（纯营销文案、纯社交话题、纯人事变动），
     不再作为「我归不了类」的兜底；判不准时必须自行分类而不是丢 unknown。
2. direction ∈ [positive, negative, neutral]：该事件对 crypto 的**预期**方向。
3. importance ∈ [1,2,3,4,5]（有序）：先判范围再判强度。
   5=全球定价锚；4=多资产类显著；3=单资产类显著；2=局部/单一标的；1=噪音级。拿不准取较低档。
自行分类的类别会被人工抽检，请按你能解释清楚的标准命名，并在 rationale.event_type 里写明归类依据。
event_type 必须与 category 自洽：monetary_policy/fiscal_policy → macro_policy；统计类 → macro_data；
战争/制裁 → geopolitics；协议升级/AI/量子 → tech_innovation；交易所/资金流 → industry_news；
单币/单股动作 → single_asset；分类与细类冲突时以 category 为准并说明理由。"""


#: 网页千问用的精简规则（单行、≤900 字符）。
#: 为什么需要单独一份：网页端是逐字符键入，prompt 长度直接等于耗时（2500 字符约 4 分钟，
#: 900 字符约 1.5 分钟）；且 chat 常驻模式按行读入，多行 prompt 会被拆成多条提问。
COMPACT_RULES = (
    "标注一条新闻，只输出一个 JSON 对象（无解释、无 Markdown 围栏、不要思维过程）。"
    "禁止猜测实际涨跌，只依据事件本身推理。模板："
    '{"category":"macro_policy|macro_data|geopolitics|tech_innovation|industry_news|single_asset|other",'
    '"impact":{"has_impact":true,"scope":"single_asset|multi_asset|market_wide",'
    '"channel":"liquidity|risk_appetite|regulation|fundamentals|technicals",'
    '"horizon":"minutes|hours|days"},"reasoning":"≤200字：主体+工具→中间变量→受影响资产类别→时滞",'
    '"claims":[{"asset":"SPY|QQQ|IWM|HYG|TLT|GLD|UUP|USO|BTC-USD|ETH-USD",'
    '"expect":"up|down|flat","mechanism":"≤40字传导机制","horizon":"minutes|hours|days"}],'
    '"event_type":"monetary_policy|macro_data|fiscal_policy|unknown 或自行蛇形命名(英文小写+下划线2-24字符)",'
    '"direction":"positive|negative|neutral","importance":1,'
    '"rationale":{"category":"归类依据≤40字","event_type":"归类依据≤60字","direction":"","importance":""},'
    '"confidence":{"category":0.85,"event_type":0.8,"direction":0.6,"impact":0.7}}。'
    "规则：①category 先归档：macro_policy=货币/财政/监管政策，macro_data=CPI/非农/GDP统计，"
    "geopolitics=战争/制裁/选举/贸易战，tech_innovation=AI/协议升级/量子技术，"
    "industry_news=交易所/资金流/并购，single_asset=单一代币或个股，other=纯营销/纯社交噪音；"
    "②宏观类(macro_policy/macro_data)至少2条claims落TLT/UUP/SPY/QQQ/GLD；地缘类看避险GLD/UUP/TLT；"
    "③单类别型（量子攻击比特币、上币、单链漏洞）只写BTC-USD/ETH-USD或该标的，别硬套宏观；"
    "④claims只写有机制依据的，宁缺勿凑。"
    "直接输出 JSON，不要反问、不要提议后续服务、不要附加任何说明。"
)


def build_user_prompt(
    text: str, context: dict[str, Any] | None = None, compact: bool = False
) -> str:
    """构造标注指令。**不注入**任何 hint / 收益 / 预测字段。

    ``compact=True`` 供网页千问用：规则压成单行（逐字符键入，长度即耗时）。
    """
    context = context or {}
    meta = []
    if context.get("as_of"):
        meta.append(f"时间: {str(context['as_of'])[:10]}")
    if context.get("asset_classes"):
        meta.append("涉及资产类: " + ",".join(map(str, context["asset_classes"])))
    head = " ".join(meta)
    if compact:
        return (
            f"事件标题：{text}（{head}）\n\n{COMPACT_RULES}"
            if head
            else f"事件标题：{text}\n\n{COMPACT_RULES}"
        )
    return (
        f"事件标题：{text}\n"
        + (f"{head}\n" if head else "")
        + "\n"
        + RULES
        + "\n\n只输出如下 JSON（reasoning ≤300 字，rationale 每条 ≤120 字，confidence 为 0-1）：\n"
        '{"impact":{"has_impact":true,"scope":"","channel":"","horizon":""},'
        '"reasoning":"",'
        '"claims":[{"asset":"","expect":"","mechanism":"","horizon":""}],'
        '"event_type":"","direction":"","importance":0,'
        '"rationale":{"event_type":"","direction":"","importance":""},'
        '"confidence":{"event_type":0.0,"direction":0.0,"impact":0.0}}'
    )


_ENUMS = {"scope": SCOPES, "channel": CHANNELS, "horizon": HORIZONS}
_DECODER = json.JSONDecoder()


def _first_json_object(raw: str) -> dict[str, Any] | None:
    """取输出中**第一个完整**的 JSON 对象。

    不能只靠正则 ``\\{[\\s\\S]*\\}``：模型偶尔会吐两个对象或 JSON 后再续一段话，
    贪婪匹配会把尾巴一起包进去，``json.loads`` 直接报 ``Extra data``。
    这里逐个大括号起点试 ``raw_decode``，命中即停，天然忽略前后杂音。
    """
    index = raw.find("{")
    while index != -1:
        try:
            payload, _ = _DECODER.raw_decode(raw, index)
        except json.JSONDecodeError:
            index = raw.find("{", index + 1)
            continue
        if isinstance(payload, dict):
            return payload
        index = raw.find("{", index + 1)
    return None


def _normalize_impact(payload: dict[str, Any]) -> dict[str, Any]:
    """影响裁决归一化；缺失或非法一律降级，不因它判整条失败。"""
    raw = payload.get("impact")
    if not isinstance(raw, dict):
        return {"has_impact": None, "scope": "none", "channel": "none", "horizon": "none"}
    has_impact = raw.get("has_impact")
    impact: dict[str, Any] = {
        "has_impact": bool(has_impact) if isinstance(has_impact, bool) else None
    }
    for name, allowed in _ENUMS.items():
        value = str(raw.get(name) or "none").strip()
        impact[name] = value if value in allowed else "none"
    return impact


def _normalize_claims(payload: dict[str, Any]) -> list[dict[str, str]]:
    """解析可验证断言。非法条目**丢弃而不是整条失败**（一条脏断言不该毁掉全部标注）。"""
    raw = payload.get("claims")
    if not isinstance(raw, list):
        return []
    claims: list[dict[str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        asset = str(item.get("asset") or "").strip().upper()
        expect = str(item.get("expect") or "").strip().lower()
        if asset not in CLAIM_ASSETS or expect not in EXPECTS:
            continue
        horizon = str(item.get("horizon") or "hours").strip().lower()
        claims.append(
            {
                "asset": asset,
                "expect": expect,
                "mechanism": str(item.get("mechanism") or "").strip()[:60],
                "horizon": horizon if horizon in HORIZONS else "hours",
            }
        )
        if len(claims) >= MAX_CLAIMS:
            break
    return claims


def parse_label_json(raw: str) -> dict[str, Any]:
    """解析 LLM 输出。成功返回 labels/impact/reasoning/rationale/confidence。"""
    if not raw or not raw.strip():
        return {"ok": False, "reason": "空输出"}
    payload = _first_json_object(raw)
    if payload is None:
        # 网页千问会把 JSON 整体放进字符串再转义（`{\"a\":1}`），首轮配平必然失败；
        # 只在失败路径做一次反转义重试，避免破坏正常 JSON 文本里的合法引号。
        payload = _first_json_object(raw.replace('\\"', '"').replace("\\\\", "\\"))
    if payload is None:
        reason = "JSON 不完整或被截断" if "{" in raw else "未找到 JSON 对象"
        return {"ok": False, "reason": reason, "raw_head": raw[:600], "raw_len": len(raw)}

    labels: dict[str, str] = {}
    event_type_novel = False
    for name, allowed in ALLOWED.items():
        value = payload.get(name)
        if value is None:
            return {"ok": False, "reason": f"缺少标签 {name}"}
        text = str(value).strip()
        if name == "importance":
            text = text.replace("档", "").replace("级", "").strip()
            if text.endswith(".0"):
                text = text[:-2]
        if name == "event_type" and text not in allowed:
            # 允许模型自行分类（用户 2026-12-25 确认）：合法蛇形命名即接受并标记 novel，
            # 供后续人工抽检；非法命名（中文/空格/超长）仍判失败。
            if not _NOVEL_EVENT_TYPE.match(text):
                return {"ok": False, "reason": f"event_type 命名非法: {text}"}
            labels[name] = text
            event_type_novel = True
            continue
        if text not in allowed:
            return {"ok": False, "reason": f"{name} 取值非法: {text}"}
        labels[name] = text

    rationale: dict[str, str] = {}
    raw_rationale = payload.get("rationale")
    if isinstance(raw_rationale, dict):
        for name in ALLOWED:
            value = raw_rationale.get(name)
            if isinstance(value, str) and value.strip():
                rationale[name] = value.strip()[:120]

    confidence: dict[str, float] = {}
    raw_conf = payload.get("confidence")
    if isinstance(raw_conf, dict):
        for name in ("event_type", "direction", "importance", "impact"):
            try:
                confidence[name] = max(0.0, min(1.0, float(raw_conf.get(name))))
            except (TypeError, ValueError):
                continue

    reasoning = str(payload.get("reasoning") or "").strip()[:300]

    return {
        "ok": True,
        "labels": labels,
        # 自行分类标记：True 表示 event_type 不在固定枚举内，需人工抽检后才可进 gold
        "event_type_novel": event_type_novel,
        "impact": _normalize_impact(payload),
        "reasoning": reasoning,
        "claims": _normalize_claims(payload),
        "rationale": rationale,
        "confidence": confidence,
    }


class LocalMlxClient:
    """本地 MLX 生成（懒加载；首次调用约 10-20s）。

    注意：**必须关闭 thinking**（``enable_thinking=False``）。Qwen3 系默认先输出一大段
    英文思维链，640 token 预算会被耗尽在思考里，导致拿不到 JSON；关闭后模板会插入
    空的 ``<think></think>`` 直接进正文。
    """

    def __init__(self, model_id: str = MODEL_ID, max_tokens: int = 1024, temperature: float = 0.0):
        self.model_id = model_id
        self.max_tokens = max_tokens
        self.temperature = temperature
        self._model = None
        self._tokenizer = None

    def _ensure(self) -> None:
        if self._model is not None:
            return
        from mlx_lm import load

        self._model, self._tokenizer = load(self.model_id)

    def __call__(self, system: str, user: str) -> str:
        self._ensure()
        from mlx_lm import generate

        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        try:
            prompt = self._tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True, enable_thinking=False
            )
        except TypeError:  # 旧模板不支持该开关
            prompt = self._tokenizer.apply_chat_template(
                messages, tokenize=False, add_generation_prompt=True
            )
        try:
            from mlx_lm.sample_utils import make_sampler

            sampler = make_sampler(temp=self.temperature)
            return generate(
                self._model,
                self._tokenizer,
                prompt=prompt,
                max_tokens=self.max_tokens,
                sampler=sampler,
                verbose=False,
            )
        except ImportError:
            return generate(
                self._model,
                self._tokenizer,
                prompt=prompt,
                max_tokens=self.max_tokens,
                verbose=False,
            )


def label_one(
    client: Callable[[str, str], str],
    text: str,
    context: dict[str, Any] | None = None,
    compact: bool = False,
    retries: int = 1,
):
    """标注单条；失败**同会话重试一次并附纠错提示**，异常不中断批量。

    为什么重试带纠错：网页千问实测失败集中在三类——空回复、漏字段、回自然语言而非 JSON。
    原样重发命中率低，但把上次失败原因写回去（「必须包含 category」）能显著纠正；
    常驻会话重试不重开窗，无额外窗口开销。
    """
    last_reason = "未知失败"
    last_parsed: dict[str, Any] | None = None
    for attempt in range(retries + 1):
        hint = ""
        if attempt:
            hint = (
                f"\n\n注意：上次输出无法使用（{last_reason}）。"
                "请严格只输出一个 JSON 对象，必须包含 category/event_type/direction/importance/"
                "impact/reasoning/claims 七个字段，不要任何解释文字。"
            )
        try:
            raw = client(SYSTEM, build_user_prompt(text, context, compact=compact) + hint)
        except Exception as exc:  # noqa: BLE001 — 单条失败不该终止整批
            last_reason = f"调用异常: {type(exc).__name__}: {exc}"
            continue
        parsed = parse_label_json(raw)
        if parsed["ok"]:
            return parsed
        last_reason = str(parsed.get("reason") or "解析失败")
        parsed["raw"] = raw[:400]
        last_parsed = parsed
    return last_parsed or {"ok": False, "reason": last_reason, "raw": None}


def label_many(
    client: Callable[[str, str], str],
    rows: list[dict[str, Any]],
    progress: Callable[[int, int], None] | None = None,
    compact: bool = False,
    on_row: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """批量标注。输入行可含 forward_return_24h 等元数据，但**不会**传给模型。

    ``compact=True`` 用精简规则（网页千问：prompt 长度＝逐字符键入耗时）。
    ``on_row`` 每条成功即回调（调用方据此逐条落盘，实现断点续跑）。
    """
    results: list[dict[str, Any]] = []
    failures: list[dict[str, Any]] = []
    # 串写熔断：网页千问偶发把上一题的答案再吐一次（同 labels+impact+reasoning）。
    # 不同事件的合理答案不会字字相同，命中即判本次作废，绝不入库污染人工裁决队列。
    seen: dict[str, str] = {}
    for index, row in enumerate(rows, start=1):
        parsed = label_one(client, str(row.get("text") or ""), row.get("context"), compact=compact)
        if parsed["ok"]:
            labels_all = dict(parsed["labels"])
            item = {
                "task_id": row.get("task_id"),
                # labels 只放契约标签：category 是归档维度，必须提到顶层——
                # 混进 labels 会被契约判「未定义的标签」而整条作废（实测 6/15 条踩此坑）
                "labels": {k: v for k, v in labels_all.items() if k in LABEL_KEYS},
                # L1 大类提到顶层：按类归档训练 / 分口径评估都靠它分组
                "category": labels_all.get("category"),
                "event_type_novel": parsed.get("event_type_novel", False),
                "impact": parsed["impact"],
                "reasoning": parsed["reasoning"],
                "claims": parsed.get("claims") or [],
                "rationale": parsed["rationale"],
                "confidence": parsed["confidence"],
                "label_source": "llm_coldstart",
            }
            fingerprint = ""
            if str(item["reasoning"]).strip():
                # 只在有推理链时判重：不同事件的四段推理链必然含不同主体，
                # 字字相同即串写；推理链缺失时该形状不具区分度，不判。
                fingerprint = hashlib.sha1(
                    json.dumps(
                        [item["labels"], item["impact"], item["reasoning"]],
                        ensure_ascii=False,
                        sort_keys=True,
                    ).encode("utf-8")
                ).hexdigest()
            owner = seen.get(fingerprint) if fingerprint else None
            if owner:
                failures.append(
                    {
                        "task_id": row.get("task_id"),
                        "reason": f"duplicate_answer：与 {owner} 的标签+推理完全一致（疑似串写）",
                        "raw": None,
                    }
                )
            else:
                seen[fingerprint] = str(row.get("task_id"))
                results.append(item)
                if on_row:
                    on_row(item)
        else:
            failures.append(
                {
                    "task_id": row.get("task_id"),
                    "reason": parsed["reason"],
                    "raw": parsed.get("raw"),
                }
            )
        if progress:
            progress(index, len(rows))
    return {
        "rows": results,
        "n_total": len(rows),
        "n_ok": len(results),
        "n_fail": len(failures),
        "failures": failures,
    }
