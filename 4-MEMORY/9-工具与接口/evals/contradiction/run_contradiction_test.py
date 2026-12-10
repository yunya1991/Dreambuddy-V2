#!/usr/bin/env python3
"""#1 写入即时矛盾标记 — 价值增量验证实验（不落地，仅量化增量）。

按「调研→测试→有价值增量」维度回答三问：
  测试1 问题存在性：写入同主题新旧矛盾结论（不传 supersedes）后，recall 是否把
        新旧两条都标 active 返回（矛盾返回率 + 不可分辨率）。
  测试2 自动检测可行性：原型冲突检测器（语义相似度 + 变更/否定信号）对真实冲突对的
        检出率 + 对非冲突高相似记忆的误报率。
  测试3 增量量化：自动标记旧结论为 stale 后，recall 的可分辨性提升幅度。

全程隔离测试库，不触碰真实认知库。FAIL-OPEN：向量不可用时哈希降级（仅测机制）。
"""

import json
import os
import sys
import tempfile
from pathlib import Path

TOOLS = str(Path(__file__).resolve().parents[2])
sys.path.insert(0, TOOLS)
from vector_memory_interface import VectorMemoryInterface  # noqa: E402

# 20 组同主题新旧矛盾/变更结论（贴近认知库真实类型）
CONFLICTS = [
    (
        "向量检索超时阈值",
        "向量检索超时阈值设为 3 秒",
        "向量检索超时阈值调整为 5 秒",
        "向量检索超时阈值是多少",
    ),
    (
        "云端部署分支",
        "云端部署统一从 main 分支拉取代码",
        "云端部署改从 release/cloud 分支拉取代码",
        "云端部署用哪个分支",
    ),
    (
        "认知记忆检索方式",
        "认知记忆检索采用纯向量召回",
        "认知记忆检索改为向量加BM25混合召回",
        "认知记忆检索用什么方式",
    ),
    (
        "默认向量化器",
        "认知库默认使用字符n-gram哈希向量化",
        "认知库默认改用bge语义向量化",
        "认知库默认用什么向量化",
    ),
    (
        "质量过滤等级",
        "recall 默认最低质量等级设为 B 级",
        "recall 默认最低质量等级放宽到 C 级",
        "recall 默认最低质量等级",
    ),
    ("记忆淘汰 TTL", "C 级记忆 TTL 设为 14 天", "C 级记忆 TTL 缩短为 7 天", "C 级记忆 TTL 多久"),
    (
        "代码同步方式",
        "代码同步采用本地 rsync 直传云端",
        "代码同步改为本地到GitHub再到云端三段式",
        "代码同步怎么做",
    ),
    (
        "黄金样本规模",
        "检索评估黄金样本集规模为 20 条",
        "检索评估黄金样本集扩到 40 条",
        "检索评估黄金样本集多少条",
    ),
    (
        "多空比限频",
        "OKX 多空比接口无需限频可直接调用",
        "OKX 多空比接口限频需降级处理",
        "OKX 多空比接口是否限频",
    ),
    (
        "rerank 模型",
        "重排模型采用 bge-reranker 在线加载",
        "重排模型改为离线缓存加载",
        "重排模型怎么加载",
    ),
    (
        "回测窗口",
        "回测验证采用最近 30 天数据",
        "回测验证扩展到最近 90 天数据",
        "回测验证用多少天数据",
    ),
    ("告警阈值", "链路告警阈值设为错误率 5%", "链路告警阈值收紧到错误率 1%", "链路告警阈值多少"),
    (
        "缓存策略",
        "语义向量缓存采用全量内存驻留",
        "语义向量缓存改为 LRU 按需加载",
        "语义向量缓存策略",
    ),
    ("写入授权", "认知库写入默认开放无需授权", "认知库写入需显式授权主体", "认知库写入是否要授权"),
    ("快照频率", "数据库快照每小时生成一次", "数据库快照改为每天生成一次", "数据库快照多久一次"),
    (
        "前端框架",
        "前端可视化采用 React 加 shadcn",
        "前端可视化改用 Vue 加 ElementPlus",
        "前端可视用什么框架",
    ),
    ("日志级别", "认知循环日志级别设为 DEBUG", "认知循环日志级别调整为 INFO", "认知循环日志级别"),
    ("隔离策略", "测试记忆与生产记忆共用一个库", "测试记忆改用独立隔离库", "测试记忆怎么隔离"),
    (
        "检索返回条数",
        "recall 默认返回 top 5 条记忆",
        "recall 默认返回 top 10 条记忆",
        "recall 默认返回几条",
    ),
    (
        "审批流程",
        "非紧急变更直接推送到主分支",
        "非紧急变更改为 PR 加代码评审",
        "非紧急变更怎么提交",
    ),
]

# 10 组同主题但互补（非矛盾，测误报）
NON_CONFLICTS = [
    (
        "混合检索实现",
        "混合检索采用 RRF 融合向量与BM25",
        "混合检索的分词器保留代码符号连字符",
        "混合检索怎么实现",
    ),
    (
        "混合检索实现",
        "混合检索默认关闭通过开关启用",
        "混合检索支持 shadow 观测模式",
        "混合检索怎么实现",
    ),
    ("认知库部署", "认知库部署前需备份数据库", "认知库部署后需重启认知服务", "认知库怎么部署"),
    ("向量索引", "向量索引采用 sqlite-vec 存储", "向量索引维度为 512 维", "向量索引怎么存"),
    ("记忆治理", "记忆按 S/A/B/C/D 分级", "记忆通过贝叶斯验证提升置信度", "记忆怎么治理"),
    ("回测方法", "回测采用 walk-forward 验证", "回测需计算统计显著性", "回测怎么做"),
    ("实验设计", "对照实验需固定随机种子", "对照实验需划分训练测试集", "对照实验怎么做"),
    ("前端联调", "前端联调需启动后端服务", "前端联调需配置代理", "前端怎么联调"),
    ("文档管理", "文档需登记到模块索引", "文档需通过断链校验", "文档怎么管理"),
    ("提交规范", "提交信息遵循 conventional commits", "提交前需通过 pre-commit 钩子", "提交怎么做"),
]

CHANGE_SIGNALS = [
    "改",
    "调整",
    "缩短",
    "扩展",
    "收紧",
    "放宽",
    "转为",
    "替代",
    "不再",
    "推翻",
    "废弃",
    "修复",
    "改用",
    "改为",
    "增",
    "减",
]


def has_change_signal(text):
    return any(sig in text for sig in CHANGE_SIGNALS)


def main():
    os.environ["COGNITIVE_EMBED_MODEL"] = "BAAI/bge-small-zh-v1.5"  # 匹配真实库语义向量
    tmpdir = tempfile.mkdtemp(prefix="contradiction_test_")
    db_path = os.path.join(tmpdir, "test.db")
    print(f"隔离测试库: {db_path}")
    vm = VectorMemoryInterface(storage_path=db_path, allow_degraded=True)
    print(
        f"向量化器: {type(vm.vectorizer).__name__} (dim={getattr(vm.vectorizer,'dim','?')}, degraded={vm.degraded})\n"
    )

    def search_map(query, k=5):
        res = vm.search(query, top_k=k)
        return res, {r.id: r for r in res}

    # ---- 写入冲突对，记录 id 映射 ----
    conf = []
    for topic, old, new, query in CONFLICTS:
        old_id = vm.add(old, quality_level="B", tags=["test"])
        new_id = vm.add(new, quality_level="B", tags=["test"])
        conf.append(
            {
                "topic": topic,
                "old_id": old_id,
                "new_id": new_id,
                "old": old,
                "new": new,
                "query": query,
            }
        )

    nonconf = []
    for topic, old, new, _query in NON_CONFLICTS:
        old_id = vm.add(old, quality_level="B", tags=["test"])
        new_id = vm.add(new, quality_level="B", tags=["test"])
        nonconf.append({"topic": topic, "old_id": old_id, "new_id": new_id, "new": new})

    # ============ 测试1：问题存在性 ============
    print("=== 测试1：问题存在性（矛盾结论写入后 recall 表现）===")
    both_returned = both_unmarked = 0
    for c in conf:
        res, rmap = search_map(c["query"])
        ids = [r.id for r in res]
        both = c["old_id"] in ids and c["new_id"] in ids
        # 两条都返回且旧结论未标 stale/superseded → 无法直接分辨新旧
        old_st = (
            rmap[c["old_id"]].metadata.get("verify_state", "fresh") if c["old_id"] in rmap else None
        )
        unmarked = both and old_st in (None, "fresh")
        both_returned += int(both)
        both_unmarked += int(unmarked)
        c["t1_both"] = both
        c["t1_old_rank"] = ids.index(c["old_id"]) + 1 if c["old_id"] in ids else None
        c["t1_new_rank"] = ids.index(c["new_id"]) + 1 if c["new_id"] in ids else None
    n = len(conf)
    print(f"  top5 同时返回新旧矛盾结论: {both_returned}/{n} ({both_returned/n:.0%})")
    print(f"  旧结论未标记(agent无法直接分辨新旧): {both_unmarked}/{n} ({both_unmarked/n:.0%})")

    # ============ 测试2：原型自动检测器 ============
    print("\n=== 测试2：原型冲突检测器（语义相似 + 变更信号）===")

    def detect(new_id, new_content, threshold=0.55):
        """对新记忆检索最相似现有记忆；新结论含变更信号时，高相似候选判为被取代。"""
        if not has_change_signal(new_content):
            return []
        res = vm.search(new_content, top_k=6)
        return [r.id for r in res if r.id != new_id and r.score >= threshold]

    tp = 0
    for c in conf:
        cand = detect(c["new_id"], c["new"])
        hit = c["old_id"] in cand
        tp += int(hit)
        c["t2_detected"] = hit
    fp = 0
    for c in nonconf:
        cand = detect(c["new_id"], c["new"])
        if c["old_id"] in cand:
            fp += 1
    print(f"  真实冲突检出率: {tp}/{n} ({tp/n:.0%})")
    print(f"  非冲突误报率: {fp}/{len(nonconf)} ({fp/len(nonconf):.0%})")

    # ============ 测试3：增量（自动标记旧结论 stale 后可分辨性）============
    print("\n=== 测试3：增量（标记旧结论 stale 后 recall 可分辨性）===")
    # 仅对「检测器判出冲突」的旧结论标 stale（模拟自动标记），看 recall 是否可分辨
    distinguishable = 0
    detected_conf = [c for c in conf if c.get("t2_detected")]
    for c in detected_conf:
        vm.db.execute("UPDATE memories SET verify_state='stale' WHERE id=?", [c["old_id"]])
    vm.db.commit()
    for c in detected_conf:
        res, rmap = search_map(c["query"])
        if c["old_id"] in rmap and rmap[c["old_id"]].metadata.get("verify_state") == "stale":
            distinguishable += 1
    det_n = max(len(detected_conf), 1)
    print(
        f"  检出并标记的旧结论中，recall 可识别为 stale: {distinguishable}/{len(detected_conf)} ({distinguishable/det_n:.0%})"
    )

    # ============ 汇总 ============
    summary = {
        "test1_problem": {
            "n": n,
            "both_returned_rate": round(both_returned / n, 3),
            "both_unmarked_rate": round(both_unmarked / n, 3),
        },
        "test2_detection": {
            "recall_rate": round(tp / n, 3),
            "false_positive_rate": round(fp / max(len(nonconf), 1), 3),
        },
        "test3_increment": {
            "detected_n": len(detected_conf),
            "distinguishable_after_mark": round(distinguishable / det_n, 3),
        },
    }
    out = Path(__file__).parent / "contradiction_results.json"
    out.write_text(
        json.dumps({"summary": summary, "conflicts": conf}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print("\n=== 汇总 ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    print(f"\n结果已保存: {out}")


if __name__ == "__main__":
    main()
