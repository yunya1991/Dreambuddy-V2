"""
searcher.py — 检索引擎
======================
SPEC-41-文件索引系统 v0.6 §5（P0: L1 文件名检索 / P1: L2 倒排检索）
职责：
  1. search()：统一检索入口——L1 文件名/路径匹配 + L2 倒排匹配，BM25 式打分合并
  2. recall()：BM25 式候选召回（供案例库补充注入，SPEC §5.4/§7.6）
  3. Evidence-First：每条命中带 source/score/snippet/indexed_at（SPEC §2.1）
设计原则：
  1. 检索耗时统计（search_p95_ms/recall_p95_ms 指标来源，SPEC §8.1）
  2. 权限过滤在 search_api 层执行，索引层不过滤（SPEC §5.5）
位置: 41-文件索引系统/core/searcher.py
"""

from __future__ import annotations

import json
import math
import re
import subprocess
import sys
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

from .db import Database


def _readable(text: str, n: int = 120) -> str:
    """JSONL 语料块内容是整行 JSON；直接截断会露出 `{"id": ...`，
    这里还原成「标题。摘要」，非 JSON 内容原样截断。"""
    s = text.strip()
    if s.startswith("{"):
        try:
            obj = json.loads(s)
            title = str(obj.get("title") or "")
            desc = re.sub(r"<[^>]+>", "", str(obj.get("description") or ""))
            s = f"{title}。{desc}" if title else desc
        except Exception:
            pass
    return s.replace("\n", " ")[:n]


@dataclass
class Hit:
    """单条命中结果（Evidence-First，SPEC §2.1/§4.2）。"""

    source: Dict  # {"path": ..., "line": ...}
    score: float  # 0.0-1.0
    snippet: str  # 命中上下文片段
    type: str  # doc/report/strategy/memory/case/code
    indexed_at: str


@dataclass
class SearchResult:
    """检索结果（SPEC §4.2 结构）。"""

    query: str
    hits: List[Hit] = field(default_factory=list)
    total: int = 0
    took_ms: int = 0


class Searcher:
    """检索引擎。

    用法::
        searcher = Searcher()
        result = searcher.search("部署文档", limit=20)
        chunks = searcher.recall("nginx 配置", topK=50)
    """

    # P95 滑动窗口（SPEC §8.1：滑动窗口 1000 次）
    _WINDOW = 1000

    def __init__(self, db: Optional[Database] = None) -> None:
        self.db = db or Database.instance()
        self._search_latencies: deque = deque(maxlen=self._WINDOW)
        self._recall_latencies: deque = deque(maxlen=self._WINDOW)

    # ---------- 指标（status() 消费） ----------

    @property
    def search_p95_ms(self) -> int:
        return self._p95(self._search_latencies)

    @property
    def recall_p95_ms(self) -> int:
        return self._p95(self._recall_latencies)

    @staticmethod
    def _p95(window: deque) -> int:
        if not window:
            return 0
        s = sorted(window)
        return int(s[min(len(s) - 1, math.ceil(0.95 * len(s)) - 1)])

    # ---------- 统一检索（SPEC §5.1） ----------

    def search(
        self,
        query: str,
        filters: Optional[Dict] = None,
        limit: int = 20,
    ) -> SearchResult:
        """统一检索：L1 文件名匹配 + L2 倒排匹配，合并去重按得分排序。

        filters: {"type": [...], "module": [...], "since": ts, "until": ts}
        """
        t0 = time.monotonic()
        limit = max(1, min(int(limit), 100))  # 上限 100（SPEC §5.1）
        # 去重键 = (path, line)：语料是单个 38MB JSONL（5.6 万条新闻一块一条），
        # 若只按 path 去重，同一文件里所有命中会被压成 1 条（2026-12-25 实测 total=1）。
        hits: Dict[tuple, Hit] = {}
        per_path: Dict[str, int] = {}

        def _key(hit: Hit) -> tuple:
            return (hit.source["path"], hit.source.get("line"))

        def _keep(hit: Hit) -> bool:
            """单路径限流：非 JSONL（代码/文档，多块同属一文）每路径最多 3 条，防刷屏。"""
            path = hit.source["path"]
            cap = 100 if path.endswith((".jsonl", ".ndjson")) else 3
            if per_path.get(path, 0) >= cap:
                return False
            per_path[path] = per_path.get(path, 0) + 1
            return True

        # L1：文件名/路径匹配（P0 能力）
        for hit in self._search_l1(query, filters, limit):
            hits.setdefault(_key(hit), hit)
        # L2：倒排匹配（P1 能力，chunks 表有数据时生效）
        for hit in self._search_l2(query, filters, limit):
            k = _key(hit)
            prev = hits.get(k)
            if prev is None or hit.score > prev.score:
                if prev is not None or _keep(hit):
                    hits[k] = hit
        # L3：向量召回（P5 能力，本地 numpy 索引，FAIL-OPEN 降级纯 BM25）
        for hit in self._search_l3(query, filters, limit):
            k = _key(hit)
            prev = hits.get(k)
            if prev is None or hit.score > prev.score:
                if prev is not None or _keep(hit):
                    hits[k] = hit
        ranked = sorted(hits.values(), key=lambda h: -h.score)[:limit]
        took = int((time.monotonic() - t0) * 1000)
        self._search_latencies.append(took)
        return SearchResult(query=query, hits=ranked, total=len(ranked), took_ms=took)

    def _search_l1(self, query: str, filters: Optional[Dict], limit: int) -> List[Hit]:
        """L1 元数据检索：文件名/路径子串匹配（大小写不敏感）。"""
        q = query.lower().strip()
        if not q:
            return []
        sql = "SELECT path, type, indexed_at FROM files WHERE lower(path) LIKE %s"
        args: list = [f"%{q}%"]
        if filters and filters.get("type"):
            sql += " AND type = ANY(%s)"
            args.append(list(filters["type"]))
        sql += " ORDER BY mtime DESC LIMIT %s"
        args.append(limit)
        with self.db.connection() as conn:
            rows = conn.execute(sql, args).fetchall()
        hits: List[Hit] = []
        for path, ftype, indexed_at in rows:
            # 打分：命中位置越靠前得分越高（文件名命中 > 深路径命中）
            lower_path = path.lower()
            pos = lower_path.find(q)
            name_start = lower_path.rfind("/") + 1
            score = 0.6 if pos >= name_start else 0.4
            score *= 1.0 / (1 + 0.05 * lower_path.count("/"))  # 浅路径微加成
            hits.append(
                Hit(
                    source={"path": path, "line": None},
                    score=round(min(score, 1.0), 4),
                    snippet=path,
                    type=ftype,
                    indexed_at=indexed_at.isoformat() if indexed_at else "",
                )
            )
        return hits

    def _search_l2(self, query: str, filters: Optional[Dict], limit: int) -> List[Hit]:
        """L2 倒排检索：tokens 表匹配 + BM25 式打分（chunks 有数据时生效）。"""
        from .tokenizer import tokenize  # 延迟导入（P1 模块）

        terms = tokenize(query)
        if not terms:
            return []
        # 按词分桶召回：每个查询词独立按 tf 降序取最多 1000 行（窗口函数），
        # 避免高频词挤占单一总窗口导致其他查询词的行被截断（如『意图』3460 行
        # 挤掉『注册表』623 行，新写入的意图注册表文档单词得分进不了精排前列）
        sql = (
            "SELECT path, ftype, indexed_at, heading, position, start_line, content, token, tf FROM ("
            "SELECT f.path, f.type AS ftype, f.indexed_at, c.heading, c.position, c.start_line, "
            "c.content, t.token, t.tf, "
            "row_number() OVER (PARTITION BY t.token ORDER BY t.tf DESC) AS rn "
            "FROM tokens t JOIN chunks c ON c.id = t.chunk_id "
            "JOIN files f ON f.id = c.file_id WHERE t.token = ANY(%s)"
        )
        args: list = [terms]
        if filters and filters.get("type"):
            # 子查询里 ftype 只是输出别名，WHERE 必须引用原列 f.type
            sql += " AND f.type = ANY(%s)"
            args.append(list(filters["type"]))
        sql += ") bucketed WHERE rn <= 1000"
        with self.db.connection() as conn:
            # IDF：高频词（『数据』『市场』『美元』）必须让位于区分度高的词，
            # 否则「CPI 通胀 美联储」会命中一堆 ETF 净流入新闻（2026-12-24 实测）
            dfs = dict(
                conn.execute(
                    "SELECT token, count(*) FROM tokens WHERE token = ANY(%s) GROUP BY token",
                    (terms,),
                ).fetchall()
            )
            total_chunks = int(conn.execute("SELECT count(*) FROM chunks").fetchone()[0] or 1)
            rows = conn.execute(sql, args).fetchall()
        if not rows:
            return []
        idf = {tok: math.log(1.0 + total_chunks / max(1, df)) for tok, df in dfs.items()}
        # BM25 式打分：tf 饱和 + IDF 加权 + 块长度归一 + 多词命中累计
        chunk_scores: Dict[tuple, float] = {}
        chunk_meta: Dict[tuple, tuple] = {}
        for path, ftype, indexed_at, heading, position, start_line, content, token, tf in rows:
            key = (path, position)
            norm = 1.0 / (1.0 + len(content) / 800.0)  # 长块不因词多而占优
            s = (tf / (tf + 1.2)) * idf.get(token, 1.0) * norm
            chunk_scores[key] = chunk_scores.get(key, 0.0) + s
            chunk_meta[key] = (ftype, indexed_at, heading, content, start_line)
        # 标题命中加成：heading 包含查询词的块优先（对齐 L1 层『文件名命中优先』原则，
        # 使意图注册表等标题精确命中的元数据文档不被纯词频竞争挤出结果）
        for key, meta in chunk_meta.items():
            heading = meta[2]
            if heading and any(t in heading for t in terms):
                chunk_scores[key] = chunk_scores.get(key, 0.0) * 1.5
        hits: List[Hit] = []
        top = max(chunk_scores.values()) or 1.0  # 批内归一，避免 IDF 量级变化后分数恒 1.0
        for (path, position), score in sorted(chunk_scores.items(), key=lambda x: -x[1])[:limit]:
            ftype, indexed_at, heading, content, start_line = chunk_meta[(path, position)]
            snippet = (heading + " — " if heading else "") + _readable(content)
            hits.append(
                Hit(
                    source={"path": path, "line": start_line or position},
                    score=round(min(score / top, 1.0), 4),
                    snippet=snippet,
                    type=ftype,
                    indexed_at=indexed_at.isoformat() if indexed_at else "",
                )
            )
        return hits

    # ---------- L3 向量召回（P5/D1：ChromaDB 桥接，SPEC §5） ----------

    # 本地桥接：用当前解释器（41 venv）跑同目录脚本，不再硬编码云端 sudo/luke 路径
    _BRIDGE = [
        sys.executable,
        str(Path(__file__).resolve().parent.parent / "scripts" / "vector_bridge.py"),
    ]
    _BRIDGE_TIMEOUT = 30  # 秒（首次需加载 embedding 模型，超时视为不可用，FAIL-OPEN）

    def _search_l3(self, query: str, filters: Optional[Dict], limit: int) -> List[Hit]:
        """L3 向量召回：spawn 本地 vector_bridge（numpy 索引，FAIL-OPEN 异常返回空）。

        开关：FIS_L3_VECTOR=1 时启用（默认关闭——保持 P0 search <100ms 验收，
        混合检索入口如 CLI cmd=search 显式开启）。
        """
        import os

        if os.environ.get("FIS_L3_VECTOR", "").lower() not in ("1", "true", "yes"):
            return []
        items = self._vector_query_daemon(query, limit)
        if items is None:
            # 常驻桥接不可用 → 降级 spawn 模式（一次性进程）
            try:
                proc = subprocess.run(
                    self._BRIDGE,
                    input=json.dumps({"query": query, "top_k": min(limit, 10)}),
                    capture_output=True,
                    text=True,
                    timeout=self._BRIDGE_TIMEOUT,
                )
                items = json.loads(proc.stdout or "[]")
                if not isinstance(items, list):
                    return []
            except Exception:
                return []
        hits: List[Hit] = []
        for it in items[:limit]:
            sf = str(it.get("source_file") or "").strip("/")
            if not sf:
                continue
            row = self._lookup_file(sf, filters)
            if not row:
                continue  # 41 未索引的文件不进入结果（保持 Evidence 可溯源）
            path, ftype, indexed_at = row
            snippet = (it.get("heading") + " — " if it.get("heading") else "") + str(
                it.get("snippet") or ""
            )[:120].replace("\n", " ")
            hits.append(
                Hit(
                    # bridge 返回块首物理行号：L3 命中同样要能按行回读正文（此前恒 None）
                    source={"path": path, "line": int(it.get("start_line") or 0) or None},
                    score=round(min(float(it.get("score") or 0.0), 1.0), 4),
                    snippet=snippet,
                    type=ftype,
                    indexed_at=indexed_at.isoformat() if indexed_at else "",
                )
            )
        return hits

    _DAEMON_SOCK = "/tmp/fis_vector_bridge.sock"
    _DAEMON_TIMEOUT = 5  # 秒（常驻桥接查询超时，超时降级 spawn）

    def _vector_query_daemon(self, query: str, limit: int):
        """常驻桥接查询：成功返回 list，不可用/异常返回 None（降级 spawn）。"""
        import socket as _socket

        try:
            s = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
            s.settimeout(self._DAEMON_TIMEOUT)
            s.connect(self._DAEMON_SOCK)
            s.sendall(json.dumps({"query": query, "top_k": min(limit, 10)}).encode("utf-8") + b"\n")
            buf = b""
            while b"\n" not in buf:
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
            s.close()
            line = buf.split(b"\n", 1)[0].decode("utf-8", "replace").strip()
            if not line:
                return None
            resp = json.loads(line)
            if not resp.get("ok"):
                return None
            items = resp.get("results")
            return items if isinstance(items, list) else None
        except Exception:
            return None

    def _lookup_file(self, source_file: str, filters: Optional[Dict]):
        """向量 source_file（相对 2-KNOWLEDGE）→ 41 files.path（带模块前缀）。"""
        sql = "SELECT path, type, indexed_at FROM files WHERE path = %s OR path LIKE %s LIMIT 1"
        args: list = [source_file, "%/" + source_file]
        if filters and filters.get("type"):
            sql = sql.replace("LIMIT 1", "AND type = ANY(%s) LIMIT 1")
            args.append(list(filters["type"]))
        try:
            with self.db.connection() as conn:
                return conn.execute(sql, args).fetchone()
        except Exception:
            return None

    # ---------- 候选召回（SPEC §5.4，供案例库补充注入） ----------

    def recall(self, query: str, topK: int = 50) -> List[Dict]:
        """BM25 式候选召回：返回 chunk 级候选（path/heading/position/content/score）。"""
        t0 = time.monotonic()
        topK = max(1, min(int(topK), 200))
        result = [
            {
                "path": h.source["path"],
                "line": h.source.get("line"),
                "heading": "",
                "score": h.score,
                "snippet": h.snippet,
                "type": h.type,
            }
            for h in self._search_l2(query, None, topK)
        ]
        self._recall_latencies.append(int((time.monotonic() - t0) * 1000))
        return result
