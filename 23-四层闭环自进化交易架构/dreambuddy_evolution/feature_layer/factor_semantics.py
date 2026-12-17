"""八维因子金融语义契约 SSoT（WP-R2.5 第一步）。

本模块只回答“该因子的真实经济含义，以及它的变化方向代表什么多空力量”，
不以 IC、回测收益或未来价格方向作为录用标准。价格与语义方向背离
（例如 ETF 净流出但 BTC 上涨）不构成语义错误：它只说明其他力量更强，
或卖压已被提前定价。

四层力量识别架构（2026-12-09 用户确认）：
  1. 金融语义：因子变化方向 → 多空力量方向（本模块）
  2. 原始轨迹：时序与运动形态 → 力的方向（后续工作包）
  3. 历史统计：历史分位/极值 → 力的强度（后续工作包）
  4. V/A：速度与加速度只辅助趋势延续性，不再作为“运动—力量”主推理

设计红线：
  - 语义先验固定，禁止根据关联结果回改方向；
  - 方向因子、位置因子、非方向因子必须显式区分；
  - 同源因子登记 competition_group 作为竞赛池，组内按机制敏感度动态分配信号价值，
    禁止同权重复计权；
  - 不把“因子与未来收益同向”当成语义成立的前提。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, replace

# 力量轴
AXIS_DIRECTIONAL = "directional"  # 变化方向直接映射多空力量
AXIS_POSITIONAL = "positional"  # 水平/极值映射超买超卖
AXIS_NON_DIRECTIONAL = "non_directional"  # 注意力/事件/不确定性，不映射方向
FORCE_AXES = frozenset({AXIS_DIRECTIONAL, AXIS_POSITIONAL, AXIS_NON_DIRECTIONAL})

# 方向极性（相对“多头力量”）
POLARITY_SAME = "same_sign"  # 因子上升 = 多头力量
POLARITY_OPPOSITE = "opposite_sign"  # 因子上升 = 空头力量
POLARITY_CONDITIONAL = "conditional"  # 方向依赖区间或联读变量
POLARITY_NONE = "none"  # 不映射方向
POLARITIES = frozenset({POLARITY_SAME, POLARITY_OPPOSITE, POLARITY_CONDITIONAL, POLARITY_NONE})

# 水平极性（相对“多头力量”）：位置因子用历史水平/分位映射方向。
# 这是把金融指标转为“买卖压力/支撑”力量语义的关键一层：低分位不等于“无方向”。
LEVEL_INVERSE = "inverse"  # 低水平=多头力量（买盘/支撑，d=+1），高水平=空头力量（卖压/阻力，d=-1）
LEVEL_SAME = "same_sign"  # 高水平=多头力量，顺势读
LEVEL_NONE = "none"  # 水平不映射方向
LEVEL_POLARITIES = frozenset({LEVEL_INVERSE, LEVEL_SAME, LEVEL_NONE})

# ── 区间条件定向规则（2026-12-11 用户裁决）：conditional 极性可执行化
# extreme_reversal：常态按水平符号定向，扩张分位到尾部时反向（拥挤反转）。
# extreme_reversal_change：按变化量符号定向（清算等零膨胀流量），尾部反向（衰竭）。
# oi_price_quadrant：OI 单独无方向，按「滞后一期价格方向 × OI 增/减仓」给方向与强度。
CONDITIONAL_EXTREME_REVERSAL = "extreme_reversal"
CONDITIONAL_EXTREME_REVERSAL_CHANGE = "extreme_reversal_change"
CONDITIONAL_OI_PRICE_QUADRANT = "oi_price_quadrant"
CONDITIONAL_RULES = frozenset(
    {
        "",
        CONDITIONAL_EXTREME_REVERSAL,
        CONDITIONAL_EXTREME_REVERSAL_CHANGE,
        CONDITIONAL_OI_PRICE_QUADRANT,
    }
)

# 历史极值读法
EXTREMUM_CONTINUATION = "continuation"  # 越极端，同向力量越强
EXTREMUM_REVERSAL = "reversal"  # 越极端，反向力量越可能积累
EXTREMUM_TWO_SIDED = "two_sided"  # 双侧极端都不稳定
EXTREMUM_NA = "not_applicable"  # 不按极值读
EXTREMUM_READINGS = frozenset(
    {EXTREMUM_CONTINUATION, EXTREMUM_REVERSAL, EXTREMUM_TWO_SIDED, EXTREMUM_NA}
)

# 传导渠道
CHANNEL_FLOW = "flow_pressure"
CHANNEL_CROWDING = "positioning_crowding"
CHANNEL_VALUATION = "valuation_position"
CHANNEL_ACTIVITY = "network_activity"
CHANNEL_POLICY = "policy_discount"
CHANNEL_SENTIMENT = "sentiment_position"
CHANNEL_ATTENTION = "attention"
CHANNEL_BREADTH = "market_breadth"
CHANNEL_EVENT = "event_timing"
CHANNEL_LIQUIDITY = "liquidity_backdrop"
CHANNEL_CROSS_ASSET = "cross_asset_discount"
FORCE_CHANNELS = frozenset(
    {
        CHANNEL_FLOW,
        CHANNEL_CROWDING,
        CHANNEL_VALUATION,
        CHANNEL_ACTIVITY,
        CHANNEL_POLICY,
        CHANNEL_SENTIMENT,
        CHANNEL_ATTENTION,
        CHANNEL_BREADTH,
        CHANNEL_EVENT,
        CHANNEL_LIQUIDITY,
        CHANNEL_CROSS_ASSET,
    }
)

# 数据形态（与 day_agg_registry 对齐）
DATA_FLOW = "flow"
DATA_STOCK = "stock"
DATA_ROLLING_24H = "rolling_24h"
DATA_FORMS = frozenset({DATA_FLOW, DATA_STOCK, DATA_ROLLING_24H})

DIMENSIONS = frozenset({"C1", "C2", "C3", "C4", "C6", "C7", "C8", "news"})

SEMANTICS_VERSION = "semantics.v2"


@dataclass(frozen=True)
class FactorSemantics:
    factor_name: str
    dimension: str
    display_name: str
    economic_meaning: str  # 真实金融语义（事实层）
    force_channel: str  # 传导渠道
    force_axis: str  # directional / positional / non_directional
    direction_polarity: str  # 变化方向相对多头力量的极性
    direction_rule: str  # 方向→多空力量的明确表述
    extremum_reading: str  # 历史极值读法
    extremum_rule: str  # 极值如何转换为强度/反转
    force_expression: str  # 可执行方向表达式（step 2/3 接口）
    transmission: str  # 经济传导链
    traditional_analog: str  # 传统金融类比
    statistic_basis: str  # 历史统计基准（step 3）
    caveats: tuple[str, ...]  # 语义陷阱与边界
    data_form: str  # flow / stock / rolling_24h
    requires_pairing: tuple[str, ...] = ()  # 必须联读的变量
    competition_group: str = ""  # 同源竞赛分组：组内按敏感度动态分配信号价值
    leader_asset: str = "BTC"
    version: str = SEMANTICS_VERSION
    level_polarity: str = LEVEL_NONE  # 水平/分位相对多头力量的极性（位置因子专用）
    level_direction_rule: str = ""  # 水平→多空力量的明确表述（位置因子专用）
    # conditional 极性的可执行规则（仅 conditional 因子可用；空=仍不赋方向）
    conditional_rule: str = ""
    conditional_center: float = 0.0  # extreme_reversal 的中性水平（LSR=1，funding=0）
    conditional_quantile: float = 0.9  # 尾部阈值（双侧：>=q 或 <=1-q 触发反转）
    # extreme_reversal_change 的常态符号：清算额上升对多空力量的符号（liq_long=-1）
    conditional_normal_sign: float = 1.0
    # 有明确零轴/均衡轴时，统计历史不足也可先给方向；不生成强度或权重。
    cold_start_center: float | None = None
    # 无零轴但有观测时也必须参与：缺信号默认中性 0（默认低权重），不伪造多空。
    cold_start_default_neutral: bool = False
    # 同源派生项：不独立参加竞赛、不分配权重。
    parent_factor: str = ""
    # 独立观测但尚未通过增量价值校验时，可显式只展示、不参与力量竞赛。
    zero_weight: bool = False

    def __post_init__(self) -> None:
        if self.force_axis not in FORCE_AXES:
            raise ValueError(f"unsupported force_axis: {self.force_axis}")
        if self.direction_polarity not in POLARITIES:
            raise ValueError(f"unsupported direction_polarity: {self.direction_polarity}")
        if self.level_polarity not in LEVEL_POLARITIES:
            raise ValueError(f"unsupported level_polarity: {self.level_polarity}")
        if self.extremum_reading not in EXTREMUM_READINGS:
            raise ValueError(f"unsupported extremum_reading: {self.extremum_reading}")
        if self.force_channel not in FORCE_CHANNELS:
            raise ValueError(f"unsupported force_channel: {self.force_channel}")
        if self.data_form not in DATA_FORMS:
            raise ValueError(f"unsupported data_form: {self.data_form}")
        if self.dimension not in DIMENSIONS:
            raise ValueError(f"unsupported dimension: {self.dimension}")
        if not self.economic_meaning or not self.transmission or not self.statistic_basis:
            raise ValueError(f"{self.factor_name}: meaning/transmission/statistic required")
        if not self.caveats:
            raise ValueError(f"{self.factor_name}: at least one caveat required")

        if self.force_axis == AXIS_NON_DIRECTIONAL:
            if self.direction_polarity != POLARITY_NONE:
                raise ValueError(f"{self.factor_name}: non_directional must use polarity none")
        if self.force_axis == AXIS_POSITIONAL:
            if self.direction_polarity != POLARITY_NONE:
                raise ValueError(f"{self.factor_name}: positional must use direction polarity none")
            if self.level_polarity not in {LEVEL_INVERSE, LEVEL_SAME}:
                raise ValueError(
                    f"{self.factor_name}: positional must declare level polarity "
                    f"(inverse/same_sign)"
                )
            if not self.level_direction_rule:
                raise ValueError(f"{self.factor_name}: positional needs level_direction_rule")
            if self.extremum_reading not in {EXTREMUM_REVERSAL, EXTREMUM_TWO_SIDED}:
                raise ValueError(f"{self.factor_name}: positional must read extremes")
        if self.force_axis != AXIS_POSITIONAL and self.level_polarity != LEVEL_NONE:
            raise ValueError(f"{self.factor_name}: level polarity only for positional factors")
        if self.force_axis == AXIS_DIRECTIONAL:
            if self.direction_polarity == POLARITY_NONE:
                raise ValueError(f"{self.factor_name}: directional needs a polarity")
            if self.force_expression in {
                "",
                "none",
                "attention_only",
                "volatility_only",
            }:
                raise ValueError(f"{self.factor_name}: directional needs a force expression")

        # 条件定向规则：只允许 conditional 极性使用，且阈值必须合法。
        if self.conditional_rule not in CONDITIONAL_RULES:
            raise ValueError(f"{self.factor_name}: unsupported conditional_rule")
        if self.conditional_rule and self.direction_polarity != POLARITY_CONDITIONAL:
            raise ValueError(f"{self.factor_name}: conditional_rule requires conditional polarity")
        if not 0.5 < float(self.conditional_quantile) < 1.0:
            raise ValueError(f"{self.factor_name}: conditional_quantile must be in (0.5, 1)")
        if self.conditional_rule == CONDITIONAL_EXTREME_REVERSAL_CHANGE and (
            float(self.conditional_normal_sign) not in (-1.0, 1.0)
        ):
            raise ValueError(f"{self.factor_name}: extreme_reversal_change normal_sign must be ±1")


def _sem(
    factor_name: str,
    dimension: str,
    display_name: str,
    economic_meaning: str,
    force_channel: str,
    force_axis: str,
    direction_polarity: str,
    direction_rule: str,
    extremum_reading: str,
    extremum_rule: str,
    force_expression: str,
    transmission: str,
    traditional_analog: str,
    statistic_basis: str,
    caveats: tuple[str, ...],
    data_form: str,
    requires_pairing: tuple[str, ...] = (),
    competition_group: str = "",
    level_polarity: str = LEVEL_NONE,
    level_direction_rule: str = "",
    conditional_rule: str = "",
    conditional_center: float = 0.0,
    conditional_quantile: float = 0.9,
    conditional_normal_sign: float = 1.0,
    cold_start_center: float | None = None,
    cold_start_default_neutral: bool = False,
    parent_factor: str = "",
    zero_weight: bool = False,
) -> FactorSemantics:
    return FactorSemantics(
        factor_name=factor_name,
        dimension=dimension,
        display_name=display_name,
        economic_meaning=economic_meaning,
        force_channel=force_channel,
        force_axis=force_axis,
        direction_polarity=direction_polarity,
        direction_rule=direction_rule,
        extremum_reading=extremum_reading,
        extremum_rule=extremum_rule,
        force_expression=force_expression,
        transmission=transmission,
        traditional_analog=traditional_analog,
        statistic_basis=statistic_basis,
        caveats=caveats,
        data_form=data_form,
        requires_pairing=requires_pairing,
        competition_group=competition_group,
        level_polarity=level_polarity,
        level_direction_rule=level_direction_rule,
        conditional_rule=conditional_rule,
        conditional_center=conditional_center,
        conditional_quantile=conditional_quantile,
        conditional_normal_sign=conditional_normal_sign,
        cold_start_center=cold_start_center,
        cold_start_default_neutral=cold_start_default_neutral,
        parent_factor=parent_factor,
        zero_weight=zero_weight,
    )


FACTOR_SEMANTICS: dict[str, FactorSemantics] = {
    # ------------------------------------------------------------------ C1
    "etf_total_flow": _sem(
        "etf_total_flow",
        "C1",
        "比特币现货 ETF 净申赎",
        "授权参与者在一级市场申购或赎回现货 ETF 份额；净申购需要基金在现货市场"
        "买入 BTC，净赎回则卖出 BTC。净流是现货边际买卖盘的直接来源。",
        CHANNEL_FLOW,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "净流入为正代表现货买盘/多头力量，净流出为负代表现货卖压/空头力量；"
        "方向由资金流符号决定，与当期价格涨跌无关。",
        EXTREMUM_CONTINUATION,
        "用 20/60 日累计净流的历史分位衡量力量强弱；单日极值先检查是否为" "指数再平衡或季度调仓。",
        "sign(rolling_sum(net_flow, 5..20))",
        "ETF 净申购 → 授权参与者买入 BTC 或收紧可借券源 → 现货边际买盘增加 → "
        "价格上行压力；净赎回反向。",
        "共同基金/ETF 一级市场申赎与 fund flows；股票回购/增发对供需的冲击。",
        "滚动累计净流的扩张分位，按牛熊与波动 regime 分层。",
        (
            "流出是卖压的机制事实；价格可因其他力量更强而上涨，价格背离不否定卖压语义。",
            "ETF 流量是净申赎，不是成交额；发布时间 T+1，须 PIT 对齐。",
            "单日大额流可能是指数再平衡，需用持续期/累计流过滤。",
        ),
        DATA_FLOW,
    ),
    "funding_rate": _sem(
        "funding_rate",
        "C1",
        "永续资金费率",
        "永续合约价格相对现货的溢价/折价通过资金费率在多空之间转移；正费率是"
        "多头向空头支付，代表多头愿意为维持杠杆付费，负费率相反。",
        CHANNEL_CROWDING,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "正常区间：正费率表示多头占优的即时力量，负费率表示空头占优；"
        "极端正/负费率代表多头/空头拥挤，脆弱性上升，按反转读。",
        EXTREMUM_TWO_SIDED,
        "扩张分位 + 波动 regime 分层；极端阈值用历史 Q05/Q95，不用固定值。",
        "normal: sign(funding); tail: -sign(funding)",
        "正费率 → 多头持仓成本上升 → 杠杆多头拥挤 → 价格停滞时平仓/清算风险 → "
        "反向卖压；负费率 → 空头拥挤 → 轧空买压。",
        "期货基差/展期收益（carry）、商品便利收益、融资融券成本。",
        "扩张分位；按波动 regime 与费率区间分层。",
        (
            "正费率不等于必跌；它同时是即时多头力量和中期脆弱性。",
            "资金费率是价格（每期百分比），不是流量；日聚合取均值。",
            "极端值读反转、正常区间读方向，禁止单一符号一刀切。",
        ),
        DATA_STOCK,
        requires_pairing=("open_interest", "btc_trailing_1d_log_return"),
        conditional_rule=CONDITIONAL_EXTREME_REVERSAL,
        conditional_center=0.0,
        conditional_quantile=0.9,
    ),
    "long_short_ratio": _sem(
        "long_short_ratio",
        "C1",
        "多空账户数比",
        "交易所多头账户数与空头账户数之比，反映散户参与方向与人数结构；"
        "它衡量账户数而非名义敞口或资金量。",
        CHANNEL_CROWDING,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "比值大于 1 表示多头账户占多数，上升代表多头参与增强；但极端一致"
        "（无论多空）是散户拥挤，常作反向读。",
        EXTREMUM_TWO_SIDED,
        "自身历史分位；样本短时优先用滚动 z，不硬套长期分位。",
        "normal: sign(ratio - 1); tail: -sign(ratio - 1)",
        "散户多头账户增加 → 多头拥挤 → 边际买盘耗尽/被反向收割风险；" "空头账户增加反之。",
        "AAII 散户情绪调查；CFTC 非商业持仓（后者是名义持仓，仅弱类比）。",
        "自身历史分位；样本不足时退化为滚动 z。",
        (
            "账户比不等于仓位/资金比；一户可同时开多空两边。",
            "历史仅约 29 个有效日，暂不足以建立稳定历史统计。",
            "极端一致读反向，不能把大于 1 直接当持续看多。",
        ),
        DATA_STOCK,
        requires_pairing=("open_interest", "btc_trailing_1d_log_return"),
        conditional_rule=CONDITIONAL_EXTREME_REVERSAL,
        conditional_center=1.0,
        conditional_quantile=0.9,
    ),
    "open_interest": _sem(
        "open_interest",
        "C1",
        "未平仓合约名义额",
        "衍生品市场尚未平仓的合约名义存量，代表系统杠杆与在场资金规模；"
        "OI 变化是新增杠杆或退出杠杆。",
        CHANNEL_CROWDING,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "OI 单独不指方向；必须与价格联读：价涨+OI增=新多入场，价跌+OI增="
        "新空入场，价涨+OI减=空头回补，价跌+OI减=多头平仓。",
        EXTREMUM_TWO_SIDED,
        "OI 相对市值或自身历史的极端高位代表杠杆拥挤，极端低位代表杠杆出清。",
        "sign(Δprice) * (ΔOI>0 ? 1.0 : 0.5)",
        "杠杆扩张 → 波动放大与强平连锁；去杠杆 → 被动卖出/买回，放大短期方向。",
        "期货持仓量 + 价格四象限；融资余额与股价组合。",
        "OI/市值比的扩张分位；OI 取对数变化。",
        (
            "OI 是存量，必须差分/对数变化，不能直接比较水平。",
            "OI 增加不等于看多，方向由价格四象限决定。",
            "当前有效历史点为 0，暂不能建立历史统计。",
        ),
        DATA_STOCK,
        requires_pairing=("btc_trailing_1d_log_return",),
        conditional_rule=CONDITIONAL_OI_PRICE_QUADRANT,
    ),
    "exchange_inflow_24h": _sem(
        "exchange_inflow_24h",
        "C1",
        "交易所净流入（24h 滚动）",
        "链上转入交易所减去转出的净额，代表筹码向交易所迁移的意图；净流入"
        "通常意味着潜在卖出准备，净流出意味着提币囤积。",
        CHANNEL_FLOW,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "净流入为正 = 潜在卖压/空头力量；净流出为负 = 提币囤积/潜在买盘；" "方向与净流符号相反。",
        EXTREMUM_CONTINUATION,
        "用 7/30 日累计净流入分位；大额单日流入需剔除交易所间转账与冷热钱包迁移。",
        "-sign(rolling_sum(net_inflow, 7..30))",
        "币转入交易所 → 可售库存增加 → 潜在卖压；提币 → 可售库存下降 → 供给收紧。",
        "渠道库存迁移；大股东减持前的股份划转（弱类比）。",
        "滚动累计净流入的扩张分位；按交易所口径分层。",
        (
            "净流入是卖出意图代理，不是已成交卖压。",
            "交易所间转账、冷热钱包迁移会污染信号，须剔除。",
            "当前有效历史点为 0，暂不能建立历史统计。",
        ),
        DATA_ROLLING_24H,
        competition_group="exchange_supply",
    ),
    "liq_long_24h": _sem(
        "liq_long_24h",
        "C1",
        "多头清算额（24h）",
        "过去 24 小时被强制平仓的多头名义额，代表已实现的下行强制卖出。",
        CHANNEL_FLOW,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "多头清算增加代表已实现卖压增强（当下空头力量）；但极端单边清算常是"
        "抛压衰竭/短期底部特征。",
        EXTREMUM_REVERSAL,
        "log1p 后的扩张分位；极端高分位读衰竭，不线性外推。",
        "sign(Δliq_long) 的常态为负（强平卖出=空头力量）；tail: 反向（抛压衰竭）",
        "价格下跌 → 多头保证金不足 → 强平卖出 → 进一步下跌（清算瀑布）；" "强平出清后卖压衰竭。",
        "追加保证金/强制平仓；期权做市商 gamma 对冲。",
        "log1p 后的扩张分位；按波动 regime 分层。",
        (
            "清算数据来自单一交易所时存在样本偏差。",
            "零膨胀严重，须 log1p 并保留零值指示位。",
            "极端清算读衰竭，不能线性外推为继续下跌。",
        ),
        DATA_ROLLING_24H,
        requires_pairing=("btc_abs_1d_log_return", "funding_rate"),
        competition_group="liquidation",
        conditional_rule=CONDITIONAL_EXTREME_REVERSAL_CHANGE,
        conditional_normal_sign=-1.0,
    ),
    "liq_short_24h": _sem(
        "liq_short_24h",
        "C1",
        "空头清算额（24h）",
        "过去 24 小时被强制平仓的空头名义额，代表已实现的上行强制买入。",
        CHANNEL_FLOW,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "空头清算增加代表已实现买压增强（当下多头力量）；但极端单边清算常是"
        "轧空衰竭/短期顶部特征。",
        EXTREMUM_REVERSAL,
        "log1p 后的扩张分位；极端高分位读衰竭，不线性外推。",
        "sign(Δliq_short); tail: -sign(Δliq_short)",
        "价格上涨 → 空头保证金不足 → 强平买入 → 进一步上涨（轧空）；" "出清后买压衰竭。",
        "追加保证金/强制平仓；期权做市商 gamma 对冲。",
        "log1p 后的扩张分位；按波动 regime 分层。",
        (
            "清算数据来自单一交易所时存在样本偏差。",
            "零膨胀严重，须 log1p 并保留零值指示位。",
            "极端清算读衰竭，不能线性外推为继续上涨。",
        ),
        DATA_ROLLING_24H,
        requires_pairing=("btc_abs_1d_log_return", "funding_rate"),
        competition_group="liquidation",
        conditional_rule=CONDITIONAL_EXTREME_REVERSAL_CHANGE,
        conditional_normal_sign=1.0,
    ),
    # ------------------------------------------------------------------ C2
    "fear_greed": _sem(
        "fear_greed",
        "C2",
        "恐慌贪婪指数",
        "由波动率、动量、社媒热度、市场广度等分量合成的 0-100 零售情绪温度；"
        "低分位代表恐慌，高分位代表贪婪。",
        CHANNEL_SENTIMENT,
        AXIS_POSITIONAL,
        POLARITY_NONE,
        "指数水平按逆向读：极端恐慌（低分位）对应卖压衰竭/潜在多头机会，"
        "极端贪婪（高分位）对应买盘衰竭/潜在空头风险；中间区间方向性弱。",
        EXTREMUM_REVERSAL,
        "用自身历史分位，不用固定 25/75；极端持续期越长，反转风险越高。",
        "level_map(pct_rank(fear_greed), polarity=inverse, lower_tail=0.10, upper_tail=0.90)",
        "情绪极端 → 仓位一致 → 边际买/卖盘耗尽 → 反向力量积累。",
        "CNN Fear & Greed、AAII 情绪调查、Put/Call ratio。",
        "扩张/滚动分位；按牛熊 regime 分层。",
        (
            "指数是衍生合成量，与 fg_* 子项同组竞赛；按敏感度分配信号价值，禁止同权重复计权。",
            "极端值读反转，中间区间不要强行赋方向。",
            "高分不等于必跌，需结合持续期与价格背离。",
        ),
        DATA_STOCK,
        competition_group="fear_greed_family",
        level_polarity=LEVEL_INVERSE,
        level_direction_rule="水平逆向：极端恐慌（低分位）= 散户恐慌抛售衰竭、潜在买盘（d=+1）；"
        "极端贪婪（高分位）= 追高买盘衰竭、潜在卖压（d=-1）；中间区间方向弱。",
    ),
    "fg_momentum": _sem(
        "fg_momentum",
        "C2",
        "情绪动量分量",
        "恐慌贪婪指数中的动量分量，衡量情绪改善或恶化的速度。",
        CHANNEL_SENTIMENT,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "情绪动量上升代表风险偏好改善（多头力量），下降代表恶化；极端高/低"
        "代表情绪过热/过冷，需结合持续期。",
        EXTREMUM_TWO_SIDED,
        "自身历史分位；极端读数不直接外推，先看是否已持续。",
        "sign(Δfg_momentum)",
        "情绪动量改善 → 风险偏好上升 → 边际买盘增加；恶化反向。",
        "情绪调查的动量分量、分析师修正动量。",
        "自身历史分位；样本不足时用滚动 z。",
        (
            "仅约 33 个有效点，历史统计不足。",
            "与主指数同组竞赛；共线时权重收缩，禁止同权重复计权。",
        ),
        DATA_STOCK,
        requires_pairing=("fear_greed",),
        competition_group="fear_greed_family",
        cold_start_center=0.0,
    ),
    "fg_volatility": _sem(
        "fg_volatility",
        "C2",
        "隐含波动情绪分（DVOL 反向分位）",
        "FearGreedChart 四分量之一：Deribit DVOL 的 365 日分位并反向缩放为 0–100 情绪分。"
        "高分=期权隐含波动处于低位（平静/贪婪），低分=隐含波动处于高位（恐慌）；"
        "它不是“情绪自身的波动率”，也不是独立于 DVOL 的新波动源。",
        CHANNEL_SENTIMENT,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "该值是 DVOL 反向情绪得分，不直接给价格方向；高值对应低隐含波动，低值对应高隐含波动。",
        EXTREMUM_NA,
        "不按超买超卖读；极端低分只表示期权市场恐慌，极端高分表示自满，双侧均需结合 DVOL 水平。",
        "volatility_only",
        "DVOL 升高 → 期权保险溢价上升 → 本情绪分下降；它是同一隐含波动信息的派生展示。",
        "VIX 情绪分（由隐含波动率反向构建），不是分析师分歧度。",
        "来源为 DVOL 的 365 日反向分位；C2 另有 DVOL 原始序列，因此本项只作同源校验与综合指数复现。",
        (
            "2026-09-28 起约 71 个日值，来源无更早历史可补；统计强度不足。",
            "非方向变量，不能赋予多空符号。",
            "是 dvol_btc 的同源派生项，并入 vol_fear 组但不独立分配竞赛权重，避免重复计权。",
        ),
        DATA_STOCK,
        requires_pairing=("fear_greed", "dvol_btc"),
        competition_group="vol_fear",
        parent_factor="dvol_btc",
    ),
    "fg_capital_flow": _sem(
        "fg_capital_flow",
        "C2",
        "情绪资金流分量",
        "恐慌贪婪指数中的资金流分量，衡量资金流入/流出风险资产的强度。",
        CHANNEL_SENTIMENT,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "资金流分量上升代表资金流入/多头力量增强，下降代表流出。",
        EXTREMUM_TWO_SIDED,
        "自身历史分位；极端流入/流出读拥挤，需结合持续期。",
        "sign(Δfg_capital_flow)",
        "资金流入 → 风险偏好与买盘增强；流出反向。",
        "基金资金流、ETF 资金流。",
        "自身历史分位；样本不足时用滚动 z。",
        (
            "仅约 33 个有效点，历史统计不足。",
            "与主指数/ETF 流量共线时权重收缩，按竞赛分配信号价值。",
        ),
        DATA_STOCK,
        requires_pairing=("fear_greed", "etf_total_flow"),
        competition_group="fear_greed_family",
        cold_start_center=0.0,
    ),
    "fg_funding": _sem(
        "fg_funding",
        "C2",
        "情绪资金费率分量",
        "恐慌贪婪指数中的资金费率分量，与永续资金费率同义，衡量杠杆拥挤。",
        CHANNEL_SENTIMENT,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "正常区间按费率符号读多空占优；极端费率读拥挤反转，与 funding_rate 一致。",
        EXTREMUM_TWO_SIDED,
        "自身历史分位；极端阈值用 Q05/Q95。",
        "normal: sign(fg_funding); tail: -sign(fg_funding)",
        "正费率 → 多头拥挤 → 脆弱性；负费率 → 空头拥挤 → 轧空风险。",
        "期货基差/资金费率。",
        "自身历史分位；样本不足时用滚动 z。",
        (
            "仅约 33 个有效点，历史统计不足。",
            "与 funding_rate 同源，进入同一竞赛组；按敏感度分配信号价值，禁止同权重复计权。",
        ),
        DATA_STOCK,
        requires_pairing=("fear_greed", "funding_rate"),
        competition_group="fear_greed_family",
        conditional_rule=CONDITIONAL_EXTREME_REVERSAL,
        conditional_center=0.0,
        conditional_quantile=0.9,
        cold_start_center=0.0,
    ),
    # ------------------------------------------------------------------ C3
    "active_addresses": _sem(
        "active_addresses",
        "C3",
        "日活跃地址数",
        "每日有链上活动的独立地址数，衡量网络真实使用与用户活跃度，是采用度的慢变量。",
        CHANNEL_ACTIVITY,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "活跃地址上升代表网络使用扩张（基本面正向/多头力量增强），下降代表活动收缩。",
        EXTREMUM_TWO_SIDED,
        "极端骤降可能对应恐慌/活动停滞，极端骤增可能来自空投/刷量，需结合交易结构判断。",
        "sign(Δlog(active_addresses))",
        "采用度上升 → 网络价值/需求增加 → 长期持有与买盘基础增强。",
        "DAU/MAU、铁路货运量、用电量等经济活动慢变量。",
        "log 差分的扩张分位；按采用周期分层。",
        (
            "地址数可被粉尘攻击、交易所批量归集、空投刷量污染。",
            "慢变量，短周期方向性弱，不能当高频多空信号。",
            "与 30 日收益关联不显著属正常：它是背景变量而非短周期力量。",
        ),
        DATA_FLOW,
        requires_pairing=("tx_count_24h",),
        competition_group="onchain_activity",
    ),
    "tx_count_24h": _sem(
        "tx_count_24h",
        "C3",
        "日交易笔数",
        "链上每日结算交易笔数，衡量网络使用与结算需求。",
        CHANNEL_ACTIVITY,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "交易笔数上升代表链上使用增加（多头基础增强），下降代表活动收缩。",
        EXTREMUM_TWO_SIDED,
        "极端暴增可能来自铭文/空投刷量或投机拥堵，不必然是健康需求。",
        "sign(Δlog(tx_count))",
        "使用增加 → 网络价值/手续费需求上升 → 长期需求基础增强。",
        "支付网络交易量、铁路货运量。",
        "log 差分的扩张分位；按采用周期分层。",
        (
            "需区分经济交易与刷量/铭文交易。",
            "慢变量，短周期方向性弱。",
        ),
        DATA_ROLLING_24H,
        requires_pairing=("active_addresses",),
        competition_group="onchain_activity",
    ),
    "exchange_balance_chg": _sem(
        "exchange_balance_chg",
        "C3",
        "交易所余额 30d 变化",
        "交易所托管 BTC 余额的 30 日变化率，代表中期筹码供给迁移。",
        CHANNEL_FLOW,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "余额上升（存入）代表潜在卖压/空头力量；余额下降（提币）代表供给收紧/多头力量。",
        EXTREMUM_CONTINUATION,
        "30d 变化的扩张分位；先剔除托管迁移与 ETF 带来的长期趋势。",
        "-sign(balance_chg_30d)",
        "余额上升 → 可售库存增加 → 中期卖压；余额下降 → 流通供给收紧。",
        "渠道库存/可售库存；股东持股集中度变化。",
        "30d 变化的扩张分位；先去趋势。",
        (
            "口径依赖交易所冷钱包是否计入。",
            "长期趋势向下（ETF/托管迁移），必须 detrend 后用分位。",
            "已有真实观测但历史较短；统计分位未形成时只用 0 轴给方向，不生成强度。",
        ),
        DATA_STOCK,
        requires_pairing=("exchange_inflow_24h",),
        competition_group="exchange_supply",
        cold_start_center=0.0,
    ),
    "profit_supply_pct": _sem(
        "profit_supply_pct",
        "C3",
        "盈利供给占比",
        "当前价格下处于盈利状态的 BTC 供应比例，衡量市场整体浮盈与获利了结压力。",
        CHANNEL_VALUATION,
        AXIS_POSITIONAL,
        POLARITY_NONE,
        "极高（历史高分位）代表多数筹码浮盈、获利了结卖压积累；极低代表多数亏损、"
        "割肉衰竭，潜在多头机会。",
        EXTREMUM_REVERSAL,
        "用历史分位；90% 以上常对应周期高位区域，50% 以下对应底部区域，阈值仅作参考。",
        "level_map(pct_rank(profit_supply), polarity=inverse, lower_tail=0.10, upper_tail=0.90)",
        "浮盈扩大 → 持有者兑现动机上升 → 上方供给增加；浮亏扩大 → 割肉后卖压衰竭。",
        "获利盘比例、共同基金浮盈、股票筹码盈利比例。",
        "扩张分位；按周期阶段分层。",
        (
            "已有真实观测但历史较短，扩张分位未形成时不硬编多空方向。",
            "sth_supply_pct 展示短期持有者的 UTXO 年龄队列占比；当前只作非方向观察并保持零权，"
            "不与盈利供给混作同一公式信号。",
            "比例阈值随周期漂移，用分位不用固定值。",
        ),
        DATA_STOCK,
        competition_group="holder_profit",
        level_polarity=LEVEL_INVERSE,
        level_direction_rule="水平逆向：盈利供给占比高（高分位）= 获利了结卖压（d=-1）；占比低"
        "（低分位）= 割肉衰竭、潜在买盘（d=+1）；越极端力量越强。",
    ),
    "hashrate": _sem(
        "hashrate",
        "C3",
        "算力",
        "矿工投入的算力总量，反映网络安全预算与矿工资本开支意愿。",
        CHANNEL_ACTIVITY,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "算力上升代表矿工扩张/看多（供给侧正向），下降代表矿工退出/压力。",
        EXTREMUM_TWO_SIDED,
        "算力骤降叠加价格下跌是矿工投降，常为底部特征；极端高位代表资本开支过热。",
        "sign(Δlog(hashrate))",
        "算力上升 → 网络安全/矿工信心增强；算力下降 → 矿工抛售库存压力。",
        "资本开支/产能利用率；矿业公司 capex。",
        "log 差分的扩张分位；按减半周期分层。",
        (
            "算力是趋势存量，必须差分。",
            "难度调整滞后，短期算力波动含噪声。",
            "矿工投降是慢变量，不是高频信号。",
        ),
        DATA_STOCK,
        requires_pairing=("btc_trailing_30d_log_return",),
        competition_group="miner_economics",
    ),
    "sth_supply_pct": _sem(
        "sth_supply_pct",
        "C3",
        "短期持有者供给占比（UTXO<155天近似）",
        "Kote 等链上数据源按 UTXO 创建年龄统计，将短期持有者供给近似定义为 UTXO<155天 的 "
        "BTC 供给；分母为同期流通供给。它描述筹码年龄结构，不是盈利供给的换算值，"
        "也不是 Glassnode 按实体识别后的短期持有者口径。",
        CHANNEL_VALUATION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "该指标只描述短期 UTXO 持有供给的占比变化，不直接映射多空方向；"
        "需结合价格、盈利供给与长期持有者行为联读。",
        EXTREMUM_NA,
        "当前不按短持供给极值生成方向或强度，避免把 UTXO 年龄队列占比直接解释为筹码出清或投机过热。",
        "utxo_age_cohort_share(age<155d, denominator=circulating_supply); display_only",
        "新创建或移动的 UTXO 进入低年龄队列，随币龄增长离开该队列；"
        "交易所内部归集、自转账与钱包迁移会改变 UTXO 年龄而不一定改变真实持有人的经济行为。",
        "链上 UTXO 年龄分布中的短期队列供给占比；与 Glassnode 实体级 STH 供给指标仅概念相近，口径不同。",
        "按来源分别检查时间覆盖、分母一致性和异常跳变；Kote 新序列通过 PIT/价值校验前不进入训练，"
        "当前不建立独立方向统计基准或参加因子权重分配。",
        (
            "UTXO<155天是年龄近似，不是 Glassnode 实体口径；自转账、混币和交易所内部转账可能造成噪声。",
            "分母使用流通供给，不等于可交易供给或交易所余额；不同来源的年龄阈值与分母不可拼接。",
            "该观测尚未完成独立 PIT 与增量价值校验，当前不独立计权；"
            "zero_weight 是研究状态，不代表指标永久无效。",
            "保留卡片与序列用于核对来源和覆盖；当前 weight=0，不进入维度方向均值。",
            "训练保留旧盈利供给公式代理以维持历史口径；它不作为本卡片的年龄观测回退。",
        ),
        DATA_STOCK,
        requires_pairing=("profit_supply_pct",),
        competition_group="holder_profit",
        zero_weight=True,
    ),
    # ------------------------------------------------------------------ C4
    "cpi_z_momentum": _sem(
        "cpi_z_momentum",
        "C4",
        "CPI z 动量",
        "CPI 水平相对历史 z 分数的变化，衡量通胀升温或降温方向。",
        CHANNEL_POLICY,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "通胀上行代表紧缩预期/贴现率上升（空头力量），通胀下行代表宽松预期（多头力量）。",
        EXTREMUM_CONTINUATION,
        "月频 z 的扩张分位；极端高通胀强化紧缩，极端低通胀打开宽松空间。",
        "-sign(Δcpi_z)",
        "通胀上行 → 加息预期/实际利率上升 → 风险资产估值压力；通胀下行反向。",
        "股票 DCF 中的通胀/贴现率；债券实际收益率。",
        "月频 z 的扩张分位；按货币政策 regime 分层。",
        (
            "月频、发布滞后、修订；必须用 vintage。",
            "BTC 的抗通胀叙事与风险资产属性冲突，方向先验需资产条件化。",
            "样本约 52 点，历史统计弱。",
        ),
        DATA_STOCK,
        requires_pairing=("fed_funds", "us10y"),
        competition_group="inflation",
    ),
    "ppi_z_momentum": _sem(
        "ppi_z_momentum",
        "C4",
        "PPI z 动量",
        "PPI 水平相对历史 z 分数的变化，衡量生产端通胀升温或降温；通常领先 CPI。",
        CHANNEL_POLICY,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "PPI 上行代表生产端通胀压力/紧缩预期（空头力量），下行代表压力缓解（多头力量）。",
        EXTREMUM_CONTINUATION,
        "月频 z 的扩张分位；极端高值强化紧缩，极端低值打开宽松空间。",
        "-sign(Δppi_z)",
        "PPI 上行 → 成本压力与紧缩预期 → 风险资产估值压力；下行反向。",
        "PPI/CPI 剪刀差、企业成本传导。",
        "月频 z 的扩张分位；按货币政策 regime 分层。",
        (
            "月频、发布滞后、修订；必须用 vintage。",
            "样本约 54 点，历史统计弱。",
            "与 CPI 同组竞赛；按敏感度分配信号价值，禁止同权重复计权。",
        ),
        DATA_STOCK,
        requires_pairing=("cpi_z_momentum", "fed_funds"),
        competition_group="inflation",
    ),
    "fed_hike_prob": _sem(
        "fed_hike_prob",
        "C4",
        "美联储加息概率",
        "市场隐含的美联储下次会议加息概率，反映政策路径预期。",
        CHANNEL_POLICY,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "加息概率上升代表紧缩预期（空头力量），下降代表宽松预期（多头力量）。",
        EXTREMUM_CONTINUATION,
        "概率差分的扩张分位；接近 0/1 时边际信息下降。",
        "-Δhike_prob",
        "加息概率上升 → 贴现率/美元上升 → 风险资产压力。",
        "联邦基金利率期货隐含概率、OIS 定价。",
        "概率差分的扩张分位；按 FOMC 窗口分层。",
        (
            "有界 0-1，用差分而非水平。",
            "会前重定价可能有跳跃。",
            "当前有效历史点为 0，暂不能建立历史统计。",
        ),
        DATA_STOCK,
        requires_pairing=("fed_hold_prob", "us10y"),
        competition_group="fed_policy",
    ),
    "fed_hold_prob": _sem(
        "fed_hold_prob",
        "C4",
        "美联储维持概率",
        "市场隐含的美联储下次会议维持利率不变的概率。",
        CHANNEL_POLICY,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "维持概率上升通常意味着加息/降息预期下降，偏鸽派（多头力量）；但必须与"
        "加息/降息概率联读，单独读会歧义。",
        EXTREMUM_TWO_SIDED,
        "概率差分的扩张分位；极端高维持概率可能代表不确定性而非明确方向。",
        "sign(Δhold_prob) when paired with falling hike/cut odds",
        "维持概率上升 → 政策不确定性/观望 → 需结合其他概率判断方向。",
        "利率期货隐含概率、OIS 定价。",
        "概率差分的扩张分位；按 FOMC 窗口分层。",
        (
            "有界 0-1，用差分而非水平。",
            "单独读会歧义，必须与加息/降息概率联读。",
            "当前有效历史点为 0，暂不能建立历史统计。",
        ),
        DATA_STOCK,
        requires_pairing=("fed_hike_prob",),
        competition_group="fed_policy",
    ),
    "fed_funds": _sem(
        "fed_funds",
        "C4",
        "联邦基金利率",
        "美联储政策利率水平，代表无风险短端利率与流动性成本。",
        CHANNEL_POLICY,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "利率上升代表紧缩（空头力量），下降代表宽松（多头力量）。",
        EXTREMUM_CONTINUATION,
        "月频差分的扩张分位；利率水平本身非平稳，不能直接比较。",
        "-Δfed_funds",
        "政策利率上升 → 融资成本/贴现率上升 → 风险资产估值与杠杆承压。",
        "无风险利率、政策利率。",
        "月频差分的扩张分位；按加息/降息周期分层。",
        (
            "月频、阶梯状，差分后大量零值。",
            "水平值非平稳，不能直接比较。",
            "样本约 51 点，历史统计弱。",
        ),
        DATA_STOCK,
        requires_pairing=("us10y",),
        competition_group="fed_policy",
    ),
    "days_to_fomc": _sem(
        "days_to_fomc",
        "C4",
        "距下次 FOMC 天数",
        "距离下一次 FOMC 决议的日历天数，是事件时间而非方向变量。",
        CHANNEL_EVENT,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "不映射多空方向；仅表征事件窗口、不确定性与流动性状态。",
        EXTREMUM_NA,
        "不适用；事件窗口用距离阈值和会后衰减表达。",
        "none",
        "临近会议 → 不确定性上升/仓位观望 → 波动与流动性变化；会议后靴子落地。",
        "财报日/期权到期日的事件时间效应。",
        "事件窗口 dummy/衰减，不做历史分位。",
        (
            "锯齿状事件时间，禁止均线/趋势解释。",
            "不构成方向因子。",
        ),
        DATA_STOCK,
        requires_pairing=("vix", "us10y"),
    ),
    # ------------------------------------------------------------------ C6
    "mvrv": _sem(
        "mvrv",
        "C6",
        "MVRV",
        "市值相对链上实现市值（平均成本基础）的倍数；大于 1 表示市场整体浮盈，"
        "小于 1 表示整体浮亏。",
        CHANNEL_VALUATION,
        AXIS_POSITIONAL,
        POLARITY_NONE,
        "MVRV 越高，未实现利润越大、获利了结卖压越强（空头风险）；越低越接近或"
        "低于成本基础，卖压衰竭（多头机会）。",
        EXTREMUM_REVERSAL,
        "用历史周期分位；历史高位区域对应周期顶部风险，小于 1 对应底部区域。",
        "level_map(pct_rank(mvrv), polarity=inverse, lower_tail=0.10, upper_tail=0.90)",
        "浮盈扩大 → 兑现动机上升 → 上方供给增加；跌破成本 → 割肉/投降后卖压衰竭。",
        "PB/托宾 Q；实现市值是链上特有成本基础。",
        "扩张/周期分位；必须 detrend，避免结构性漂移。",
        (
            "与 NUPL 同源，进入同一竞赛组；按敏感度分配信号价值，禁止同权重复计权。",
            "慢变量、结构漂移，必须用分位/去趋势。",
            "高 MVRV 不等于立即下跌，只代表风险积累。",
        ),
        DATA_STOCK,
        competition_group="mvrv_nupl",
        level_polarity=LEVEL_INVERSE,
        level_direction_rule="水平逆向：MVRV 低估（低分位）= 接近/低于成本、卖压衰竭、买盘支撑"
        "（d=+1）；高估（高分位）= 浮盈兑现卖压、阻力（d=-1）；越低估买盘越强，越高估卖压越强。",
    ),
    "nupl": _sem(
        "nupl",
        "C6",
        "NUPL",
        "净未实现盈亏，市场整体浮盈/浮亏的归一化度量，与 MVRV 同源。",
        CHANNEL_VALUATION,
        AXIS_POSITIONAL,
        POLARITY_NONE,
        "高 NUPL 代表贪婪/获利了结压力（空头风险），负 NUPL 代表投降/卖压衰竭" "（多头机会）。",
        EXTREMUM_REVERSAL,
        "用历史周期分位；极端高低对应周期顶部/底部区域。",
        "level_map(pct_rank(nupl), polarity=inverse, lower_tail=0.10, upper_tail=0.90)",
        "浮盈扩大 → 兑现动机上升；浮亏扩大 → 割肉后卖压衰竭。",
        "PB/托宾 Q；链上成本基础。",
        "扩张/周期分位；必须 detrend。",
        (
            "与 MVRV 完全同源，进入同一竞赛组；按敏感度分配信号价值，禁止同权重复计权。",
            "慢变量，短周期无效。",
        ),
        DATA_STOCK,
        competition_group="mvrv_nupl",
        level_polarity=LEVEL_INVERSE,
        level_direction_rule="水平逆向：NUPL 为负（低分位）= 投降后卖压衰竭、潜在买盘（d=+1）；"
        "NUPL 高位（高分位）= 贪婪兑现压力、卖压（d=-1）。",
    ),
    "puell_multiple": _sem(
        "puell_multiple",
        "C6",
        "Puell Multiple",
        "矿工每日发行收入相对其年均值的倍数，衡量矿工收入压力或繁荣。",
        CHANNEL_VALUATION,
        AXIS_POSITIONAL,
        POLARITY_NONE,
        "Puell 极低代表矿工收入压力/投降（底部区域，多头机会）；极高代表矿工收入"
        "繁荣/卖压动机（空头风险）。",
        EXTREMUM_REVERSAL,
        "周期分位；减半后需调整基线。",
        "level_map(pct_rank(puell), polarity=inverse, lower_tail=0.10, upper_tail=0.90)",
        "矿工收入低 → 抛售库存/关机 → 卖压后衰竭；收入高 → 矿工兑现动机上升。",
        "矿业公司单位毛利/产能盈利周期。",
        "周期分位；减半后需调整基线。",
        (
            "减半导致结构性下移，必须周期调整。",
            "与 hashrate 联读。",
        ),
        DATA_STOCK,
        requires_pairing=("hashrate",),
        competition_group="miner_economics",
        level_polarity=LEVEL_INVERSE,
        level_direction_rule="水平逆向：Puell 极低（低分位）= 矿工收入压力/投降、底部买盘（d=+1）；"
        "极高（高分位）= 矿工兑现卖压（d=-1）。",
    ),
    "reserve_risk": _sem(
        "reserve_risk",
        "C6",
        "储备风险",
        "价格相对长期持有者机会成本的估值指标，衡量长期持币信心与价格风险。",
        CHANNEL_VALUATION,
        AXIS_POSITIONAL,
        POLARITY_NONE,
        "储备风险高代表价格相对长期成本过高（空头风险），低代表低估（多头机会）。",
        EXTREMUM_REVERSAL,
        "周期分位；极端高位对应长期持有者兑现风险。",
        "level_map(pct_rank(reserve_risk), polarity=inverse, lower_tail=0.10, upper_tail=0.90)",
        "价格相对长期成本过高 → 长期持有者兑现动机上升；过低 → 低估。",
        "风险溢价/ERP；长期持有成本。",
        "周期分位的扩张统计；按牛熊与减半周期分层。",
        (
            "当前有效历史点为 0，暂不能建立历史统计。",
            "慢变量，短周期无效。",
        ),
        DATA_STOCK,
        requires_pairing=("mvrv",),
        level_polarity=LEVEL_INVERSE,
        level_direction_rule="水平逆向：储备风险高（高分位）= 价格相对长期持有成本过高、长期兑现"
        "卖压（d=-1）；低（低分位）= 低估、潜在买盘（d=+1）。",
    ),
    # ------------------------------------------------------------------ C7
    "btc_dominance": _sem(
        "btc_dominance",
        "C7",
        "BTC 市占率",
        "BTC 市值占全市场市值的比例，反映资金在 BTC 与山寨之间的轮动。",
        CHANNEL_BREADTH,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "主导率上升通常代表资金向 BTC 集中/避险（BTC 相对强势）；但若全市场下跌，"
        "主导率上升可能只是跌得少，必须与全市场方向联读。",
        EXTREMUM_TWO_SIDED,
        "份额变化的扩张分位；极端高/低代表风格拥挤。",
        "sign(Δdominance) when market up; context-dependent when market down",
        "风险偏好下降 → 资金回流 BTC；风险偏好上升 → 资金流向山寨，主导率下降。",
        "大盘股/小盘股风格轮动、避险资产份额。",
        "份额变化的扩张分位；按市场 regime 分层。",
        (
            "当前历史较短，长期统计显著性不足，仅作观测并标记积累中。",
            "全市场市值口径影响分母。",
            "主导率上升不等于 BTC 上涨。",
        ),
        DATA_STOCK,
        requires_pairing=("global_change_24h",),
        competition_group="breadth",
    ),
    "stablecoin_total": _sem(
        "stablecoin_total",
        "C7",
        "稳定币总流通量",
        "稳定币总发行量，代表加密市场内的法币计价干火药与潜在购买力。",
        CHANNEL_LIQUIDITY,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "稳定币总量上升代表增量资金/潜在买盘（多头力量），下降代表资金撤离。",
        EXTREMUM_CONTINUATION,
        "对数增长的扩张分位；极端扩张代表流动性脉冲，极端收缩代表去杠杆。",
        "sign(Δlog(stablecoin_total))",
        "稳定币增发 → 场内购买力增加 → 潜在买盘；赎回 → 购买力下降。",
        "货币供应量/M2、基金现金仓位、干火药。",
        "对数增长的扩张分位；按流动性 regime 分层。",
        (
            "稳定币增发可能是避险/套利需求，不必然买 BTC。",
            "缺少交易所稳定币余额，传导链不完整。",
            "慢变量，对 7 日收益的解释力天然有限。",
        ),
        DATA_STOCK,
        requires_pairing=("btc_forward_7d_log_return",),
    ),
    "global_change_24h": _sem(
        "global_change_24h",
        "C7",
        "全市场 24h 涨跌",
        "全市场总市值 24 小时变化率，代表整体风险偏好与市场结果。",
        CHANNEL_BREADTH,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "全市场上涨代表风险偏好上升（多头力量），下跌代表风险厌恶。",
        EXTREMUM_CONTINUATION,
        "历史分位；极端涨跌读情绪/动量，但与 BTC 收益高度共线。",
        "sign(global_change_24h)",
        "全市场市值变化 → 风险偏好/资金流结果；与 BTC 收益高度共线。",
        "指数涨跌、市场 beta。",
        "历史分位；与 BTC 收益共线时权重收缩，进入 breadth 竞赛组。",
        (
            "是结果变量而非原因，且与 BTC 收益高度共线。",
            "当前历史较短，尚不能建立长期历史统计，仅作观测并标记积累中。",
            "与 breadth 组竞赛，按敏感度分配信号价值，禁止同权重复计权。",
        ),
        DATA_ROLLING_24H,
        requires_pairing=("btc_trailing_1d_log_return",),
        competition_group="breadth",
    ),
    # ------------------------------------------------------------------ C8
    "us10y": _sem(
        "us10y",
        "C8",
        "10 年期美债收益率",
        "美国 10 年期国债收益率，代表长期无风险利率与贴现率。",
        CHANNEL_POLICY,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "收益率上升代表贴现率上升/流动性收紧（空头力量），下降代表宽松（多头力量）。",
        EXTREMUM_CONTINUATION,
        "日频差分的扩张分位；快速上行代表冲击，缓慢上行代表趋势。",
        "-Δus10y",
        "长端利率上升 → 贴现率上升/金融条件收紧 → 风险资产估值压力。",
        "DCF 贴现率、债券收益率。",
        "日频差分的扩张分位；按利率 regime 分层。",
        (
            "日频为交易日观测，周末/假日不填值。",
            "零变化多，需 rolling_std + 前一真实观测差分。",
            "利率与 BTC 的关系随 regime 变化。",
        ),
        DATA_STOCK,
        requires_pairing=("dxy_broad", "vix"),
        competition_group="rates_dollar",
    ),
    "dxy_broad": _sem(
        "dxy_broad",
        "C8",
        "广义美元指数",
        "美元相对一篮子货币的广义汇率，代表全球美元流动性与风险资产的外部金融条件。",
        CHANNEL_CROSS_ASSET,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "美元走强代表全球流动性收紧/风险资产压力（空头力量），美元走弱代表宽松（多头力量）。",
        EXTREMUM_CONTINUATION,
        "日频差分的扩张分位；美元周期高位代表持续压力。",
        "-Δdxy_broad",
        "美元走强 → 全球美元融资条件收紧 → 风险资产/加密承压。",
        "美元指数、DXY；新兴市场资金流。",
        "日频差分的扩张分位；按美元周期分层。",
        (
            "DTWEXBGS 为交易日数据。",
            "美元与 BTC 关系在避险/流动性危机中可能反转。",
            "需资产条件化（对黄金等不同）。",
        ),
        DATA_STOCK,
        requires_pairing=("us10y", "vix"),
        competition_group="rates_dollar",
    ),
    "vix": _sem(
        "vix",
        "C8",
        "VIX 波动率指数",
        "标普 500 隐含波动率，代表市场风险厌恶与不确定性。",
        CHANNEL_CROSS_ASSET,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "VIX 上升代表风险厌恶/避险（空头力量），下降代表风险偏好回升（多头力量）；"
        "极端低波动代表自满风险。",
        EXTREMUM_TWO_SIDED,
        "log 变化/分位的扩张统计；极端高=恐慌，极端低=自满，双侧都不稳定。",
        "-sign(Δvix)",
        "VIX 上升 → 风险厌恶/去杠杆 → 风险资产压力；VIX 极低 → 自满/杠杆积累。",
        "VIX、MOVE、信用利差。",
        "log 变化/分位的扩张统计；按波动 regime 分层。",
        (
            "VIX 是波动率而非方向价格。",
            "与 BTC 的关系不稳定，需资产条件化。",
            "极端低值也是风险信号，不能只读单边。",
        ),
        DATA_STOCK,
        requires_pairing=("dxy_broad", "us10y", "dvol_btc"),
        competition_group="vol_fear",
    ),
    # ------------------------------------------------------------------ news
    "news_count_24h": _sem(
        "news_count_24h",
        "news",
        "24h 新闻计数",
        "过去 24 小时与加密相关的新闻条数，表征注意力与信息流量。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "新闻数量本身不指多空；它只表征注意力强度，方向需结合新闻情绪、价格与资金流。",
        EXTREMUM_TWO_SIDED,
        "新闻爆发代表注意力极值，常伴随波动放大；方向取决于叙事内容。",
        "attention_only",
        "新闻增加 → 注意力/参与度上升 → 波动与交易量放大；方向由内容决定。",
        "Google Trends、媒体曝光度、AAII 调查响应率。",
        "log1p 后的扩张分位；按时段/星期条件化。",
        (
            "计数零膨胀、转载簇发，须去重。",
            "无方向；不能直接赋多空符号。",
            "无新闻不等于中性，可能是数据缺失。",
        ),
        DATA_ROLLING_24H,
        requires_pairing=("fear_greed", "btc_abs_1d_log_return"),
        competition_group="attention",
    ),
    "total_news_records": _sem(
        "total_news_records",
        "news",
        "累计新闻记录",
        "新闻记录累计存量，其变化代表新增注意力。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "累计记录变化只代表新增注意力，不指多空方向。",
        EXTREMUM_NA,
        "不按超买超卖读；只作注意力状态背景。",
        "attention_only",
        "累计记录增加 → 新增注意力 → 波动与参与度上升，方向由内容决定。",
        "媒体曝光累计量、搜索指数累计量。",
        "差分的扩张分位；按时段条件化。",
        (
            "样本约 24 点，历史统计不足。",
            "无方向，不能独立赋多空符号。",
        ),
        DATA_STOCK,
        requires_pairing=("news_count_24h",),
        competition_group="attention",
    ),
    # ------------------------------------------------- C2 扩容（2026-12-12）
    # 说明：竞赛组必须 ≥2 成员（组内按敏感度分配价值）。DVOL 与期权 PCR 同属
    # Deribit 期权恐惧复合体，和 VIX 一起进 vol_fear；聪明钱三因子同源进
    # smart_crowd；社媒情绪两因子进 social_tone；搜索注意力并入既有 attention。
    "dvol_btc": _sem(
        "dvol_btc",
        "C2",
        "BTC 隐含波动率指数 DVOL",
        "Deribit 比特币 30 天前瞻隐含波动率指数，由期权报价反解的年化波动预期；"
        "读数上升代表市场为未来波动支付的保险溢价变高。",
        CHANNEL_SENTIMENT,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "DVOL 上升代表期权市场恐慌、风险厌恶上升（空头力量）；下降代表自满/风险偏好"
        "回升（多头力量）；方向与 DVOL 变化符号相反。",
        EXTREMUM_TWO_SIDED,
        "用自身扩张分位：极端高=恐慌，极端低=自满与杠杆积累，双侧都不稳定。",
        "-sign(Δdvol_btc)",
        "隐含波动上升 → 期权买方付费意愿与做市商对冲需求增加 → 风险资产波动放大、去杠杆压力。",
        "VIX 对美股、MOVE 对利率互换。",
        "log 差分的扩张分位；按波动 regime 分层。",
        (
            "与 VIX 高度共线，必须联读并按 vol_fear 竞赛组收缩权重，禁止同权重复计权。",
            "DVOL 是前瞻隐含波动，不是已实现波动，不能当价格方向信号单读。",
            "极端低值同样是风险信号（自满），不能只读单边。",
        ),
        DATA_STOCK,
        requires_pairing=("vix",),
        competition_group="vol_fear",
    ),
    "opt_put_call_oi_ratio": _sem(
        "opt_put_call_oi_ratio",
        "C2",
        "期权看跌看涨持仓比（OI 加权）",
        "按未平仓合约量加权的 put/call 比率，衡量期权持仓结构中防守（put）相对进攻"
        "（call）的份额；高读数代表下行保护需求拥挤。",
        CHANNEL_CROWDING,
        AXIS_POSITIONAL,
        POLARITY_NONE,
        "水平按逆向读：PCR 极高代表下行保护拥挤、恐慌卖压已被定价；极低代表自满、"
        "缺少保护；中间区间方向性弱。",
        EXTREMUM_REVERSAL,
        "用自身历史分位，不用固定 1；极端持续期越长，反转风险越高。",
        "level_map(pct_rank(pcr), polarity=inverse, lower_tail=0.10, upper_tail=0.90)",
        "保护需求拥挤 → 下行保险变贵 → 恐慌定价后卖压衰竭；保护缺失 → 波动放大时踩踏风险上升。",
        "CBOE 股票 Put/Call ratio。",
        "自身扩张分位；样本自接入日起自然累积。",
        (
            "按 OI 加权而非合约张数，避免深虚合约数量噪声。",
            "与 DVOL/VIX 同属恐惧复合体，进同一竞赛组，禁止同权重复计权。",
            "样本从接入日起累积，历史统计不足时只用分位、不下结论。",
        ),
        DATA_STOCK,
        competition_group="vol_fear",
        level_polarity=LEVEL_INVERSE,
        cold_start_center=1.0,
        level_direction_rule="水平逆向：PCR 极高（高分位）= 下行保护拥挤、恐慌已定价、"
        "潜在买盘（d=+1）；极低（低分位）= 保护缺失、自满（d=-1）；越极端力量越强。",
    ),
    "social_sentiment_btc": _sem(
        "social_sentiment_btc",
        "C2",
        "BTC 社媒情绪得分",
        "币安 Web3 社媒热度榜中 BTC 相关讨论的情绪打分（-1/0/+1），代表散户舆论"
        "对 BTC 的即时倾向。",
        CHANNEL_SENTIMENT,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "情绪得分上升代表社媒看多倾向增强（多头力量），下降代表转向看空；极端一致"
        "读拥挤，需结合持续期。",
        EXTREMUM_TWO_SIDED,
        "自身历史分位；极端一致不直接外推，先看持续期与价格背离。",
        "sign(social_sentiment_btc)",
        "社媒看多倾向上升 → 散户边际买盘增加；但一致乐观也意味着后续买盘耗尽。",
        "AAII 散户情绪调查、Twitter 情绪指数。",
        "自身历史分位；样本按日累积，90 天内只作观察。",
        (
            "清洗口径：榜单已剔除代币化股票（Tokenized Stocks*）。",
            "与 social_sentiment_breadth 同源，进 social_tone 竞赛组，禁止同权重复计权。",
            "样本自接入日起累积，历史统计不足。",
        ),
        DATA_STOCK,
        requires_pairing=("fear_greed",),
        competition_group="social_tone",
        cold_start_center=0.0,
    ),
    "social_sentiment_breadth": _sem(
        "social_sentiment_breadth",
        "C2",
        "社媒情绪宽度",
        "币安 Web3 社媒榜单中正面情绪代币占比（positive/scored），衡量舆论看多的"
        "横截面广度而非单一标的情绪。",
        CHANNEL_BREADTH,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "正面占比上升代表看多情绪扩散（多头力量），下降代表情绪转弱；极端高位代表"
        "全面乐观、拥挤风险上升。",
        EXTREMUM_TWO_SIDED,
        "自身历史分位；极端高位读拥挤，极端低位读恐慌衰竭。",
        "sign(social_sentiment_breadth - 0.5)",
        "情绪宽度扩大 → 风险偏好扩散 → 边际买盘面扩大；收窄则相反。",
        "市场宽度指标（涨跌家数比）、情绪扩散指数。",
        "自身历史分位；按日累积。",
        (
            "清洗口径：榜单已剔除代币化股票（Tokenized Stocks*）。",
            "与 social_sentiment_btc 同源，进 social_tone 竞赛组，禁止同权重复计权。",
            "样本自接入日起累积，历史统计不足。",
        ),
        DATA_STOCK,
        requires_pairing=("fear_greed",),
        competition_group="social_tone",
        cold_start_center=0.5,
    ),
    "search_attention": _sem(
        "search_attention",
        "C2",
        "链上搜索注意力中位数",
        "币安 Web3 搜索榜代币 24h 搜索次数中位数，表征散户对链上标的的注意力强度，"
        "不指多空方向。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "搜索量只表征注意力，不映射多空；方向需结合情绪得分与资金流。",
        EXTREMUM_TWO_SIDED,
        "注意力爆发常伴随波动放大；方向取决于叙事内容，不按超买超卖读。",
        "attention_only",
        "搜索增加 → 注意力与参与度上升 → 波动与成交放大；方向由内容决定。",
        "Google Trends、百度指数。",
        "log1p 后的扩张分位；按时段条件化。",
        (
            "清洗口径：搜索榜已剔除代币化股票（stockCompanyName 非空）。",
            "与新闻计数同组 attention 竞赛，禁止同权重复计权。",
            "无方向；样本自接入日起累积。",
        ),
        DATA_ROLLING_24H,
        requires_pairing=("fear_greed",),
        competition_group="attention",
    ),
    "smart_buy_tx_ratio": _sem(
        "smart_buy_tx_ratio",
        "C2",
        "聪明钱买入笔数占比",
        "币安 Web3 聪明钱榜中买入交易笔数占全部交易笔数的比例，衡量专业资金的" "主动买入倾向。",
        CHANNEL_CROWDING,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "正常区间：买入笔数占比高于 0.5 代表主动买盘占优（多头力量）；但极端高占比"
        "代表追高拥挤，按反转读。",
        EXTREMUM_TWO_SIDED,
        "自身历史分位；极端阈值用 Q05/Q95，不用固定值。",
        "normal: sign(ratio - 0.5); tail: -sign(ratio - 0.5)",
        "买入笔数占比上升 → 主动买盘占优 → 价格上行压力；极端一致时买盘耗尽风险上升。",
        "主动买卖比（tick rule）、订单流不平衡。",
        "自身历史分位；样本按日累积。",
        (
            "笔数比不等于金额比，小单密集的高频行为会放大读数。",
            "榜单样本量小，噪声大，90 天内只作观察。",
            "聪明钱参与度与持仓占比已因无增量信息退出（2026-12-13）；本因子单独成组。",
        ),
        DATA_STOCK,
        competition_group="",
        conditional_rule=CONDITIONAL_EXTREME_REVERSAL,
        conditional_center=0.5,
        conditional_quantile=0.9,
        cold_start_center=0.5,
    ),
    # ===== 多资产类别 own 源（SPEC-20261216 P0-C）=====
    # 共同口径：语义先验固定，不按 IC 回改方向；周频/季频只在真实发布点加工。
    "gold_cot_noncomm_net": _sem(
        "gold_cot_noncomm_net",
        "C1",
        "黄金非商业净持仓",
        "CFTC 持仓报告中非商业（投机）多空净额，衡量黄金期货的投机仓位方向与规模。",
        CHANNEL_CROWDING,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "净多头上升代表投机资金加多（多头力量）；净空头上升代表加空；"
        "极端净持仓是拥挤，按反转读。",
        EXTREMUM_TWO_SIDED,
        "自身历史分位；极端阈值用 Q05/Q95，不用固定值。",
        "normal: sign(net); tail: -sign(net)",
        "投机净多增加 → 期货买盘与现货联动 → 金价上行压力；极端拥挤时平仓风险上升。",
        "CFTC COT 非商业净持仓 vs 商品价格。",
        "周频净持仓的历史分位（约 640 周）。",
        (
            "周频数据，禁止日频前向填充后再算均线/分位。",
            "净持仓是存量仓位，不是当日流量。",
            "报告截止周二、周五发布，面板按发布点可见。",
        ),
        DATA_STOCK,
        requires_pairing=("xau_trailing_1d_log_return",),
        competition_group="gold_futures_cot",
        conditional_rule=CONDITIONAL_EXTREME_REVERSAL,
        conditional_center=0.0,
        conditional_quantile=0.9,
    ),
    "gold_cot_open_interest": _sem(
        "gold_cot_open_interest",
        "C1",
        "黄金期货持仓量",
        "COMEX 黄金期货未平仓合约数，代表在场杠杆规模；变化是新增或退出杠杆。",
        CHANNEL_CROWDING,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "OI 单独不指方向，必须与价格联读：价涨+OI 增=新多入场，价跌+OI 增=新空入场。",
        EXTREMUM_TWO_SIDED,
        "OI 相对自身历史的极端高位代表杠杆拥挤，低位代表出清。",
        "sign(Δprice) * (ΔOI>0 ? 1.0 : 0.5)",
        "杠杆扩张 → 波动放大与强平连锁；去杠杆 → 被动买卖放大短期方向。",
        "期货持仓量与价格四象限。",
        "周频 OI 的扩张分位。",
        (
            "周频数据，禁止日频前向填充。",
            "OI 增加不等于看多，方向由价格四象限决定。",
        ),
        DATA_STOCK,
        requires_pairing=("xau_trailing_1d_log_return",),
        competition_group="gold_futures_cot",
        conditional_rule=CONDITIONAL_OI_PRICE_QUADRANT,
    ),
    "gold_central_bank_demand": _sem(
        "gold_central_bank_demand",
        "C3",
        "央行购金需求",
        "世界黄金协会季度供需中的央行净购金量，是黄金最稳定的官方部门需求。",
        CHANNEL_FLOW,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "央行净购金增加 = 官方部门买盘增强（多头力量）；净售出反之。",
        EXTREMUM_CONTINUATION,
        "季度序列样本少，用绝对水平与同比变化读，不套日频分位。",
        "sign(qoq_change)",
        "央行购金 → 官方储备需求 → 现货边际买盘 → 金价中枢抬升。",
        "央行外汇储备结构变化。",
        "季频 30+ 个季度的水平与同比。",
        (
            "季频数据，禁止日频前向填充，面板按 +30 天发布滞后可见。",
            "季度样本天然少，不能据此做高频择时。",
        ),
        DATA_FLOW,
        competition_group="gold_official_demand",
    ),
    "gold_etf_demand": _sem(
        "gold_etf_demand",
        "C1",
        "黄金 ETF 需求",
        "世界黄金协会季度供需中的 ETF 净流入（吨），代表投资需求的边际变化。",
        CHANNEL_FLOW,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "ETF 净流入上升 = 投资需求增强（多头力量）；净流出反之。",
        EXTREMUM_CONTINUATION,
        "季度流量用符号与同比读，不做日频分位。",
        "sign(etf_demand)",
        "ETF 申购 → 基金购金 → 现货买盘 → 金价上行压力。",
        "股票 ETF 申赎与指数。",
        "季频 30+ 个季度。",
        ("季频数据，禁止日频前向填充。", "季度流量与价格短期波动不必同步。"),
        DATA_FLOW,
        competition_group="gold_official_demand",
    ),
    "real_rate_10y": _sem(
        "real_rate_10y",
        "C6",
        "10 年期实际利率",
        "10 年期 TIPS 隐含实际利率，是持有黄金的机会成本；实际利率上行压制金价。",
        CHANNEL_VALUATION,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "实际利率上行 = 持有黄金机会成本上升 = 空头力量；下行反之。",
        EXTREMUM_CONTINUATION,
        "自身历史分位；负利率区间单独分层解读。",
        "-sign(Δreal_rate)",
        "实际利率 → 持有成本 → 黄金相对吸引力 → 资金在黄金与 TIPS 间再配置。",
        "TIPS 收益率与金价的反向关系。",
        "日频 20 年历史分位。",
        (
            "实际利率不是唯一定价因子，央行购金与避险需求会阶段性盖过它。",
            "FRED 日频依赖交易日，缺口不补。",
        ),
        DATA_STOCK,
    ),
    "gold_volume_usd": _sem(
        "gold_volume_usd",
        "C7",
        "黄金成交额",
        "黄金永续/现货的美元成交额，衡量参与度与流动性。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "成交额只反映参与度，不映射多空方向。",
        EXTREMUM_NA,
        "不按极值读方向；仅作注意力/流动性背景。",
        "attention_only",
        "成交额上升 → 参与度与波动放大；方向由其他维度决定。",
        "成交量与价格位置组合。",
        "log1p 后的扩张分位。",
        ("成交额放大不等于趋势方向，禁止单独定向。", "单交易所口径，不代表全球黄金成交。"),
        DATA_FLOW,
    ),
    "copper_cot_noncomm_net": _sem(
        "copper_cot_noncomm_net",
        "C1",
        "铜非商业净持仓",
        "COMEX 铜期货非商业净持仓，衡量铜的投机仓位方向与拥挤度。",
        CHANNEL_CROWDING,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "净多上升 = 投机加多（多头力量）；极端净持仓按反转读。",
        EXTREMUM_TWO_SIDED,
        "自身历史分位；极端阈值用 Q05/Q95。",
        "normal: sign(net); tail: -sign(net)",
        "投机净多增加 → 期货买盘 → 铜价上行压力；极端拥挤时平仓风险上升。",
        "CFTC COT 非商业净持仓 vs 商品价格。",
        "周频净持仓的历史分位（约 640 周）。",
        ("周频数据，禁止日频前向填充。", "铜的宏观需求属性强，仓位信号易被宏观盖过。"),
        DATA_STOCK,
        requires_pairing=("xcu_trailing_1d_log_return",),
        conditional_rule=CONDITIONAL_EXTREME_REVERSAL,
        conditional_center=0.0,
        conditional_quantile=0.9,
    ),
    "lme_copper_stock": _sem(
        "lme_copper_stock",
        "C3",
        "LME 铜库存",
        "LME 注册仓库铜库存（吨），是可见的现货供给缓冲。",
        CHANNEL_FLOW,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "库存上升 = 供给宽松 = 空头力量；去库 = 现货紧张 = 多头力量。",
        EXTREMUM_CONTINUATION,
        "自身历史分位；低库存区间对价格弹性更大。",
        "-sign(Δstock)",
        "库存 → 现货可交割量 → 挤仓风险与现货升水 → 铜价。",
        "交易所库存与商品价格的反向关系。",
        "日频约 1 年历史分位。",
        ("样本约 250 个交易日，长周期分位需随回填扩展。", "LME 库存不含保税区/社会库存。"),
        DATA_STOCK,
    ),
    "lme_copper_spread_3m_cash": _sem(
        "lme_copper_spread_3m_cash",
        "C6",
        "LME 铜 3M-现货价差",
        "三个月期货与现货价差，正值 contango（供给宽松），负值 backwardation（现货紧张）。",
        CHANNEL_VALUATION,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "价差上行（contango 加深）= 供给宽松 = 空头力量；价差转负（backwardation）= 多头力量。",
        EXTREMUM_CONTINUATION,
        "零轴=平水；极端 backwardation 是挤仓特征，按延续读。",
        "-sign(spread)",
        "价差 → 期限结构 → 持有/交割激励 → 现货紧张度 → 铜价。",
        "商品期限结构与便利收益。",
        "日频约 1 年历史分位；零轴为结构中性。",
        ("价差口径依赖 LME 官方结算，非实时。", "极端值可能是单一仓库挤仓，非全局供需。"),
        DATA_STOCK,
    ),
    "wti_cot_noncomm_net": _sem(
        "wti_cot_noncomm_net",
        "C1",
        "WTI 非商业净持仓",
        "NYMEX WTI 原油期货非商业净持仓，衡量原油投机仓位方向与拥挤度。",
        CHANNEL_CROWDING,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "净多上升 = 投机加多（多头力量）；极端净持仓按反转读。",
        EXTREMUM_TWO_SIDED,
        "自身历史分位；极端阈值用 Q05/Q95。",
        "normal: sign(net); tail: -sign(net)",
        "投机净多增加 → 期货买盘 → 油价上行压力；极端拥挤时平仓风险上升。",
        "CFTC COT 非商业净持仓 vs 商品价格。",
        "周频净持仓的历史分位（约 640 周）。",
        ("周频数据，禁止日频前向填充。", "原油受地缘事件驱动，仓位信号会阶段性失效。"),
        DATA_STOCK,
        requires_pairing=("cl_trailing_1d_log_return",),
        conditional_rule=CONDITIONAL_EXTREME_REVERSAL,
        conditional_center=0.0,
        conditional_quantile=0.9,
    ),
    "eia_crude_stocks": _sem(
        "eia_crude_stocks",
        "C3",
        "EIA 原油库存",
        "美国商业原油库存（千桶），周度供需平衡的可见结果。",
        CHANNEL_FLOW,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "库存累积 = 供给过剩/需求走弱 = 空头力量；去库 = 多头力量。",
        EXTREMUM_CONTINUATION,
        "自身历史分位与季节性分位并读。",
        "-sign(Δstocks)",
        "库存 → 供需缺口 → 现货贴水/升水 → 油价。",
        "商业库存与商品价格的反向关系。",
        "周频约 620 周历史分位。",
        ("周频数据，禁止日频前向填充。", "季节性（检修/驾驶季）会污染同环比。"),
        DATA_STOCK,
        competition_group="crude_inventory",
    ),
    "eia_gasoline_stocks": _sem(
        "eia_gasoline_stocks",
        "C3",
        "EIA 汽油库存",
        "美国商业汽油库存（千桶），反映炼厂产出与终端消费的平衡。",
        CHANNEL_FLOW,
        AXIS_DIRECTIONAL,
        POLARITY_OPPOSITE,
        "汽油累库 = 终端需求偏弱 = 空头力量；去库 = 多头力量。",
        EXTREMUM_CONTINUATION,
        "自身历史分位与季节性分位并读。",
        "-sign(Δstocks)",
        "汽油库存 → 裂解价差与炼厂利润 → 原油需求 → 油价。",
        "成品油库存与裂解价差。",
        "周频约 620 周历史分位。",
        ("周频数据，禁止日频前向填充。", "汽油受季节性出行需求影响显著。"),
        DATA_STOCK,
        competition_group="crude_inventory",
    ),
    "sp500_cot_noncomm_net": _sem(
        "sp500_cot_noncomm_net",
        "C1",
        "E-mini S&P500 非商业净持仓",
        "CME E-mini S&P500 期货非商业净持仓，衡量股指期货的投机仓位方向。",
        CHANNEL_CROWDING,
        AXIS_DIRECTIONAL,
        POLARITY_CONDITIONAL,
        "净多上升 = 投机加多（多头力量）；极端净多/净空按反转读。",
        EXTREMUM_TWO_SIDED,
        "自身历史分位；极端阈值用 Q05/Q95。",
        "normal: sign(net); tail: -sign(net)",
        "股指期货净多增加 → 风险偏好上升 → 指数上行压力；极端拥挤时回撤风险上升。",
        "CFTC COT 股指期货净持仓 vs 指数。",
        "周频净持仓的历史分位。",
        ("周频数据，禁止日频前向填充。", "股指 COT 以套保盘为主，非商业口径需谨慎解读。"),
        DATA_STOCK,
        requires_pairing=("us500_trailing_1d_log_return",),
        conditional_rule=CONDITIONAL_EXTREME_REVERSAL,
        conditional_center=0.0,
        conditional_quantile=0.9,
    ),
    "cboe_index_pc_ratio": _sem(
        "cboe_index_pc_ratio",
        "C2",
        "CBOE 指数期权 Put/Call",
        "CBOE 指数期权看跌/看涨成交比，衡量机构对冲与恐慌强度。",
        CHANNEL_SENTIMENT,
        AXIS_POSITIONAL,
        POLARITY_NONE,
        "高位 = 恐慌/对冲需求拥挤；低位 = 自满。按水平分位读，不按变化方向读。",
        EXTREMUM_REVERSAL,
        "分位高位（恐慌极致）常对应阶段性底部，按反转读；低位自满对应脆弱性。",
        "level_map(pct_rank(pc_ratio), polarity=same_sign, lower_tail=0.10, upper_tail=0.90)",
        "PCR 抬升 → 对冲需求增加 → 恐慌定价 → 极端处反向（抛压衰竭）。",
        "VIX 与 put/call 比率的反向组合。",
        "日频 20 年历史分位。",
        (
            "PCR 变化含结构性漂移（ETF 与零日期权占比上升），分位窗口需滚动。",
            "VIX 属 C8 公共风险因子，禁止替代本因子。",
        ),
        DATA_STOCK,
        level_polarity=LEVEL_SAME,
        level_direction_rule="高水平（恐慌极致）= 潜在买盘（+1，多头力量），低水平（自满）= 脆弱性（-1，空头力量）。",
        competition_group="us_index_sentiment",
    ),
    "cboe_total_pc_ratio": _sem(
        "cboe_total_pc_ratio",
        "C2",
        "CBOE 全市场 Put/Call",
        "CBOE 全市场（指数+股票+ETF）期权看跌/看涨成交比，衡量全市场情绪。",
        CHANNEL_SENTIMENT,
        AXIS_POSITIONAL,
        POLARITY_NONE,
        "高位 = 全市场恐慌；低位 = 自满。按水平分位读。",
        EXTREMUM_REVERSAL,
        "分位高位常对应阶段性底部，按反转读。",
        "level_map(pct_rank(pc_ratio), polarity=same_sign, lower_tail=0.10, upper_tail=0.90)",
        "全市场 PCR 抬升 → 对冲与恐慌扩散 → 极端处反向。",
        "全市场 put/call 与波动率指数。",
        "日频 20 年历史分位。",
        ("全市场口径混入 ETF 做市行为，噪声高于指数口径。",),
        DATA_STOCK,
        level_polarity=LEVEL_SAME,
        level_direction_rule="高水平（恐慌极致）= 潜在买盘（+1，多头力量），低水平（自满）= 脆弱性（-1，空头力量）。",
        competition_group="us_index_sentiment",
    ),
    "gold_implied_vol": _sem(
        "gold_implied_vol",
        "C2",
        "黄金隐含波动率 GVZ",
        "CBOE GVZ 是黄金期权隐含波动率指数，衡量黄金市场的恐慌与对冲成本。",
        CHANNEL_SENTIMENT,
        AXIS_POSITIONAL,
        POLARITY_NONE,
        "高位 = 恐慌/对冲需求拥挤；低位 = 自满。按水平分位读，不按变化方向读。",
        EXTREMUM_REVERSAL,
        "分位高位（恐慌极致）常对应阶段性底部，按反转读；低位自满对应脆弱性。",
        "level_map(pct_rank(gvz), polarity=same_sign, lower_tail=0.10, upper_tail=0.90)",
        "GVZ 抬升 → 期权对冲成本上升 → 恐慌定价 → 极端处反向（抛压衰竭）。",
        "VIX 与商品隐含波动率的关系。",
        "日频 17 年历史分位（2009-09 起）。",
        (
            "隐含波动率不等同已实现波动，分位窗口需随期权结构漂移滚动。",
            "VIX 属 C8 公共风险因子，禁止替代本因子（GVZ 才是本类 own）。",
        ),
        DATA_STOCK,
        level_polarity=LEVEL_SAME,
        level_direction_rule="高水平（恐慌极致）= 潜在买盘（+1，多头力量），低水平（自满）= 脆弱性（-1，空头力量）。",
    ),
    "oil_implied_vol": _sem(
        "oil_implied_vol",
        "C2",
        "原油隐含波动率 OVX",
        "CBOE OVX 是原油期权隐含波动率指数，衡量原油市场的恐慌与对冲成本。",
        CHANNEL_SENTIMENT,
        AXIS_POSITIONAL,
        POLARITY_NONE,
        "高位 = 恐慌/对冲需求拥挤；低位 = 自满。按水平分位读。",
        EXTREMUM_REVERSAL,
        "分位高位（恐慌极致）常对应阶段性底部，按反转读。",
        "level_map(pct_rank(ovx), polarity=same_sign, lower_tail=0.10, upper_tail=0.90)",
        "OVX 抬升 → 原油期权对冲成本上升 → 恐慌定价 → 极端处反向。",
        "VIX 与原油隐含波动率的关系。",
        "日频 17 年历史分位（2009-09 起）。",
        (
            "OVX 受地缘事件驱动，极端高位可持续数周，反转需配合价格结构确认。",
            "VIX 属 C8 公共风险因子，禁止替代本因子（OVX 才是本类 own）。",
        ),
        DATA_STOCK,
        level_polarity=LEVEL_SAME,
        level_direction_rule="高水平（恐慌极致）= 潜在买盘（+1，多头力量），低水平（自满）= 脆弱性（-1，空头力量）。",
    ),
    "brent_wti_spread": _sem(
        "brent_wti_spread",
        "C6",
        "Brent−WTI 价差",
        "Brent 与 WTI 现货价差（USD/桶），衡量非美海运市场相对美国内陆的紧张程度与出口套利窗口。",
        CHANNEL_VALUATION,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "价差走阔 = 非美现货紧张/出口套利打开 = 多头力量；收窄至极低 = 美油相对过剩 = 空头力量。",
        EXTREMUM_CONTINUATION,
        "自身历史分位；极端走阔后随套利船货回归，但按延续读，不做反向。",
        "sign(Δspread)",
        "价差 → 出口套利与跨区再平衡 → 库存地理分布 → 原油价格中枢。",
        "Brent-WTI 价差与美国原油出口量的关系。",
        "日频交集交易日历史分位（1987-05 起，约 8,400 个交易日）。",
        (
            "WTI（1986）与 Brent（1987）起点不同：分位只覆盖交集区间，禁止用单边长度冒充历史。",
            "价差含运费/品质差与合约规格差异，不等同纯期限结构。",
        ),
        DATA_STOCK,
    ),
    "nvda_revenue": _sem(
        "nvda_revenue",
        "C3",
        "NVDA 季度营收",
        "英伟达单季营业收入（SEC 10-Q/10-K），是算力需求的基本面结果。",
        CHANNEL_FLOW,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "营收同比增长加速 = 基本面改善（多头力量）；减速反之。",
        EXTREMUM_CONTINUATION,
        "季频样本少，用同比增速与连续加速/减速读。",
        "sign(Δyoy_growth)",
        "营收增长 → 盈利预期上修 → 估值与股价支撑。",
        "半导体周期与营收增速。",
        "季频 8+ 个季度的同比序列。",
        ("季频数据，禁止日频前向填充。", "单季度口径受确认时点影响，须按申报日可见。"),
        DATA_FLOW,
        competition_group="nvda_fundamentals",
    ),
    "nvda_gross_margin_pct": _sem(
        "nvda_gross_margin_pct",
        "C3",
        "NVDA 毛利率",
        "英伟达季度毛利率，反映产品结构与定价权。",
        CHANNEL_VALUATION,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "毛利率扩张 = 定价权/产品结构改善（多头力量）；收缩反之。",
        EXTREMUM_CONTINUATION,
        "季频用水平与环比变化读。",
        "sign(Δmargin)",
        "毛利率 → 单位盈利 → 盈利预期 → 股价。",
        "半导体公司毛利率周期。",
        "季频 8+ 个季度。",
        ("季频数据，禁止日频前向填充。", "毛利率受一次性存货减值影响。"),
        DATA_STOCK,
        competition_group="nvda_fundamentals",
    ),
    "nvda_net_margin_pct": _sem(
        "nvda_net_margin_pct",
        "C6",
        "NVDA 净利率",
        "英伟达季度净利率，是盈利质量与经营杠杆的估值侧代理。",
        CHANNEL_VALUATION,
        AXIS_DIRECTIONAL,
        POLARITY_SAME,
        "净利率扩张 = 经营杠杆改善（多头力量）；收缩反之。",
        EXTREMUM_CONTINUATION,
        "季频用水平与环比变化读。",
        "sign(Δmargin)",
        "净利率 → ROE/盈利质量 → 估值溢价。",
        "ROE 与净利率的估值溢价。",
        "季频 8+ 个季度。",
        (
            "净利率不是估值倍数，PE 派生需股价/每股收益对齐（后续工作包）。",
            "季频数据，禁止日频前向填充。",
        ),
        DATA_STOCK,
        competition_group="nvda_fundamentals",
    ),
    "nvda_volume": _sem(
        "nvda_volume",
        "C7",
        "NVDA 成交量",
        "英伟达日成交量（股），衡量参与度与流动性。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "成交量只反映参与度，不映射多空方向。",
        EXTREMUM_NA,
        "不按极值读方向。",
        "attention_only",
        "成交量上升 → 参与度与波动放大；方向由其他维度决定。",
        "成交量与价格位置组合。",
        "log1p 后的扩张分位。",
        ("成交量放大不等于趋势方向，禁止单独定向。",),
        DATA_FLOW,
        competition_group="nvda_attention",
    ),
    "nvda_amount_usd": _sem(
        "nvda_amount_usd",
        "C7",
        "NVDA 成交额",
        "英伟达日成交额（美元），衡量资金参与规模。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "成交额只反映参与规模，不映射多空方向。",
        EXTREMUM_NA,
        "不按极值读方向。",
        "attention_only",
        "成交额上升 → 资金参与度上升 → 波动放大。",
        "成交额与换手率组合。",
        "log1p 后的扩张分位。",
        ("成交额放大不等于趋势方向，禁止单独定向。",),
        DATA_FLOW,
        competition_group="nvda_attention",
    ),
    "wti_open_interest": _sem(
        "wti_open_interest",
        "C7",
        "WTI 持仓量（流动性代理）",
        "CFTC COT 口径的 WTI 期货总持仓量（周频），表征原油期货市场的参与规模与流动性。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "持仓量只反映参与规模，不映射多空方向；方向需结合价格与净持仓结构。",
        EXTREMUM_NA,
        "不按极值读方向；极端持仓同样需要净持仓方向配合。",
        "attention_only",
        "持仓量上升 → 参与规模与流动性上升 → 价格发现更充分、波动结构变化。",
        "交易所持仓量与成交量组合（本类无成交量源，用持仓量代理）。",
        "周频 600+ 周历史分位。",
        (
            "持仓量不是成交量，禁止冒充成交量或单独定向。",
            "周频数据，禁止日频前向填充。",
        ),
        DATA_STOCK,
        requires_pairing=("cl_trailing_30d_log_return",),
    ),
    # ------------------------------------- news（P0-D W2，市场级 public 注意力）
    "gold_news_volume": _sem(
        "gold_news_volume",
        "news",
        "黄金市场新闻量（GDELT）",
        "GDELT 按黄金关键词统计的日频匹配新闻条数，表征市场对黄金的注意力强度。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "新闻条数本身不指多空；只表征注意力强度，方向需结合新闻基调、价格与资金流。",
        EXTREMUM_TWO_SIDED,
        "新闻爆发代表注意力极值，常伴随波动放大；方向取决于叙事内容。",
        "attention_only",
        "新闻增加 → 注意力/参与度上升 → 波动与交易量放大；方向由内容决定。",
        "Google Trends、媒体曝光度。",
        "log1p 后的扩张分位；按时段/星期条件化。",
        (
            "计数零膨胀、转载簇发，须去重。",
            "市场级 public 源：逐资产只估 beta，不冒充本类 own。",
            "无方向；不能直接赋多空符号。",
        ),
        DATA_FLOW,
    ),
    "copper_news_volume": _sem(
        "copper_news_volume",
        "news",
        "铜市场新闻量（GDELT）",
        "GDELT 按铜/工业金属关键词统计的日频匹配新闻条数，表征市场对铜的注意力强度。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "新闻条数本身不指多空；只表征注意力强度，方向需结合新闻基调、价格与资金流。",
        EXTREMUM_TWO_SIDED,
        "新闻爆发代表注意力极值，常伴随波动放大；方向取决于叙事内容。",
        "attention_only",
        "新闻增加 → 注意力/参与度上升 → 波动与交易量放大；方向由内容决定。",
        "Google Trends、媒体曝光度。",
        "log1p 后的扩张分位；按时段/星期条件化。",
        (
            "计数零膨胀、转载簇发，须去重。",
            "市场级 public 源：逐资产只估 beta，不冒充本类 own。",
            "无方向；不能直接赋多空符号。",
        ),
        DATA_FLOW,
    ),
    "oil_news_volume": _sem(
        "oil_news_volume",
        "news",
        "原油市场新闻量（GDELT）",
        "GDELT 按原油/OPEC 关键词统计的日频匹配新闻条数，表征市场对原油的注意力强度。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "新闻条数本身不指多空；只表征注意力强度，方向需结合新闻基调、价格与资金流。",
        EXTREMUM_TWO_SIDED,
        "新闻爆发代表注意力极值，常伴随波动放大；方向取决于叙事内容。",
        "attention_only",
        "新闻增加 → 注意力/参与度上升 → 波动与交易量放大；方向由内容决定。",
        "Google Trends、媒体曝光度。",
        "log1p 后的扩张分位；按时段/星期条件化。",
        (
            "计数零膨胀、转载簇发，须去重。",
            "市场级 public 源：逐资产只估 beta，不冒充本类 own。",
            "无方向；不能直接赋多空符号。",
        ),
        DATA_FLOW,
    ),
    "equity_news_volume": _sem(
        "equity_news_volume",
        "news",
        "美股市场新闻量（GDELT）",
        "GDELT 按美股/财报关键词统计的日频匹配新闻条数，表征市场对美股指数的注意力强度。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "新闻条数本身不指多空；只表征注意力强度，方向需结合新闻基调、价格与资金流。",
        EXTREMUM_TWO_SIDED,
        "新闻爆发代表注意力极值，常伴随波动放大；方向取决于叙事内容。",
        "attention_only",
        "新闻增加 → 注意力/参与度上升 → 波动与交易量放大；方向由内容决定。",
        "Google Trends、媒体曝光度。",
        "log1p 后的扩张分位；按时段/星期条件化。",
        (
            "计数零膨胀、转载簇发，须去重。",
            "市场级 public 源：逐资产只估 beta，不冒充本类 own。",
            "无方向；不能直接赋多空符号。",
        ),
        DATA_FLOW,
    ),
    "nvda_news_volume": _sem(
        "nvda_news_volume",
        "news",
        "NVDA/半导体新闻量（GDELT）",
        "GDELT 按英伟达/半导体关键词统计的日频匹配新闻条数，表征行业注意力强度。",
        CHANNEL_ATTENTION,
        AXIS_NON_DIRECTIONAL,
        POLARITY_NONE,
        "新闻条数本身不指多空；只表征注意力强度，方向需结合新闻基调、价格与资金流。",
        EXTREMUM_TWO_SIDED,
        "新闻爆发代表注意力极值，常伴随波动放大；方向取决于叙事内容。",
        "attention_only",
        "新闻增加 → 注意力/参与度上升 → 波动与交易量放大；方向由内容决定。",
        "Google Trends、媒体曝光度。",
        "log1p 后的扩张分位；按时段/星期条件化。",
        (
            "计数零膨胀、转载簇发，须去重。",
            "行业级 public 源：逐资产只估 beta，不冒充个股 own。",
            "无方向；不能直接赋多空符号。",
        ),
        DATA_FLOW,
    ),
}

# 多资产类别：语义的 leader_asset 必须指向该类龙头（crypto 默认 BTC）。
# 语义本身仍冻结，这里只回填「该因子被谁解释」的资产归属。
_NON_CRYPTO_LEADER: dict[str, str] = {
    "gold_cot_noncomm_net": "XAU",
    "gold_cot_open_interest": "XAU",
    "gold_central_bank_demand": "XAU",
    "gold_etf_demand": "XAU",
    "real_rate_10y": "XAU",
    "gold_volume_usd": "XAU",
    "gold_implied_vol": "XAU",
    "copper_cot_noncomm_net": "XCU",
    "lme_copper_stock": "XCU",
    "lme_copper_spread_3m_cash": "XCU",
    "wti_cot_noncomm_net": "CL",
    "oil_implied_vol": "CL",
    "brent_wti_spread": "CL",
    "eia_crude_stocks": "CL",
    "eia_gasoline_stocks": "CL",
    "sp500_cot_noncomm_net": "US500",
    "cboe_index_pc_ratio": "US500",
    "cboe_total_pc_ratio": "US500",
    "nvda_revenue": "NVDA",
    "nvda_gross_margin_pct": "NVDA",
    "nvda_net_margin_pct": "NVDA",
    "nvda_volume": "NVDA",
    "nvda_amount_usd": "NVDA",
    "gold_news_volume": "XAU",
    "copper_news_volume": "XCU",
    "oil_news_volume": "CL",
    "wti_open_interest": "CL",
    "equity_news_volume": "US500",
    "nvda_news_volume": "NVDA",
}
for _name, _leader in _NON_CRYPTO_LEADER.items():
    FACTOR_SEMANTICS[_name] = replace(FACTOR_SEMANTICS[_name], leader_asset=_leader)


def get_semantics(factor_name: str) -> FactorSemantics:
    """未登记即报错，禁止隐式回退到统一语义。"""
    return FACTOR_SEMANTICS[factor_name]


def semantics_hash() -> str:
    """语义契约冻结哈希，报告与后续工作包必须携带。"""
    payload = json.dumps(
        {k: asdict(v) for k, v in sorted(FACTOR_SEMANTICS.items())},
        ensure_ascii=False,
        sort_keys=True,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def validate_semantics_registry() -> int:
    """校验覆盖率、枚举与冗余分组一致性；返回登记数量。"""
    from .processing_registry import PROCESSING_REGISTRY

    expected = set(PROCESSING_REGISTRY)
    actual = set(FACTOR_SEMANTICS)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        raise ValueError(f"semantics coverage mismatch: missing={missing}, extra={extra}")
    if len(actual) != len(PROCESSING_REGISTRY):
        raise ValueError("duplicate factor semantics entries")
    for name, sem in FACTOR_SEMANTICS.items():
        if sem.factor_name != name:
            raise ValueError(f"{name}: factor_name mismatch")
    return len(actual)
