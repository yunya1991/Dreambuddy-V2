# -*- coding: utf-8 -*-
"""把确定性结果渲染为完整研究报告；不生成买卖建议。"""

from __future__ import annotations

import json
from datetime import date
from typing import Any, Mapping

FORMAL_HORIZONS_DAYS = (90, 180, 365)


def _number(value: Any, *, percent: bool = False) -> str:
    if value is None:
        return "不可用"
    if percent:
        return f"{float(value):+.2%}"
    return f"{float(value):,.4g}"


def _points(points: Mapping[str, Any], *, percent: bool = False) -> str:
    return " / ".join(
        _number(points.get(point), percent=percent) for point in ("low", "mid", "high")
    )


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def render_markdown(
    result: Mapping[str, Any],
    *,
    sensitivity: Any = None,
    reverse_valuation: Any = None,
    data_quality: Any = None,
) -> str:
    horizon_days = (
        date.fromisoformat(result["target_date"]) - date.fromisoformat(result["as_of"])
    ).days
    scoring = result.get("outcome_scoring")
    if horizon_days not in FORMAL_HORIZONS_DAYS:
        scoring_eligibility = (
            f"当前期限 {horizon_days} 天不是预注册的 90/180/365 天；"
            "仅作研究，不进入正式到期评分。"
        )
    elif not isinstance(scoring, Mapping):
        scoring_eligibility = (
            f"当前期限 {horizon_days} 天属于 90/180/365，但缺少冻结的结果分类契约；"
            "不进入正式到期评分。"
        )
    else:
        scoring_eligibility = (
            f"当前期限 {horizon_days} 天且已冻结 outcome_scoring.v1，"
            "可进入正式到期结果登记；仍须通过 artifact、PIT、入退场与来源校验，"
            "不代表已经有到期样本或校准结论。"
        )
    lines = [
        f"# {result['asset']} 前瞻情景估值",
        "",
        "> 条件情景研究，不是确定目标价、目标价承诺或交易建议。情景区间不是统计置信区间。",
        "",
        "## 基准与版本",
        "",
        f"- as_of：{result['as_of']}；target_date：{result['target_date']}；币种：{result['currency']}",
        f"- model_version：{result['model_version']}；assumption_version：{result['assumption_version']}",
        f"- author：{result['author']}；approver：{result['approver']}；供应口径：{result['supply_basis']}",
        f"- 当前价格：{_number(result['current_price'])}；当前供应：{_number(result['current_supply'])}",
        f"- 当前网络价值口径：{_number(result['current_market_cap'])}",
        f"- 概率状态：{result['probability_status']}；校准状态：{result['calibration_status']}",
        f"- 研究完整性：{result['quality']['status']}；降级：{', '.join(result['quality']['degraded']) or '无'}",
        f"- 到期评分资格：{scoring_eligibility}",
        f"- 结果分类契约：`{_json(scoring) if isinstance(scoring, Mapping) else '未冻结'}`",
        "",
        "## 情景结果",
        "",
        "| 情景 | 概率 | 推导状态 | 目标市值低/中/高 | 未来供应低/中/高 | 目标价低/中/高 | 价格回报低/中/高 |",
        "|---|---:|---|---|---|---|---|",
    ]
    for scenario in result["scenarios"]:
        lines.append(
            f"| {scenario['name']} | {_number(scenario['probability'], percent=True)} "
            f"| {scenario['driver_chain_status']} | {_points(scenario['target_market_cap'])} "
            f"| {_points(scenario['future_supply'])} | {_points(scenario['target_price'])} "
            f"| {_points(scenario['price_return'], percent=True)} |"
        )

    lines.extend(["", "## 驱动方程与输入", ""])
    for scenario in result["scenarios"]:
        lines.append(f"### {scenario['name']}")
        lines.append(f"- valuation_method：{scenario['valuation_method']}")
        lines.append(f"- narrative：{scenario.get('narrative') or '未登记'}")
        if scenario["drivers"]:
            for driver in scenario["drivers"]:
                lines.append(
                    f"- `{driver.get('name')}` / `{driver.get('formula_id', 'unregistered')}`："
                    f"inputs=`{_json(driver.get('inputs', {}))}`"
                )
        else:
            lines.append("- 无驱动方程；目标市值仅为主观情景假设，不是模型公允价值。")
        total = scenario.get("total_return")
        if total:
            lines.append(
                f"- 总回报（加性归因）：{_number(total['expected_return'], percent=True)}；"
                f"成分=`{_json(total['components'])}`"
            )
        else:
            lines.append("- 总回报：不可用（组成不完整）；仅展示价格回报。")

    weighted = result["probability_weighted"]
    risk = result["risk"]
    lines.extend(
        [
            "",
            "## 概率加权与风险",
            "",
            f"- 加权目标价中值：{_number(weighted['target_price_mid'])}",
            f"- 预期价格回报：{_number(weighted['expected_price_return'], percent=True)}",
            f"- 预期总回报：{_number(weighted['expected_total_return'], percent=True)}",
            f"- 全情景最差端点回报：{_number(risk['stress_endpoint_return'], percent=True)}"
            f"（情景：{risk.get('worst_endpoint_scenario')}）",
            f"- 名称含 bear/熊 的情景中值收益：{_number(risk['bear_conditional_mid_return'], percent=True)}",
            f"- 中值亏损情景概率：{_number(risk['midpoint_loss_scenario_probability'], percent=True)}",
            f"- 描述性收益/压力损失比：{_number(risk['reward_to_stress_loss'])}",
            "- 风险定义：非 Sharpe、非 Sortino、非 ES；三情景离散结果不能替代统计尾部风险模型。",
            "- 总回报若展示，采用价格回报中值加质押、发行稀释、成本、税费的简化归因，不是复利精确值。",
            "- 发行稀释非零且未登记同区间、可核验的非重叠覆盖，或未来供应已含发行/解锁时，总回报置空，防止重复扣减。",
            "",
            "## 下行驱动",
            "",
        ]
    )
    downside = []
    for scenario in result["scenarios"]:
        for item in scenario.get("downside_drivers", []):
            downside.append(f"- {scenario['name']}：{item}")
    lines.extend(downside or ["- 未登记；研究完整性已降级。"])

    lines.extend(["", "## 敏感性", ""])
    variations = (
        sensitivity.get("variations", []) if isinstance(sensitivity, Mapping) else sensitivity
    )
    if variations:
        lines.append("| 扰动 | 加权目标价中值 | 预期价格回报 | 预期总回报 |")
        lines.append("|---|---:|---:|---:|")
        for item in variations:
            lines.append(
                f"| {item['name']} | {_number(item.get('target_price_mid'))} "
                f"| {_number(item.get('expected_price_return'), percent=True)} "
                f"| {_number(item.get('expected_total_return'), percent=True)} |"
            )
        for item in variations:
            if item.get("total_return_note"):
                lines.append(f"- {item['name']} 总回报口径：`{item['total_return_note']}`")
        transfers = (
            sensitivity.get("probability_transfers", []) if isinstance(sensitivity, Mapping) else []
        )
        for transfer in transfers:
            label = (
                f"probability:{transfer['source']}->{transfer['target']}:"
                f"{transfer['amount']:.0%}"
            )
            lines.append(
                f"- {label}：预期价格回报 "
                f"{_number(transfer.get('expected_price_return_before'), percent=True)} → "
                f"{_number(transfer.get('expected_price_return_after'), percent=True)}；"
                "仅为概率敏感性诊断，不是默认概率建议。"
            )
    else:
        lines.append("- 本次未运行敏感性；不得据此判断排名稳健性。")

    lines.extend(["", "## 反向估值", ""])
    if reverse_valuation and reverse_valuation.get("status") == "available":
        lines.append(
            f"- 方法：`{reverse_valuation['method']}`；情景：{reverse_valuation.get('scenario')}"
        )
        lines.append(
            f"- target_multiple：{_number(reverse_valuation.get('target_multiple'))}；"
            f"required_normalized_holder_revenue："
            f"{_number(reverse_valuation.get('required_normalized_holder_revenue'))}"
        )
        lines.append(
            f"- registered_normalized_holder_revenue_mid："
            f"{_number(reverse_valuation.get('registered_normalized_holder_revenue_mid'))}；"
            f"revenue_gap：{_number(reverse_valuation.get('revenue_gap'))}；"
            f"revenue_gap_ratio：{_number(reverse_valuation.get('revenue_gap_ratio'), percent=True)}"
        )
        lines.append("- 该反推是隐含经营预期诊断，不是价格预测。")
    elif reverse_valuation:
        lines.append(
            f"- 不可用：{reverse_valuation.get('reason')}；{reverse_valuation.get('note', '')}"
        )
    else:
        lines.append("- 未提供反向收入/倍数诊断；无现金流资产不得硬套 holder revenue。")

    lines.extend(["", "## 证伪阈值与复核", ""])
    triggers = list(result.get("falsification_triggers", []))
    for scenario in result["scenarios"]:
        triggers.extend(
            {**item, "scenario": scenario["name"]}
            for item in scenario.get("falsification_triggers", [])
        )
    if triggers:
        for trigger in triggers:
            lines.append(
                f"- [{trigger.get('scenario', 'root')}] {trigger['metric']}：{trigger['threshold']}"
                f"；source_ids={trigger.get('source_ids', [])}；"
                f"review_action={trigger.get('review_action', 'review_assumption')}"
            )
    else:
        lines.append("- 未登记证伪阈值；研究完整性已降级。")
    review_dates = list(result.get("review_at", []))
    for scenario in result["scenarios"]:
        review_dates.extend(scenario.get("review_at", []))
    lines.append(f"- 复核日期：{', '.join(sorted(set(review_dates))) or '未登记'}")
    lines.extend(
        [
            "- 技术路线公布、测试、主网激活和实际采用必须分开记录。",
            "- 到期后按预注册口径评分，不得根据结果倒改原预测；修改须创建新假设版本。",
            "",
            "## 具体来源",
            "",
        ]
    )
    sources = result.get("sources", [])
    if sources:
        for source in sources:
            lines.append(
                f"- `{source.get('id')}`：{source.get('title')}；url={source.get('url') or '未登记'}；"
                f"published_at={source.get('published_at') or '未登记'}；"
                f"provenance={source.get('provenance') or '未登记'}"
            )
    else:
        lines.append("- 无已登记来源。")
    lines.extend(["", "## 警告", ""])
    warnings = result.get("warnings") or []
    lines.extend(f"- {warning}" for warning in warnings) if warnings else lines.append("- 无")
    lines.extend(
        [
            "",
            "## 数据与 PIT",
            "",
            "- 每个情景的 source_ids、供应定义、驱动输入和 provenance 已在上文及结构化 JSON 保留。",
            "- 无发布时间/修订 vintage 的业务期数据不得视为严格 PIT，也不得用于宣称历史校准。",
        ]
    )
    if isinstance(data_quality, Mapping) and data_quality:
        lines.append(
            f"- 实际只读快照：strict_pit_eligible={data_quality.get('strict_pit_eligible')}；"
            f"source_ids={data_quality.get('source_ids', [])}"
        )
        observations = data_quality.get("observations", {})
        if isinstance(observations, Mapping):
            for field, observation in sorted(observations.items()):
                if not isinstance(observation, Mapping):
                    continue
                lines.append(
                    f"- {field}：value={_number(observation.get('value'))}；"
                    f"data_at={observation.get('data_at', '不可用')}；"
                    f"source={observation.get('source', '不可用')}；"
                    f"age_days={observation.get('age_days', '不可用')}；"
                    f"stale={observation.get('stale')}；conflict={observation.get('conflict')}；"
                    f"pit_eligible={observation.get('pit_eligible')}"
                )
                if observation.get("conflicting_values"):
                    lines.append(
                        f"  - conflicting_values={observation['conflicting_values']}；"
                        f"conflicting_sources={observation.get('conflicting_sources', [])}；"
                        "禁止按来源或数值大小决胜。"
                    )
        if data_quality.get("degraded"):
            lines.append(f"- 数据降级：{data_quality['degraded']}")
        if data_quality.get("pit_warnings"):
            lines.append(f"- PIT 警告：{data_quality['pit_warnings']}")
    else:
        lines.append("- 本次未附加独立只读行情快照质量；市场数字仅来自已登记假设包。")
    lines.append("")
    return "\n".join(lines)
