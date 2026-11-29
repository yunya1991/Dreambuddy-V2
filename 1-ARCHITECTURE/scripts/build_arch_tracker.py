#!/usr/bin/env python3
"""架构看板数据生成器。

扫描仓库各真实数据源，采集架构看板所需的可量化指标，
做「声明值 vs 实测值」一致性校验，渲染 data.js 供看板消费。

设计原则：
  - 可量化数字一律从源扫描，不硬编码（杜绝 187K / 12源 这类过时值）
  - 主观判断（模块状态、漂移描述、成熟度评分）由人工维护模板，生成器只搬运
  - 生成器内置校验，源与声明不一致时标红并写入 validation_report.md
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
from datetime import datetime, timezone

# 仓库根：1-ARCHITECTURE/scripts/build_arch_tracker.py → 上三级
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _path(*parts: str) -> str:
    return os.path.join(REPO_ROOT, *parts)


# ── 采集函数 ────────────────────────────────────────────────────


def count_capabilities() -> int:
    """54 capability_manifest.yaml 的 capabilities 列表长度。"""
    import yaml

    with open(_path("54-L1架构能力聚合层", "capability_manifest.yaml")) as f:
        data = yaml.safe_load(f)
    return len(data.get("capabilities", []))


def count_frozen_contracts() -> int:
    """49 contracts/ 下的 schema 契约文件数（排除 examples/ 与 manifest）。"""
    import glob

    contracts_dir = _path("49-交易框架协议", "contracts")
    files = [
        f
        for f in glob.glob(os.path.join(contracts_dir, "*.json"))
        if "manifest" not in os.path.basename(f)
    ]
    return len(files)


def count_decisions() -> tuple[int, int]:
    """DECISIONS.md：解析「已确认（N）」「待确认（N）」标题数字。"""
    import re

    text = open(_path("1-ARCHITECTURE", "DECISIONS.md")).read()
    m_conf = re.search(r"已确认[（(](\d+)[）)]", text)
    m_pend = re.search(r"待确认[（(](\d+)[）)]", text)
    return (int(m_conf.group(1)) if m_conf else 0, int(m_pend.group(1)) if m_pend else 0)


def count_registry_sources() -> int:
    """42 registry.yaml 的 subsystems 数量。"""
    import yaml

    with open(_path("42-神经网络交易协调层", "registry.yaml")) as f:
        data = yaml.safe_load(f)
    return len(data.get("subsystems", []))


def get_bus_state() -> dict:
    """50 runtime/bus_state.json 的信号/拒绝数与生成时间。"""
    with open(_path("50-NN主矛盾评估器", "runtime", "bus_state.json")) as f:
        d = json.load(f)
    return {
        "signal_count": d.get("signal_count", len(d.get("signals", []))),
        "rejected_count": d.get("rejected_count", len(d.get("rejected", []))),
        "generated_at": d.get("generated_at"),
    }


def count_ml_trade_service_lines() -> int:
    """10 域 ml_trade_service.py 行数。"""
    with open(_path("10-经典指标系统", "ml_trade_service.py"), errors="replace") as f:
        return sum(1 for _ in f)


def count_wiki_pages() -> dict:
    """2-KNOWLEDGE/wiki 内容页：sources/entities/concepts/syntheses 下的 .md。"""
    by_dir = {}
    for sub in ("sources", "entities", "concepts", "syntheses"):
        d = _path("2-KNOWLEDGE", "wiki", sub)
        n = len([f for f in os.listdir(d) if f.endswith(".md")]) if os.path.isdir(d) else 0
        by_dir[sub] = n
    return {"total": sum(by_dir.values()), "by_dir": by_dir}


def _memory_db() -> sqlite3.Connection:
    return sqlite3.connect(_path("4-MEMORY", "data", "cognitive_memory.db"))


def count_memory_total() -> int:
    conn = _memory_db()
    try:
        return conn.execute("SELECT count(*) FROM memories").fetchone()[0]
    finally:
        conn.close()


def count_memory_quality_distribution() -> dict:
    conn = _memory_db()
    try:
        rows = conn.execute(
            "SELECT quality_level, count(*) FROM memories GROUP BY quality_level"
        ).fetchall()
    finally:
        conn.close()
    return dict(rows)


def get_emergence_metrics_info() -> dict:
    """48 emergence_metrics.jsonl 末条 ts + 停更天数（相对今天）。"""
    import glob

    files = sorted(glob.glob(_path("48-涌现架构", "metrics", "emergence_metrics.jsonl")))
    last_ts = None
    if files:
        with open(files[-1], errors="replace") as f:
            for line in f:
                line = line.strip()
                if line:
                    try:
                        last_ts = json.loads(line).get("ts")
                    except json.JSONDecodeError:
                        continue
    stale_days = 0
    if last_ts:
        ts = datetime.fromisoformat(last_ts)
        today = datetime.now(timezone.utc)
        stale_days = (today.date() - ts.date()).days
    return {"last_ts": last_ts, "stale_days": stale_days}


def _human_size(num_bytes: int) -> str:
    """字节数转人类可读（1024 进制，与 ls -lh 同口径）：500B / 174K / 93MB。"""
    if num_bytes < 1024:
        return f"{num_bytes}B"
    kb = num_bytes / 1024
    if kb < 1024:
        return f"{kb:.0f}K"
    return f"{kb / 1024:.0f}MB"


def get_e3_shadow_state() -> dict:
    """40 shadow_status.json：E3 shadow 最后生成时间 + 停更天数（本地实测）。"""
    path = _path("40-周期神经网络系统", "shadow_status.json")
    generated_at = None
    module = None
    if os.path.isfile(path):
        with open(path) as f:
            d = json.load(f)
        generated_at = d.get("generated_at")
        module = d.get("module")
    stale_days = 0
    last_date = None
    if generated_at:
        ts = datetime.fromisoformat(generated_at)
        today = datetime.now(timezone.utc)
        stale_days = (today.date() - ts.date()).days
        last_date = generated_at[5:10]  # MM-DD
    return {
        "generated_at": generated_at,
        "last_date": last_date,
        "stale_days": stale_days,
        "module": module,
    }


def get_decisions_jsonl_size() -> dict:
    """50 runtime/decisions.jsonl 文件大小（本地实测，bytes + 人类可读）。"""
    path = _path("50-NN主矛盾评估器", "runtime", "decisions.jsonl")
    size = os.path.getsize(path) if os.path.isfile(path) else 0
    return {"bytes": size, "human": _human_size(size)}


# ── 新架构（三层三链 + 域归档）开发进度采集 ──────────────────────
# 目标态来源：1-ARCHITECTURE/v2/SPEC-20261129-架构目录与域归档规范-v0.3.md
#   §7 全域名录（61 域）、§12 迁移路线 M0–M3、§15 文件级落地清单。
# 全部数字从文件系统实测，不硬编码；landing 推进后数字自动变化。

# 62 个域的目标归属：层唯一，链取主链；混合域（11/23/48）已按 primary_layer 归位。
# 60-Agent工具面为 2026-11-29 新增（cross/cross，面向 Agent 的指针域），61→62。
NEW_ARCH_DOMAIN_CATALOG = [
    # L0（13 个）
    {"domain_id": "2-KNOWLEDGE", "layer": "L0", "primary_chain": "cross", "mixed": False},
    {"domain_id": "4-MEMORY", "layer": "L0", "primary_chain": "training", "mixed": False},
    {"domain_id": "18-数据获取中心", "layer": "L0", "primary_chain": "trade", "mixed": False},
    {"domain_id": "19-数据访问层", "layer": "L0", "primary_chain": "trade", "mixed": False},
    {"domain_id": "20-数据清洗中心", "layer": "L0", "primary_chain": "trade", "mixed": False},
    {"domain_id": "21-特征工程中心", "layer": "L0", "primary_chain": "trade", "mixed": False},
    {"domain_id": "33-REA逆向解析工程", "layer": "L0", "primary_chain": "training", "mixed": False},
    {
        "domain_id": "35-广义认知系统协作模块",
        "layer": "L0",
        "primary_chain": "training",
        "mixed": False,
    },
    {"domain_id": "38-数据库管理系统", "layer": "L0", "primary_chain": "trade", "mixed": False},
    {"domain_id": "39-金融语义蒸馏系统", "layer": "L0", "primary_chain": "trade", "mixed": False},
    {"domain_id": "41-文件索引系统", "layer": "L0", "primary_chain": "cross", "mixed": False},
    {"domain_id": "45-评测系统", "layer": "L0", "primary_chain": "cross", "mixed": False},
    {"domain_id": "47-MCP管理系统", "layer": "L0", "primary_chain": "product", "mixed": False},
    # L1（23 个）
    {"domain_id": "7-产物中台", "layer": "L1", "primary_chain": "product", "mixed": False},
    {"domain_id": "8-FEISHU", "layer": "L1", "primary_chain": "product", "mixed": False},
    {"domain_id": "9-基本面分析", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "10-经典指标系统", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "12-三屏趋势系统", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "13-通用风控模块", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "14-V15经典马丁策略", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "15-监控告警系统", "layer": "L1", "primary_chain": "cross", "mixed": False},
    {"domain_id": "16-调控系统", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "17-v4-wave-strategy", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "22-执行引擎中心", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "26-策略管理模块", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "27-策略治理审批系统", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "28-策略信号触发模块", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "29-事件驱动策略系统", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "36-通信系统层", "layer": "L1", "primary_chain": "cross", "mixed": False},
    {"domain_id": "40-周期神经网络系统", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "42-神经网络交易协调层", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "43-战略承接推演层", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "49-交易框架协议", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "50-NN主矛盾评估器", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "51-OKX CLI 系统", "layer": "L1", "primary_chain": "trade", "mixed": False},
    {"domain_id": "54-L1架构能力聚合层", "layer": "L1", "primary_chain": "cross", "mixed": False},
    # L2（14 个）
    {"domain_id": "1-ARCHITECTURE", "layer": "L2", "primary_chain": "cross", "mixed": False},
    {"domain_id": "3-EVOLUTION", "layer": "L2", "primary_chain": "cross", "mixed": False},
    {"domain_id": "3.1-FRONTEND", "layer": "L2", "primary_chain": "product", "mixed": False},
    {"domain_id": "6-TRADING", "layer": "L2", "primary_chain": "product", "mixed": False},
    {"domain_id": "24-图结构上下文压缩", "layer": "L2", "primary_chain": "cross", "mixed": False},
    {"domain_id": "25-用户策略生成系统", "layer": "L2", "primary_chain": "trade", "mixed": False},
    {"domain_id": "30-真实环境交互系统", "layer": "L2", "primary_chain": "cross", "mixed": False},
    {"domain_id": "32-对抗性辩论Bot", "layer": "L2", "primary_chain": "training", "mixed": False},
    {
        "domain_id": "34-前端应用训练系统",
        "layer": "L2",
        "primary_chain": "training",
        "mixed": False,
    },
    {"domain_id": "46-DSH架构", "layer": "L2", "primary_chain": "product", "mixed": False},
    {"domain_id": "52-lobehub协议集成", "layer": "L2", "primary_chain": "product", "mixed": False},
    {"domain_id": "53-DSH插件模块", "layer": "L2", "primary_chain": "product", "mixed": False},
    {"domain_id": "56-L2架构能力聚合层", "layer": "L2", "primary_chain": "product", "mixed": False},
    {"domain_id": "57-Agent提示词工程", "layer": "L2", "primary_chain": "cross", "mixed": False},
    # 混合层（3 个，按 primary_layer 归位；mixed=True 标记）
    {"domain_id": "11-易经推理系统", "layer": "L1", "primary_chain": "trade", "mixed": True},
    {"domain_id": "23-四层闭环自进化", "layer": "L1", "primary_chain": "trade", "mixed": True},
    {"domain_id": "48-涌现架构", "layer": "L0", "primary_chain": "training", "mixed": True},
    # 横切（8 个，无层 → cross 层，链 cross）
    {"domain_id": "0-系统文档管理", "layer": "cross", "primary_chain": "cross", "mixed": False},
    {"domain_id": "2-GOVERNANCE", "layer": "cross", "primary_chain": "cross", "mixed": False},
    {
        "domain_id": "3-CHAIN-DEVELOPMENT",
        "layer": "cross",
        "primary_chain": "cross",
        "mixed": False,
    },
    {"domain_id": "5-BUSINESS", "layer": "cross", "primary_chain": "cross", "mixed": False},
    {"domain_id": "31-分布式计算部署", "layer": "cross", "primary_chain": "cross", "mixed": False},
    {"domain_id": "37-一键启动脚本", "layer": "cross", "primary_chain": "cross", "mixed": False},
    {
        "domain_id": "44-三端协作架构系统",
        "layer": "cross",
        "primary_chain": "cross",
        "mixed": False,
    },
    {"domain_id": "59-通用组件管理", "layer": "cross", "primary_chain": "cross", "mixed": False},
    {"domain_id": "60-Agent工具面", "layer": "cross", "primary_chain": "cross", "mixed": False},
]

# L1 产品链能力地图（用户 2026-11-29 澄清）
# ─────────────────────────────────────────────────────────────
# L1 产品链不等于「7-产物中台 + 8-FEISHU」两个域。前端平台 tab 与产品区在
# **无大模型 API** 下，靠「检索 + 本地小模型意图联想」即可确定性产出，均属 L1：
#   - L1 低级：规则/关键词检索直答（数据确定，不产生幻觉）
#   - L1 高级：本地小模型（embedding/KNN）做相关性联想推荐，仍属确定性事实
# 交易链的推理模型允许被调用，但属单独优化，禁止前端修改。
# L1 的跨域检索贯通 + 跨域联想聚合，也为 L2 大模型提供充足推理事实底座。
# 每项 probes 为落地探针（文件/目录存在即视为已实现），全部实测不硬编码。
L1_PRODUCT_CAPABILITY_MAP = [
    {
        "id": "L1P-01",
        "nav_label": "Agent 工作台",
        "href": "/dashboard/agent",
        "capability": "整站自然语言入口：规则意图识别路由到 L1 直答 / L2 交接",
        "data_source": "3.1-FRONTEND/scripts/l1_route_signal.py → /api/data/query",
        "owning_domain": "54-L1架构能力聚合层 + 34-前端应用训练系统",
        "l1_level": "low+high",
        "mechanism": "规则意图检索直答 + 本地小模型联想",
        "probes": [
            "3.1-FRONTEND/scripts/l1_route_signal.py",
            "3.1-FRONTEND/src/lib/l1-intent-registry.ts",
            "3.1-FRONTEND/src/app/dashboard/agent/page.tsx",
        ],
    },
    {
        "id": "L1P-02",
        "nav_label": "基本面",
        "href": "/dashboard/fundamental",
        "capability": "11 个基本面模块的指标/序列/分位/释义，确定性数据直答",
        "data_source": "3.1-FRONTEND/scripts/fundamental_snapshot.py → /api/fundamental/**",
        "owning_domain": "9-基本面分析 + 54-L1架构能力聚合层",
        "l1_level": "low",
        "mechanism": "检索 + 统计（无大模型）",
        "probes": [
            "3.1-FRONTEND/scripts/fundamental_snapshot.py",
            "3.1-FRONTEND/src/app/dashboard/fundamental/page.tsx",
            "3.1-FRONTEND/src/app/api/fundamental",
        ],
    },
    {
        "id": "L1P-03",
        "nav_label": "新闻",
        "href": "/dashboard/news",
        "capability": "新闻条目/情绪/主题聚合（金融语义蒸馏，非生成式）",
        "data_source": "3.1-FRONTEND/scripts/news_items.py → /api/news/items（39-金融语义蒸馏系统训练）",
        "owning_domain": "39-金融语义蒸馏系统 + 54-L1架构能力聚合层",
        "l1_level": "low+high",
        "mechanism": "检索 + 金融语义小模型分类",
        "probes": [
            "3.1-FRONTEND/scripts/news_items.py",
            "3.1-FRONTEND/src/app/dashboard/news/page.tsx",
            "39-金融语义蒸馏系统",
        ],
    },
    {
        "id": "L1P-04",
        "nav_label": "数据研究 · 技术图表",
        "href": "/dashboard/visual/research",
        "capability": "数据研究 + 技术图表（序列/统计/图表规格 T1–T4）",
        "data_source": "3.1-FRONTEND /api/data/query → 54 能力出口（T1–T4 chart_specs）",
        "owning_domain": "54-L1架构能力聚合层 + 19-数据访问层",
        "l1_level": "low",
        "mechanism": "检索 + 统计图表化",
        "probes": [
            "3.1-FRONTEND/src/app/dashboard/visual/research/page.tsx",
            "54-L1架构能力聚合层/capability_manifest.yaml",
        ],
    },
    {
        "id": "L1P-05",
        "nav_label": "今日热门资产",
        "href": "/dashboard/ranking",
        "capability": "热门资产排行（量价/资金/情绪统计排序）",
        "data_source": "3.1-FRONTEND /api/* → 19-数据访问层统计聚合",
        "owning_domain": "19-数据访问层 + 54-L1架构能力聚合层",
        "l1_level": "low",
        "mechanism": "统计排序（确定性事实）",
        "probes": [
            "3.1-FRONTEND/src/app/dashboard/ranking/page.tsx",
            "19-数据访问层",
        ],
    },
    {
        "id": "L1P-06",
        "nav_label": "策略构建",
        "href": "/dashboard/classic",
        "capability": "经典策略构建/参数配置（确定性规则，不含 LLM 推理）",
        "data_source": "3.1-FRONTEND /api/classic → 10-经典指标系统 / 14-V15经典马丁策略",
        "owning_domain": "10-经典指标系统 + 14-V15经典马丁策略",
        "l1_level": "low",
        "mechanism": "规则/指标计算",
        "probes": [
            "3.1-FRONTEND/src/app/dashboard/classic/page.tsx",
            "10-经典指标系统",
        ],
    },
    {
        "id": "L1P-07",
        "nav_label": "策略管理",
        "href": "/dashboard/governance",
        "capability": "策略治理/审批/生命周期（确定性流程，非大模型）",
        "data_source": "3.1-FRONTEND /api/governance → 26-策略管理模块 / 27-策略治理审批系统",
        "owning_domain": "26-策略管理模块 + 27-策略治理审批系统",
        "l1_level": "low",
        "mechanism": "规则/流程",
        "probes": [
            "3.1-FRONTEND/src/app/dashboard/governance/page.tsx",
            "26-策略管理模块",
        ],
    },
]

# L1 训练链能力地图（用户 2026-11-29 澄清）
# ─────────────────────────────────────────────────────────────
# 矩阵里 L1×training 无编号域（L1 域全归 trade/product/cross），但 L1 训练链
# 真实存在且是核心：除域级能力训练外，最核心是「跨域协同采集/汇总/聚合/过滤」。
# 这些能力以「训练能力」单列，探针实测落地状态（V3 校准为里程碑、暂未落地）。
L1_TRAINING_CAPABILITY_MAP = [
    {
        "id": "L1T-01",
        "label": "域级能力训练（基础）",
        "capability": "54 方法库的域级统计/结构方法训练底座",
        "mechanism": "统计方法库",
        "owner": "54-L1架构能力聚合层",
        "probes": ["54-L1架构能力聚合层/l1agg/methods"],
    },
    {
        "id": "L1T-02",
        "label": "跨域检索贯通（V1）",
        "capability": "cap54/sem39/score9/rel23 四域统一召回，零 token",
        "mechanism": "检索",
        "owner": "54 cross_domain",
        "probes": ["54-L1架构能力聚合层/l1agg/cross_domain/backends_l1.py"],
    },
    {
        "id": "L1T-03",
        "label": "联想聚合（V2）",
        "capability": "共现+余弦+图距离三信号加权，本地小模型相关性推荐",
        "mechanism": "相关性联想",
        "owner": "54 cross_domain",
        "probes": ["54-L1架构能力聚合层/l1agg/cross_domain/linkage.py"],
    },
    {
        "id": "L1T-04",
        "label": "关联过滤（阈值/min_n）",
        "capability": "过滤关联性不高项，对齐关联规则 min_support 与 54 质量门禁",
        "mechanism": "阈值过滤",
        "owner": "54 cross_domain",
        "probes": ["54-L1架构能力聚合层/l1agg/cross_domain/linkage.py"],
    },
    {
        "id": "L1T-05",
        "label": "聚合工作流（G3）",
        "capability": "采集→汇总→聚合→过滤 机械化，run_hash 幂等",
        "mechanism": "工作流",
        "owner": "54 cross_domain",
        "probes": ["54-L1架构能力聚合层/l1agg/cross_domain/workflow.py"],
    },
    {
        "id": "L1T-06",
        "label": "意图联想训练",
        "capability": "意图扩展/联想推荐（规则 + jieba 共现）",
        "mechanism": "意图训练",
        "owner": "34-前端应用训练系统",
        "probes": ["34-前端应用训练系统/scripts/intent_expansion_proposer.py"],
    },
    {
        "id": "L1T-07",
        "label": "语义嵌入训练",
        "capability": "bge-base-zh 嵌入，供语义相似信号",
        "mechanism": "小模型嵌入",
        "owner": "41-文件索引系统",
        "probes": ["41-文件索引系统/scripts/embed_server.py"],
    },
    {
        "id": "L1T-08",
        "label": "小模型校准 V3（LTR）",
        "capability": "采纳/否定反馈→LTR 重训→影子对比（里程碑，待落地）",
        "mechanism": "LTR 校准",
        "owner": "54 cross_domain",
        "probes": ["54-L1架构能力聚合层/l1agg/cross_domain/calibrate.py"],
    },
]

# L1 横切（cross）能力地图（用户 2026-11-29 补齐要求）
# ─────────────────────────────────────────────────────────────
# L1×横切 是产品链/训练链/交易链共用的基础设施，不属单一链：
# 跨域检索、统一能力信封与质量门禁、意图注册表双端一致、只读 DAL、前端与 L1 同源。
L1_CROSS_CAPABILITY_MAP = [
    {
        "id": "L1X-01",
        "label": "跨域统一检索贯通",
        "capability": "cap54/sem39/score9/rel23 + 文件/知识/记忆 统一召回，服务所有链",
        "mechanism": "检索贯通",
        "owner": "54 cross_domain + dreambuddy_l0/search",
        "probes": [
            "54-L1架构能力聚合层/l1agg/cross_domain/backends_l1.py",
            "dreambuddy_l0/search/unified.py",
        ],
    },
    {
        "id": "L1X-02",
        "label": "统一能力信封 + 质量门禁",
        "capability": "CapabilityResult/UnifiedEnvelope + quality{status,sample_n,is_stale} FAIL-OPEN",
        "mechanism": "契约/质量",
        "owner": "54-L1架构能力聚合层",
        "probes": [
            "54-L1架构能力聚合层/l1agg/capabilities/envelope.py",
            "54-L1架构能力聚合层/l1agg/cross_domain/envelope.py",
        ],
    },
    {
        "id": "L1X-03",
        "label": "意图注册表双端一致",
        "capability": "TS l1-intent-registry 与 Python _FALLBACK_PATTERNS 同一意图口径",
        "mechanism": "意图契约",
        "owner": "3.1-FRONTEND",
        "probes": [
            "3.1-FRONTEND/src/lib/l1-intent-registry.ts",
            "3.1-FRONTEND/scripts/l1_route_signal.py",
        ],
    },
    {
        "id": "L1X-04",
        "label": "只读 DAL / 不写生产表",
        "capability": "所有过去/统计能力经只读 query_*，写入只属 18/19 采集回填",
        "mechanism": "只读契约",
        "owner": "19-数据访问层 + 54",
        "probes": [
            "19-数据访问层",
            "54-L1架构能力聚合层/l1agg/cross_domain/workflow.py",
        ],
    },
    {
        "id": "L1X-05",
        "label": "前端与 L1 同源",
        "capability": "基本面/序列等指标前端与 L1 直答共用同一 Aggregator",
        "mechanism": "同源口径",
        "owner": "3.1-FRONTEND + 54",
        "probes": [
            "3.1-FRONTEND/scripts/fundamental_snapshot.py",
            "54-L1架构能力聚合层/l1agg/series_catalog.py",
        ],
    },
    {
        "id": "L1X-06",
        "label": "JEV 决策门禁（L1 优先）",
        "capability": "即便 L2 开启，L1 可解的问题先过门禁走 L1；60 统一入口引用 34",
        "mechanism": "决策门禁",
        "owner": "60-Agent工具面 → 34-前端应用训练系统",
        "probes": [
            "60-Agent工具面/gate.py",
            "34-前端应用训练系统/core/jev_gate.py",
        ],
    },
    {
        "id": "L1X-07",
        "label": "LLM Wiki 工具卡",
        "capability": "大模型快速调用系统知识/能力的工具入口；60 登记工具卡，本体在 2-KNOWLEDGE",
        "mechanism": "知识工具",
        "owner": "60-Agent工具面 → 2-KNOWLEDGE",
        "probes": [
            "60-Agent工具面/registry/agent_tools.yaml",
            "2-KNOWLEDGE/9-RAG-INFRA/evolution/wiki_compiler.py",
        ],
    },
]

# 首批 8 个域 AGENTS.md（SPEC §8.2 / D5）
_NEW_ARCH_DOMAIN_AGENTS = [
    "34-前端应用训练系统/AGENTS.md",
    "45-评测系统/AGENTS.md",
    "48-涌现架构/AGENTS.md",
    "49-交易框架协议/AGENTS.md",
    "54-L1架构能力聚合层/AGENTS.md",
    "56-L2架构能力聚合层/AGENTS.md",
    "3.1-FRONTEND/AGENTS.md",
    "1-ARCHITECTURE/v2/AGENTS.md",
]

# 12 个存量 contracts/ 目录（SPEC §10.2），需在 contract_manifest 登记
_NEW_ARCH_CONTRACT_DIRS = [
    "49-交易框架协议/contracts",
    "54-L1架构能力聚合层/contracts",
    "56-L2架构能力聚合层/contracts",
    "45-评测系统/contracts",
    "32-对抗性辩论Bot/contracts",
    "57-Agent提示词工程/contracts",
    "59-通用组件管理/contracts",
    "9-基本面分析/skills/contracts",
    "10-经典指标系统/skills/contracts",
    "3.1-FRONTEND/src/lib/contracts",
    "7-产物中台/docs/superpowers/contracts",
    ".trae/skills/dreamos-dev/contracts",
]

# 新架构运行体代码资产（被三层三链治理的实际代码）
_NEW_ARCH_CODE_ASSETS = [
    ("dreamos", "1-ARCHITECTURE/dreamos"),
    ("dream-harness-bridge", "1-ARCHITECTURE/dream-harness-bridge"),
    ("dreamos-nodes", "1-ARCHITECTURE/dreamos-nodes"),
    ("dreamos-tests", "1-ARCHITECTURE/dreamos-tests"),
    ("registry", "1-ARCHITECTURE/registry"),
    ("scripts", "1-ARCHITECTURE/scripts"),
]


def _exists(rel: str) -> bool:
    return os.path.exists(_path(rel))


def _file_contains(rel: str, needle: str) -> bool:
    p = _path(rel)
    if not os.path.isfile(p):
        return False
    try:
        with open(p, errors="replace") as f:
            return needle in f.read()
    except OSError:
        return False


def _count_py_dir(rel: str) -> tuple[int, int, int]:
    """统计某目录下 .py：(文件数, 行数, test_ 前缀测试文件数)，排除 __pycache__。"""
    import glob

    files = [
        f for f in glob.glob(_path(rel, "**", "*.py"), recursive=True) if "__pycache__" not in f
    ]
    lines = 0
    for f in files:
        try:
            with open(f, errors="replace") as fh:
                lines += sum(1 for _ in fh)
        except OSError:
            pass
    tests = sum(1 for f in files if os.path.basename(f).startswith("test_"))
    return len(files), lines, tests


def _phase_item(id_: str, label: str, path: str, landed: bool, detail: str = "") -> dict:
    it = {"id": id_, "label": label, "path": path, "landed": bool(landed)}
    if detail:
        it["detail"] = detail
    return it


def collect_new_arch_domain_yaml() -> dict:
    """62 域 domain.yaml 覆盖：已声明数 / 总数 / 缺失域列表。"""
    covered_ids, missing = [], []
    for d in NEW_ARCH_DOMAIN_CATALOG:
        rel = os.path.join(d["domain_id"], "domain.yaml")
        (covered_ids if _exists(rel) else missing).append(d["domain_id"])
    return {
        "covered": len(covered_ids),
        "total": len(NEW_ARCH_DOMAIN_CATALOG),
        "missing": missing,
        "missing_count": len(missing),
        "covered_ids": covered_ids,
    }


def collect_new_arch_contracts() -> dict:
    """12 个存量 contracts/ 在 contract_manifest 的登记情况。"""
    manifest_rel = "1-ARCHITECTURE/v2/contracts/contract_manifest.yaml"
    manifest_exists = _exists(manifest_rel)
    registered = 0
    if manifest_exists:
        try:
            import yaml

            with open(_path(manifest_rel)) as f:
                data = yaml.safe_load(f) or {}
            entries = data.get("contracts") or data.get("entries") or []
            registered = min(len(entries), 12)
        except Exception:
            registered = 0
    dirs_exist = sum(1 for d in _NEW_ARCH_CONTRACT_DIRS if _exists(d))
    return {
        "registered": registered,
        "total": 12,
        "manifest_exists": manifest_exists,
        "dirs_exist": dirs_exist,
    }


def collect_new_arch_agents() -> dict:
    """根 AGENTS.md + 8 域 AGENTS.md + 全仓 llms.txt 数量。"""
    root = _exists("AGENTS.md")
    domain_done = sum(1 for p in _NEW_ARCH_DOMAIN_AGENTS if _exists(p))
    import glob

    llms = len(glob.glob(_path("**", "llms.txt"), recursive=True))
    return {
        "root_agents": root,
        "domain_done": domain_done,
        "domain_total": len(_NEW_ARCH_DOMAIN_AGENTS),
        "llms_txt": llms,
    }


def collect_new_arch_code_assets() -> list:
    """新架构运行体代码资产：每项 文件数/行数/测试数。"""
    out = []
    for name, rel in _NEW_ARCH_CODE_ASSETS:
        files, lines, tests = _count_py_dir(rel)
        out.append({"name": name, "path": rel, "files": files, "lines": lines, "tests": tests})
    return out


def collect_new_arch_layer_chain_matrix() -> dict:
    """层（L0/L1/L2/cross）× 链（trade/product/training/cross）矩阵，
    每格含目标域名列表 + 已落地（有 domain.yaml）数。"""
    covered = set(collect_new_arch_domain_yaml()["covered_ids"])
    layers = ["L0", "L1", "L2", "cross"]
    chains = ["trade", "product", "training", "cross"]
    mx = {L: {c: {"domains": [], "landed": 0} for c in chains} for L in layers}
    for d in NEW_ARCH_DOMAIN_CATALOG:
        cell = mx[d["layer"]][d["primary_chain"]]
        cell["domains"].append(d["domain_id"])
        if d["domain_id"] in covered:
            cell["landed"] += 1
    return mx


def collect_new_arch_l1_product_map() -> dict:
    """L1 产品链能力地图：7 个前端入口的落地状态（探针全存在 → landed）。

    纠正旧看板「L1 产品链只有 7-产物中台 / 8-FEISHU」的不完整口径：
    这两域仅承载产物/通知，真正的 L1 产品能力由前端 tab + 产品区提供。
    """
    items = []
    landed = 0
    for m in L1_PRODUCT_CAPABILITY_MAP:
        probes = m["probes"]
        ok = sum(1 for p in probes if _exists(p))
        is_landed = bool(probes) and ok == len(probes)
        if is_landed:
            landed += 1
        items.append(
            {
                "id": m["id"],
                "nav_label": m["nav_label"],
                "href": m["href"],
                "capability": m["capability"],
                "data_source": m["data_source"],
                "owning_domain": m["owning_domain"],
                "l1_level": m["l1_level"],
                "mechanism": m["mechanism"],
                "probes_ok": ok,
                "probes_total": len(probes),
                "landed": is_landed,
            }
        )
    return {
        "total": len(L1_PRODUCT_CAPABILITY_MAP),
        "landed": landed,
        "items": items,
        "supporting_domains": ["7-产物中台", "8-FEISHU"],
        "note": (
            "L1 产品链 = 前端平台 tab（基本面/新闻/数据研究·技术图表/今日热门资产）"
            "+ 产品区（策略构建/策略管理），无大模型 API 下靠检索 + 本地小模型意图联想产出；"
            "7-产物中台 / 8-FEISHU 仅承载产物与通知，不等于 L1 产品能力全集。"
        ),
    }


def collect_new_arch_l1_training_map() -> dict:
    """L1 训练链能力地图：域级训练 + 跨域协同采集/聚合/过滤/工作流（探针实测）。"""
    items = []
    landed = 0
    for m in L1_TRAINING_CAPABILITY_MAP:
        probes = m["probes"]
        ok = sum(1 for p in probes if _exists(p))
        is_landed = bool(probes) and ok == len(probes)
        if is_landed:
            landed += 1
        items.append(
            {
                "id": m["id"],
                "label": m["label"],
                "capability": m["capability"],
                "mechanism": m["mechanism"],
                "owner": m["owner"],
                "probes_ok": ok,
                "probes_total": len(probes),
                "landed": is_landed,
            }
        )
    return {
        "total": len(L1_TRAINING_CAPABILITY_MAP),
        "landed": landed,
        "items": items,
        "note": (
            "L1 训练链除域级能力训练外，核心是跨域协同能力的采集、汇总、聚合、过滤；"
            "小模型校准（LTR）为下一里程碑，尚未落地。"
        ),
    }


def collect_new_arch_l1_cross_map() -> dict:
    """L1 横切能力地图：三条链共用的基础设施（探针实测）。"""
    items = []
    landed = 0
    for m in L1_CROSS_CAPABILITY_MAP:
        probes = m["probes"]
        ok = sum(1 for p in probes if _exists(p))
        is_landed = bool(probes) and ok == len(probes)
        if is_landed:
            landed += 1
        items.append(
            {
                "id": m["id"],
                "label": m["label"],
                "capability": m["capability"],
                "mechanism": m["mechanism"],
                "owner": m["owner"],
                "probes_ok": ok,
                "probes_total": len(probes),
                "landed": is_landed,
            }
        )
    return {
        "total": len(L1_CROSS_CAPABILITY_MAP),
        "landed": landed,
        "items": items,
        "note": (
            "L1 横切是产品链/训练链/交易链共用的基础设施：跨域检索、统一信封与质量门禁、"
            "意图注册表双端一致、只读 DAL、前端与 L1 同源。"
        ),
    }


def collect_new_arch_rust_pilot() -> dict:
    """Rust 化试点跟踪（SPEC-20261129-RUST-热点评估与试点 v0.1）。规划态，未改生产码。"""
    return {
        "decision_id": "D-13",
        "status": "planned",
        "spec": "1-ARCHITECTURE/v2/SPEC-20261129-RUST-热点评估与试点-v0.1.md",
        "strategy": "Python 大脑 + Rust 肌肉 + 语言无关契约（不整体重写）",
        "pilot": {
            "domain": "54-L1架构能力聚合层",
            "name": "MERS 滚动/统计数值核",
            "method": "PyO3",
            "scope": ["rolling", "rolling_volatility", "rolling_correlation(M04)"],
            "target": "滚动类 P95 耗时 ↓≥10×，shadow 逐值一致(≤1e-9)，可回退",
        },
        "baseline": {
            "n": 100000,
            "env": "macOS 单线程，合成随机游走，3 次最优",
            "golden_tests": 1521,
            "kernels": [
                {"func": "forward_returns", "complexity": "O(n)", "ms": 5.7},
                {"func": "rolling", "complexity": "O(n·w)", "ms": 89.0},
                {"func": "rolling_volatility", "complexity": "O(n·w)", "ms": 184.8},
            ],
        },
        "preconditions": {
            "gates": ["G-LANG"],
            "contract": "JSON Schema + Arrow IPC；禁 dataclass/pickle 作跨进程契约",
            "pyo3": "仅进程内 + 值语义，禁止跨语言可变引用",
            "golden": "双实现共享同一组 golden；测试覆盖率低的模块禁止先迁",
            "toolchain": "云端 43.160.201.117 需 rustup/cargo + maturin",
        },
        "roadmap": [
            {"phase": "S0", "action": "锁语言无关契约 + G-LANG 门禁", "done": False},
            {"phase": "S1", "action": "保持 Python，证明骨架与埋点", "done": False},
            {"phase": "S2", "action": "54 MERS 滚动核 PyO3 试点 + shadow", "done": False},
            {
                "phase": "S3",
                "action": "迁移纪律(oracle 不可编辑/先翻译后重构)；评估扩 23/41",
                "done": False,
            },
        ],
    }


def _check_3plus3_backfill() -> bool:
    """M1-1：3+3 映射升至 v1.5 且 54/56/57/59 域行已回填。"""
    rel = "1-ARCHITECTURE/3+3架构模块映射.md"
    if not _exists(rel):
        return False
    text = open(_path(rel), errors="replace").read()
    if "v1.5" not in text:
        return False
    import re

    rows = set(re.findall(r"^\|\s*(54|56|57|59)-", text, re.MULTILINE))
    return rows == {"54", "56", "57", "59"}


def collect_new_arch_phases() -> dict:
    """M0–M3 各阶段文件级落地清单（SPEC §15），每项实测 landed。"""
    dy = collect_new_arch_domain_yaml()
    ct = collect_new_arch_contracts()

    # M0 · 只增不改（11 项）
    m0 = [
        _phase_item(
            "M0-1",
            "catalog/domain_catalog.yaml 种子",
            "1-ARCHITECTURE/catalog/domain_catalog.yaml",
            _exists("1-ARCHITECTURE/catalog/domain_catalog.yaml"),
        ),
        _phase_item(
            "M0-2",
            "registry/scripts/validate_catalog.py（V1–V12）",
            "1-ARCHITECTURE/registry/scripts/validate_catalog.py",
            _exists("1-ARCHITECTURE/registry/scripts/validate_catalog.py"),
        ),
        _phase_item(
            "M0-3",
            "registry/scripts/generate_views.py",
            "1-ARCHITECTURE/registry/scripts/generate_views.py",
            _exists("1-ARCHITECTURE/registry/scripts/generate_views.py"),
        ),
        _phase_item(
            "M0-4",
            "catalog/layer_chain_matrix.md（生成视图）",
            "1-ARCHITECTURE/catalog/layer_chain_matrix.md",
            _exists("1-ARCHITECTURE/catalog/layer_chain_matrix.md"),
        ),
        _phase_item(
            "M0-5",
            "catalog/domain_index.md（生成视图）",
            "1-ARCHITECTURE/catalog/domain_index.md",
            _exists("1-ARCHITECTURE/catalog/domain_index.md"),
        ),
        _phase_item("M0-6", "根 AGENTS.md（≤120 行）", "AGENTS.md", _exists("AGENTS.md")),
        _phase_item(
            "M0-7",
            f"8 域 AGENTS.md（{sum(1 for p in _NEW_ARCH_DOMAIN_AGENTS if _exists(p))}/8）",
            "（34/45/48/49/54/56/3.1/v2）",
            all(_exists(p) for p in _NEW_ARCH_DOMAIN_AGENTS),
            detail=f"{sum(1 for p in _NEW_ARCH_DOMAIN_AGENTS if _exists(p))}/8",
        ),
        _phase_item(
            "M0-8",
            "v2/contracts/ 骨架 + contract_manifest.yaml",
            "1-ARCHITECTURE/v2/contracts",
            _exists("1-ARCHITECTURE/v2/contracts/contract_manifest.yaml"),
        ),
        _phase_item(
            "M0-9",
            "v2/evals/README.md + v2/walkthroughs/README.md",
            "1-ARCHITECTURE/v2/evals",
            _exists("1-ARCHITECTURE/v2/evals/README.md")
            and _exists("1-ARCHITECTURE/v2/walkthroughs/README.md"),
        ),
        _phase_item(
            "M0-10",
            "catalog 两份 schema（domain_manifest + domain_catalog）",
            "1-ARCHITECTURE/catalog",
            _exists("1-ARCHITECTURE/catalog/domain_manifest.schema.json")
            and _exists("1-ARCHITECTURE/catalog/domain_catalog.schema.json"),
        ),
        _phase_item(
            "M0-11",
            "v2/agent/{llms.txt, readers.md}",
            "1-ARCHITECTURE/v2/agent",
            _exists("1-ARCHITECTURE/v2/agent/llms.txt")
            and _exists("1-ARCHITECTURE/v2/agent/readers.md"),
        ),
    ]

    # M1 · 名录校准（7 项）
    catalog_exists = _exists("1-ARCHITECTURE/catalog/domain_catalog.yaml")
    m1 = [
        _phase_item(
            "M1-1",
            "3+3 映射升 v1.5 + 回填 54/56/57/59",
            "1-ARCHITECTURE/3+3架构模块映射.md",
            _check_3plus3_backfill(),
        ),
        _phase_item(
            "M1-2",
            "catalog ↔ module_registry 双向覆盖（V5）",
            "1-ARCHITECTURE/catalog/domain_catalog.yaml",
            catalog_exists,
        ),
        _phase_item(
            "M1-3",
            "drift-guard 新增 architecture_v2 模块",
            ".workbuddy/drift-guard.json",
            _file_contains(".workbuddy/drift-guard.json", "architecture_v2"),
        ),
        _phase_item(
            "M1-4",
            "SYSTEM_MAP.md 域段由 catalog 生成",
            "1-ARCHITECTURE/SYSTEM_ARCHITECTURE_OVERVIEW.md",
            catalog_exists,
        ),
        _phase_item(
            "M1-5",
            f"{dy['total']} 域 domain.yaml 声明（{dy['covered']}/{dy['total']}）",
            "NN-域名/domain.yaml",
            dy["covered"] == dy["total"],
            detail=f"{dy['covered']}/{dy['total']}",
        ),
        _phase_item(
            "M1-6",
            f"12 个 contracts/ 登记进 manifest（{ct['registered']}/{ct['total']}）",
            "1-ARCHITECTURE/v2/contracts/contract_manifest.yaml",
            ct["registered"] == ct["total"],
            detail=f"{ct['registered']}/{ct['total']}",
        ),
        _phase_item(
            "M1-7",
            "62 个项目技能填 skills 归属（V12）",
            "1-ARCHITECTURE/catalog/domain_catalog.yaml",
            catalog_exists,
        ),
    ]

    # M2 · 治理接入（4 项）
    m2 = [
        _phase_item(
            "M2-1",
            "INDEX/ARCHITECTURE_MAP/1-ARCHITECTURE README 登记 v2 + catalog",
            "0-系统文档管理/INDEX.md",
            _file_contains("1-ARCHITECTURE/README.md", "catalog")
            and _file_contains("0-系统文档管理/INDEX.md", "catalog"),
        ),
        _phase_item(
            "M2-2",
            "DOC_STANDARD.md 增 §2.2（跨层架构目录）",
            "0-系统文档管理/1-规范体系/DOC_STANDARD.md",
            _file_contains("0-系统文档管理/1-规范体系/DOC_STANDARD.md", "2.2"),
        ),
        _phase_item(
            "M2-3",
            "doc_coverage.py 识别 v2 / catalog",
            "0-系统文档管理/4-工具与自动化/doc_coverage.py",
            _file_contains("0-系统文档管理/4-工具与自动化/doc_coverage.py", "catalog")
            or _file_contains("0-系统文档管理/4-工具与自动化/doc_coverage.py", "v2"),
        ),
        _phase_item(
            "M2-4",
            "link_checker.py 覆盖新目录",
            "0-系统文档管理/4-工具与自动化/link_checker.py",
            _file_contains("0-系统文档管理/4-工具与自动化/link_checker.py", "catalog")
            or _file_contains("0-系统文档管理/4-工具与自动化/link_checker.py", "v2"),
        ),
    ]

    # M3 · 契约落盘（C-L0 / C-L0W / C-B）
    m3 = [
        _phase_item(
            "M3-1",
            "C-L0 / C-L0W / C-B 跨层契约 schema 落盘 + manifest",
            "1-ARCHITECTURE/v2/contracts",
            _exists("1-ARCHITECTURE/v2/contracts/c-l0")
            and _exists("1-ARCHITECTURE/v2/contracts/c-l0w")
            and _exists("1-ARCHITECTURE/v2/contracts/c-b"),
        ),
    ]

    def _wrap(label, items):
        return {
            "label": label,
            "items": items,
            "done": sum(1 for i in items if i["landed"]),
            "total": len(items),
        }

    return {
        "M0": _wrap("M0 · 只增不改", m0),
        "M1": _wrap("M1 · 名录校准", m1),
        "M2": _wrap("M2 · 治理接入", m2),
        "M3": _wrap("M3 · 契约落盘", m3),
    }


def collect_new_arch() -> dict:
    """聚合新架构开发进度全部实测指标。"""
    phases = collect_new_arch_phases()
    assets = collect_new_arch_code_assets()
    return {
        "phases": phases,
        "domain_yaml": collect_new_arch_domain_yaml(),
        "contracts": collect_new_arch_contracts(),
        "agents": collect_new_arch_agents(),
        "code_assets": assets,
        "layer_chain_matrix": collect_new_arch_layer_chain_matrix(),
        "l1_product": collect_new_arch_l1_product_map(),
        "l1_training": collect_new_arch_l1_training_map(),
        "l1_cross": collect_new_arch_l1_cross_map(),
        "rust_pilot": collect_new_arch_rust_pilot(),
        "totals": {
            "code_lines": sum(a["lines"] for a in assets),
            "code_tests": sum(a["tests"] for a in assets),
            "code_files": sum(a["files"] for a in assets),
        },
    }


def collect_metrics() -> dict:
    """聚合所有可量化指标。"""
    bus = get_bus_state()
    wiki = count_wiki_pages()
    emerg = get_emergence_metrics_info()
    e3 = get_e3_shadow_state()
    dec = get_decisions_jsonl_size()
    confirmed, pending = count_decisions()
    return {
        "capability_count": count_capabilities(),
        "frozen_contracts": count_frozen_contracts(),
        "decisions_confirmed": confirmed,
        "decisions_pending": pending,
        "registry_sources": count_registry_sources(),
        "signal_count": bus["signal_count"],
        "rejected_count": bus["rejected_count"],
        "bus_state_generated_at": bus["generated_at"],
        "ml_trade_service_lines": count_ml_trade_service_lines(),
        "wiki_pages": wiki["total"],
        "wiki_pages_by_dir": wiki["by_dir"],
        "memory_total": count_memory_total(),
        "memory_quality_dist": count_memory_quality_distribution(),
        "emergence_last_ts": emerg["last_ts"],
        "emergence_stale_days": emerg["stale_days"],
        "e3_shadow_generated_at": e3["generated_at"],
        "e3_shadow_last_date": e3["last_date"],
        "e3_shadow_stale_days": e3["stale_days"],
        "decisions_jsonl_bytes": dec["bytes"],
        "decisions_jsonl_size_human": dec["human"],
        "new_arch": collect_new_arch(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }


def validation_summary(validation: list[dict]) -> dict:
    """统计校验结果：ok / mismatch / total 计数。"""
    total = len(validation)
    mismatch = sum(1 for r in validation if r.get("status") == "mismatch")
    return {"total": total, "ok": total - mismatch, "mismatch": mismatch}


# ── 渲染 ────────────────────────────────────────────────────────

_PH_RE = re.compile(r"\{\{metric\.([\w.]+)\}\}")


def _replace_placeholders(obj, metrics: dict):
    """递归把 {{metric.a.b}} 替换为 metrics 嵌套值；未命中的占位符保留原样。"""
    if isinstance(obj, str):

        def _repl(m):
            val = metrics
            for part in m.group(1).split("."):
                if isinstance(val, dict) and part in val:
                    val = val[part]
                else:
                    return m.group(0)
            return str(val)

        return _PH_RE.sub(_repl, obj)
    if isinstance(obj, list):
        return [_replace_placeholders(x, metrics) for x in obj]
    if isinstance(obj, dict):
        return {
            _replace_placeholders(k, metrics): _replace_placeholders(v, metrics)
            for k, v in obj.items()
        }
    return obj


def render_data_js(metrics: dict, validation: list[dict], modules: list) -> str:
    """渲染 data.js：window.__ARCH_DATA__ = {...};"""
    modules = _replace_placeholders(modules, metrics)
    payload = {
        "meta": {
            "snapshot_date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
            "generated_at": metrics.get("generated_at"),
            "generator": "build_arch_tracker.py",
        },
        "metrics": metrics,
        "validation": validation,
        "validation_summary": validation_summary(validation),
        "modules": modules,
    }
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    return f"window.__ARCH_DATA__ = {body};\n"


def render_validation_report(validation: list[dict]) -> str:
    """渲染校验报告 markdown：mismatch 标 🔴，ok 标 ✅。"""
    s = validation_summary(validation)
    lines = [
        "# 架构看板数据一致性校验报告",
        "",
        f"生成时间：{datetime.now(timezone.utc).isoformat()}",
        "",
        f"**总计 {s['total']} 项 | ✅ 一致 {s['ok']} | 🔴 不一致 {s['mismatch']}**",
        "",
        "| 字段 | 声明值 | 实测值 | 状态 | 说明 |",
        "|---|---|---|---|---|",
    ]
    for r in validation:
        mark = "🔴 mismatch" if r["status"] == "mismatch" else "✅ ok"
        lines.append(f"| {r['field']} | {r['claimed']} | {r['actual']} | {mark} | {r['message']} |")
    return "\n".join(lines) + "\n"


# ── index.html 破缓存：给 data.js 引用打内容哈希版本号 ──────────────

_DATA_JS_TAG_RE = re.compile(r'(<script\s+src="data\.js)(\?v=[^"]*)?(")')


def stamp_index_html(html: str, version: str) -> str:
    """把 index.html 中 data.js 的 <script> 引用打上 ?v=<version>；幂等。"""
    return _DATA_JS_TAG_RE.sub(lambda m: f"{m.group(1)}?v={version}{m.group(3)}", html)


def _asset_tag_re(asset_rel: str):
    return re.compile(r'(<script\s+src="(?:\./)?' + re.escape(asset_rel) + r')(\?v=[^"]*)?(")')


def stamp_asset_html(html: str, asset_rel: str, version: str) -> str:
    """把 index.html 中任意本地 js 资产引用打上 ?v=<version>；幂等。

    各 js 资产的改动不影响 data.js 内容哈希，必须各自按文件内容哈希破缓存，
    否则浏览器一直用旧 JS、改动渲染不出来。
    """
    return _asset_tag_re(asset_rel).sub(lambda m: f"{m.group(1)}?v={version}{m.group(3)}", html)


def stamp_new_arch_html(html: str, version: str) -> str:
    """new_arch.js 破缓存（委托通用 stamp_asset_html）。"""
    return stamp_asset_html(html, "assets/new_arch.js", version)


def _stable_version(metrics: dict, validation: list, modules: list) -> str:
    """破缓存版本号：仅基于有意义的载荷（排除 generated_at 时间戳），
    源不变则版本不变 → index.html 无无意义 diff，浏览器缓存不误失效。"""
    payload = {
        "metrics": {k: v for k, v in metrics.items() if k != "generated_at"},
        "validation": validation,
        "modules": modules,
    }
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.md5(blob.encode("utf-8")).hexdigest()[:8]


# ── 声明基线（看板当前展示的可量化值，用于检出展示与源的漂移）──────────
# 看板可量化数字已通过 templates/modules.json 占位符从源实时渲染；
# 此表记录「当前应展示的快照值」，源变化但本表未同步时校验标红，提示更新。
DEFAULT_CLAIMED = {
    "decisions_confirmed": 11,
    "decisions_pending": 18,
    "capability_count": 94,
    "frozen_contracts": 6,
    "registry_sources": 10,  # 42 registry.yaml 实测 subsystems 数
    "signal_count": 17,
    "rejected_count": 0,
    "ml_trade_service_lines": 232826,  # 10 域 ml_trade_service.py 实测行数
    "wiki_pages": 16,  # 2-KNOWLEDGE/wiki 实测（测试素材页清理后 22→16）
    "memory_total": 317777,  # 会随时间增长，容差内视为 ok
    "emergence_stale_days": 17,
}

# 正常波动字段的容差：差值 ≤ tol 视为 ok（避免记忆增长等永远标红）
TOLERANCE = {"memory_total": 200, "emergence_stale_days": 2}


def validate(metrics: dict, claimed: dict) -> list[dict]:
    """对比声明值与实测值，返回校验项列表（容差内视为 ok）。"""
    results = []
    for field, actual in metrics.items():
        if field not in claimed:
            continue
        c = claimed[field]
        tol = TOLERANCE.get(field, 0)
        try:
            ok = (
                abs(c - actual) <= tol
                if isinstance(c, (int, float)) and isinstance(actual, (int, float))
                else c == actual
            )
        except TypeError:
            ok = c == actual
        results.append(
            {
                "field": field,
                "claimed": c,
                "actual": actual,
                "status": "ok" if ok else "mismatch",
                "message": "" if ok else f"声明 {c!r} ≠ 实测 {actual!r}",
            }
        )
    return results


# ── 模板加载与产物输出 ────────────────────────────────────────────

TRACKER_DIR = os.path.join(REPO_ROOT, "artifacts", "architecture-tracker")


def load_modules_template() -> list:
    """加载人工维护的模块模板（templates/modules.json），不存在返回空表。"""
    path = os.path.join(TRACKER_DIR, "templates", "modules.json")
    if not os.path.isfile(path):
        return []
    with open(path) as f:
        return json.load(f)


def build(claimed: dict | None = None) -> dict:
    """采集 → 校验 → 渲染，返回可写盘的产物。"""
    metrics = collect_metrics()
    validation = validate(metrics, claimed if claimed is not None else DEFAULT_CLAIMED)
    modules = load_modules_template()
    return {
        "metrics": metrics,
        "validation": validation,
        "data_js": render_data_js(metrics, validation, modules),
        "validation_report": render_validation_report(validation),
        "version": _stable_version(metrics, validation, modules),
    }


def main() -> None:
    result = build()
    os.makedirs(TRACKER_DIR, exist_ok=True)
    data_js_path = os.path.join(TRACKER_DIR, "data.js")
    with open(data_js_path, "w") as f:
        f.write(result["data_js"])
    with open(os.path.join(TRACKER_DIR, "validation_report.md"), "w") as f:
        f.write(result["validation_report"])
    # 破缓存：按 data.js 内容哈希更新 index.html 里 data.js 的 ?v= 版本号
    index_path = os.path.join(TRACKER_DIR, "index.html")
    if os.path.isfile(index_path):
        version = result["version"]
        with open(index_path) as f:
            html = f.read()
        stamped = stamp_index_html(html, version)
        # 各本地 js 资产按文件内容哈希破缓存（其改动不改 data.js 哈希）
        for asset_rel in (
            "assets/new_arch.js",
            "assets/interactions.js",
            "assets/charts.js",
            "assets/validation.js",
        ):
            ap = os.path.join(TRACKER_DIR, asset_rel)
            if os.path.isfile(ap):
                with open(ap, "rb") as f:
                    av = hashlib.md5(f.read()).hexdigest()[:8]
                stamped = stamp_asset_html(stamped, asset_rel, av)
        if stamped != html:
            with open(index_path, "w") as f:
                f.write(stamped)
    s = validation_summary(result["validation"])
    print(
        f"[build_arch_tracker] 已生成 data.js + validation_report.md "
        f"| 共 {s['total']} 项 ✅ {s['ok']} 🔴 {s['mismatch']}"
    )


if __name__ == "__main__":
    main()
