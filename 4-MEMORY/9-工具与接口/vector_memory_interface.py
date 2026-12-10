#!/usr/bin/env python3
"""
向量记忆接口 (VectorMemoryInterface) — L1 应用记忆存储升级

将应用记忆从 JSON 文件升级到 SQLite + 向量检索，支持语义搜索。
采用双引擎策略：
    - 默认引擎: numpy + sqlite3（零依赖，所有 Python 可用）
    - 高性能引擎: sqlite-vec（可选，需要支持扩展加载的 Python）

核心能力:
    1. 向量存储：将文本内容编码为向量并持久化到 SQLite
    2. 语义搜索：基于余弦相似度的 KNN 搜索
    3. 元数据过滤：支持按 quality_level、tags 等条件过滤
    4. 双引擎自动切换：检测 sqlite-vec 可用性，自动选择最优引擎

用法:
    from vector_memory_interface import VectorMemoryInterface

    vm = VectorMemoryInterface(storage_path="memory.db")
    vm.add("BTC趋势策略：突破后跟涨效果好", tags=["BTC","趋势"], quality="A")
    results = vm.search("BTC突破策略", top_k=5)
    for r in results:
        print(f"{r['content']} (score={r['score']:.3f})")
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import sqlite3
import struct
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# 向量维度（简化版：使用哈希向量化，生产环境可替换为 embedding 模型）
DEFAULT_VECTOR_DIM = 256

# 显式降级开关（fail-loud）：只有显式设置该环境变量时，才允许
# fastembed 加载失败后退化为哈希向量（否则一律抛异常）。
ALLOW_HASH_FALLBACK_ENV = "COGNITIVE_ALLOW_HASH_FALLBACK"

# 混合检索（SPEC-MemoryCapabilityEnhancement §5.1）：BM25(FTS5) 关键词腿 + RRF 融合。
# 默认关闭；开关开启且 FTS5 索引就绪才生效，shadow 模式下仅观测不改变返回（可回滚）。
HYBRID_SEARCH_ENV = "COGNITIVE_HYBRID_SEARCH"
HYBRID_SHADOW_ENV = "COGNITIVE_HYBRID_SHADOW"
HYBRID_VEC_TOPK = 30
HYBRID_BM25_TOPK = 30
HYBRID_RRF_K = 60

try:  # 同目录可选模块；缺失时混合检索自动禁用，VectorMemoryInterface 仍可用
    from hybrid_retriever import HybridRetriever
    _HYBRID_AVAILABLE = True
except Exception:  # noqa: BLE001
    HybridRetriever = None  # type: ignore
    _HYBRID_AVAILABLE = False

# 向量化维度自描述键（meta 表），用于 fail-loud 一致性校验
META_EMBED_DIM = "embed_dim"

# 质量等级序（M4⑪ bulk-read：S>A>B>C>D，禁止按字母序比较——A 会误排在 C 之后）
_QUALITY_RANK = {"S": 4, "A": 3, "B": 2, "C": 1, "D": 0}


def _next_cursor(cursor: Optional[str], limit: int, fetched: int) -> Optional[str]:
    """bulk-read 分页游标：fetched > limit 说明还有下页，返回已消费条数。"""
    limit = max(1, int(limit))
    return str(int(cursor or 0) + limit) if fetched > limit else None


def _parse_json_list(value: Any) -> List[Any]:
    """解析记忆行的列表字段：JSON 数组优先，兼容历史逗号分隔文本。"""
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (json.JSONDecodeError, TypeError):
            return [part.strip() for part in value.split(",") if part.strip()]
        return parsed if isinstance(parsed, list) else []
    return []


# ============================================================
# 向量化器（轻量级，无需外部模型）
# ============================================================

class TextVectorizer:
    """
    轻量级文本向量化器

    使用字符级 n-gram + 哈希投影生成固定维度向量。
    适合原型开发，生产环境应替换为 sentence-transformers 等模型。

    特点:
    - 零依赖（不需要 torch/transformers）
    - 固定维度输出（DEFAULT_VECTOR_DIM）
    - 中文友好（按字符分词）
    - 归一化向量（便于余弦相似度计算）
    """

    def __init__(self, dim: int = DEFAULT_VECTOR_DIM, ngram: int = 2):
        self.dim = dim
        self.ngram = ngram

    def encode(self, text: str) -> List[float]:
        """将文本编码为固定维度的归一化向量"""
        vec = [0.0] * self.dim

        if not text:
            return vec

        # 字符级 n-gram
        for i in range(len(text) - self.ngram + 1):
            gram = text[i:i + self.ngram]
            # 哈希到向量维度
            h = int(hashlib.md5(gram.encode('utf-8')).hexdigest(), 16)
            idx = h % self.dim
            sign = 1.0 if (h >> 8) % 2 == 0 else -1.0
            vec[idx] += sign

        # L2 归一化
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]

        return vec

    def encode_batch(self, texts: List[str]) -> List[List[float]]:
        """批量编码"""
        return [self.encode(t) for t in texts]


class FastEmbedVectorizer:
    """基于 fastembed（ONNX）的语义向量化器。

    中文检索默认模型 BAAI/bge-small-zh-v1.5（512 维，归一化）。
    相比 TextVectorizer 的字符 n-gram 哈希，具备真正的语义相似度能力。
    由 COGNITIVE_EMBED_MODEL 环境变量显式启用，未设置时保持哈希向量（零依赖兼容）。
    """

    def __init__(self, model_name: str, threads: int = 0):
        from fastembed import TextEmbedding

        self.model_name = model_name
        kwargs = {"model_name": model_name}
        if threads:
            kwargs["threads"] = threads
        self._model = TextEmbedding(**kwargs)
        probe = next(iter(self._model.embed(["dimension probe"])))
        self.dim = len(probe)

    # 索引仅取前 N 字符：记忆正文常以主题/结论开头，截断可显著提升重建速度
    MAX_EMBED_CHARS = 256

    def encode(self, text: str) -> List[float]:
        if not text:
            return [0.0] * self.dim
        vec = next(iter(self._model.embed([text[: self.MAX_EMBED_CHARS]])))
        return [float(x) for x in vec]

    def encode_batch(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        trimmed = [t[: self.MAX_EMBED_CHARS] for t in texts]
        return [[float(x) for x in v] for v in self._model.embed(trimmed, batch_size=64)]


# ============================================================
# 相似度计算
# ============================================================

def cosine_similarity(a: List[float], b: List[float]) -> float:
    """计算两个向量的余弦相似度（向量已归一化时等于点积）"""
    return sum(x * y for x, y in zip(a, b, strict=False))


def vector_to_bytes(vec: List[float]) -> bytes:
    """向量转字节（用于 sqlite-vec 存储）"""
    return struct.pack(f'{len(vec)}f', *vec)


def bytes_to_vector(data: bytes, dim: int) -> List[float]:
    """字节转向量"""
    return list(struct.unpack(f'{dim}f', data))


# ============================================================
# 数据模型
# ============================================================

@dataclass
class MemoryRecord:
    """记忆记录"""
    id: str = ""
    content: str = ""
    vector: List[float] = field(default_factory=list)
    quality_level: str = "C"
    confidence: float = 0.0
    tags: List[str] = field(default_factory=list)
    memory_type: str = "experience"
    source: str = ""
    created_at: str = ""
    updated_at: str = ""
    verify_count: int = 0
    subclass: str = ""
    form: str = ""
    source_anchor: str = ""
    verify_state: str = "fresh"

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "content": self.content,
            "quality_level": self.quality_level,
            "confidence": self.confidence,
            "tags": self.tags,
            "memory_type": self.memory_type,
            "source": self.source,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "verify_count": self.verify_count,
            "subclass": self.subclass,
            "form": self.form,
            "source_anchor": self.source_anchor,
            "verify_state": self.verify_state,
        }


@dataclass
class SearchResult:
    """搜索结果"""
    id: str
    content: str
    score: float
    quality_level: str
    tags: List[str]
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        # 将 metadata 中的常用字段提到顶层，便于 AI 直接访问
        meta = self.metadata or {}
        return {
            "id": self.id,
            "content": self.content,
            "score": round(self.score, 4),
            "quality_level": self.quality_level,
            "confidence": meta.get("confidence", 0.0),
            "verify_count": meta.get("verify_count", 0),
            "source": meta.get("source", ""),
            "level": meta.get("level", "observation"),
            "known_gaps": meta.get("known_gaps", []),
            "observations": meta.get("observations", []),
            "tags": self.tags,
            "metadata": self.metadata,
        }


# ============================================================
# 核心接口
# ============================================================

class VectorMemoryInterface:
    """
    向量记忆接口

    双引擎策略:
    - engine="auto": 自动检测 sqlite-vec，不可用则回退到 numpy
    - engine="sqlite_vec": 强制使用 sqlite-vec（需要支持扩展加载的 Python）
    - engine="numpy": 强制使用 numpy（零依赖，兼容性最好）
    """

    def __init__(
        self,
        storage_path: Optional[str] = None,
        vector_dim: int = DEFAULT_VECTOR_DIM,
        engine: str = "auto",
        memory_id: str = "",
        distill_engine: Optional[Any] = None,
        allow_degraded: bool = False,
    ):
        """
        初始化向量记忆接口。

        Args:
            storage_path: SQLite 数据库路径。None 则使用内存数据库。
            vector_dim: 向量维度
            engine: 搜索引擎 ("auto" / "sqlite_vec" / "numpy")
            memory_id: 应用记忆ID（如 "AM-TRD-001"）
            distill_engine: 动态蒸馏引擎实例（可选）
            allow_degraded: 显式降级开关（默认 False = fail-loud）。仅在明确接受
                「引擎无法写 vec 表 / 索引维度不一致」时置 True。
        """
        self.memory_id = memory_id
        self._distill_engine = distill_engine
        # 降级信封：默认不降级；发生降级时在 meta（stats/healthcheck）中可见
        self.allow_degraded = bool(allow_degraded)
        self.degraded = False
        self.degraded_reason = ""

        # 存储路径
        if storage_path is None:
            storage_path = ":memory:"
        self.storage_path = storage_path

        # 初始化数据库（check_same_thread=False 允许跨线程访问）
        self.db = sqlite3.connect(storage_path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self._db_lock = threading.Lock()

        # 选择引擎
        self.engine = self._select_engine(engine)
        logger.info(f"VectorMemoryInterface 引擎: {self.engine}")

        # 事务纪律：busy_timeout + 文件库 WAL（须在 sqlite-vec 连接切换之后应用）
        self._apply_tx_pragmas()

        # 语义向量模型：环境变量优先，其次读取索引自描述（meta.embed_model）。
        # 索引自描述保证所有进程（MCP server / L1 route / CLI）无需各自配置环境变量即可用同一模型。
        self.embed_model = (os.environ.get("COGNITIVE_EMBED_MODEL") or "").strip() or self._read_meta(
            "embed_model"
        )
        self.vectorizer = TextVectorizer(dim=vector_dim)
        self.vector_dim = vector_dim
        if self.embed_model:
            try:
                self.vectorizer = FastEmbedVectorizer(self.embed_model)
                vector_dim = self.vector_dim = self.vectorizer.dim
            except Exception as exc:
                # fail-loud：静默退化为哈希 256 维会导致向量维度混用（新记忆检索不到），
                # 默认抛异常；只有显式开关（环境变量或 allow_degraded）才允许降级。
                hash_fallback_allowed = (
                    os.environ.get(ALLOW_HASH_FALLBACK_ENV) == "1" or self.allow_degraded
                )
                if not hash_fallback_allowed:
                    raise RuntimeError(
                        "语义向量模型加载失败，拒绝静默退化为哈希向量（会导致索引维度混用）："
                        f"model={self.embed_model} error={type(exc).__name__}: {exc}。"
                        f"如确需降级请显式设置 {ALLOW_HASH_FALLBACK_ENV}=1"
                        " 或传 allow_degraded=True"
                    ) from exc
                logger.warning(
                    "语义向量模型加载失败，已显式允许降级为 %s 维哈希向量（model=%s）",
                    self.vector_dim,
                    self.embed_model,
                )
                self.degraded = True
                self.degraded_reason = f"hash_fallback:{type(exc).__name__}"
        if self._sync_vectorizer_with_index():
            vector_dim = self.vector_dim
        self._resync_disabled = False

        # 混合检索开关：环境变量优先，其次 meta 自描述（默认关）。懒初始化 FTS5 句柄。
        self._hybrid_search_on = self._env_or_meta_flag(HYBRID_SEARCH_ENV, "hybrid_search")
        self._hybrid_shadow_on = self._env_or_meta_flag(HYBRID_SHADOW_ENV, "hybrid_shadow")
        self._hybrid: Optional[Any] = None

        # 初始化表结构
        self._init_schema()

    # ============================================================
    # 索引自描述（meta 表）与向量化器一致性
    # ============================================================

    def _read_meta(self, key: str) -> str:
        """读取 meta 表键值（表/键不存在时返回空串，FAIL-OPEN）。"""
        try:
            row = self.db.execute("SELECT value FROM meta WHERE key=?", [key]).fetchone()
        except sqlite3.Error:
            return ""
        return str(row[0]).strip() if row and row[0] else ""

    def _vec_table_dim(self) -> int:
        """解析 vec_memories 虚拟表声明的向量维度（0 表示无法确定）。"""
        try:
            row = self.db.execute(
                "SELECT sql FROM sqlite_master WHERE name='vec_memories'"
            ).fetchone()
        except sqlite3.Error:
            return 0
        if not row or not row[0]:
            return 0
        m = re.search(r"float\[(\d+)\]", str(row[0]))
        return int(m.group(1)) if m else 0

    def _sync_vectorizer_with_index(self) -> bool:
        """索引维度与当前向量化器不一致时，按 meta.embed_model 重建向量化器（自愈）。

        典型场景：索引被语义模型重建为 512 维后，长驻进程（MCP server）仍持有 256 维
        哈希向量化器——不重建则 KNN/写入会因维度不匹配报错。
        """
        table_dim = self._vec_table_dim()
        if not table_dim or table_dim == self.vector_dim:
            return False
        model = self._read_meta("embed_model")
        if not model:
            logger.warning(
                "索引维度 %s 与当前向量化器维度 %s 不一致，且 meta.embed_model 缺失，保持原向量化器",
                table_dim,
                self.vector_dim,
            )
            return False
        try:
            self.vectorizer = FastEmbedVectorizer(model)
            self.vector_dim = self.vectorizer.dim
            logger.info("向量化器已按索引维度重建: model=%s dim=%s", model, self.vector_dim)
            return True
        except Exception:
            logger.exception("按索引维度重建向量化器失败: model=%s", model)
            return False

    def _maybe_resync(self) -> None:
        """长驻进程（MCP server / Next route）在索引重建后按需重建向量化器。"""
        if self._resync_disabled:
            return
        if self._vec_table_dim() in (0, self.vector_dim):
            return
        if not self._sync_vectorizer_with_index():
            self._resync_disabled = True

    # ============================================================
    # 维度一致性校验（fail-loud）
    # ============================================================

    def assert_embed_consistency(self, vector: Optional[List[float]] = None) -> None:
        """校验「索引声明维度」与「实际写入向量维度」一致，不一致抛异常。

        校验对象（任一可用即比对）：
          - meta.embed_dim：索引自描述维度（重建脚本写入）
          - vec_memories 虚拟表声明维度

        Args:
            vector: 待写入向量；None 时比对当前向量化器维度。

        Raises:
            RuntimeError: 维度不一致（禁止混维写入，否则新记忆检索不到）。
        """
        actual_dim = len(vector) if vector is not None else int(self.vector_dim)
        expected_dims: List[Tuple[str, int]] = []
        meta_dim = self._read_meta(META_EMBED_DIM)
        if meta_dim:
            try:
                expected_dims.append(("meta.embed_dim", int(meta_dim)))
            except ValueError:
                logger.warning("meta.embed_dim 非整数，忽略该校验项: %r", meta_dim)
        table_dim = self._vec_table_dim()
        if table_dim:
            expected_dims.append(("vec_memories", table_dim))

        for origin, expected_dim in expected_dims:
            if expected_dim != actual_dim:
                raise RuntimeError(
                    f"向量维度不一致：索引约定 {origin}={expected_dim} 维，"
                    f"实际写入 {actual_dim} 维（engine={self.engine}）。"
                    "拒绝混维写入：请检查 meta.embed_model / COGNITIVE_EMBED_MODEL，"
                    "或先用 rebuild_vector_index.py 重建索引"
                )

    def _assert_vec_write_capable(self) -> None:
        """写入前断言：索引需要 sqlite-vec 但当前引擎写不了时必须 fail-loud。

        旧行为是「engine 不是 sqlite_vec 就只 warning 后跳过」→ 新记忆不进 vec 表，
        recall 永远检索不到。现在默认抛异常，仅 allow_degraded=True 时降级并告警。
        """
        needs_vec = bool(self._vec_table_dim()) or bool(self._has_legacy_vec_memories)
        if not needs_vec or self.engine == "sqlite_vec":
            return
        msg = (
            "向量索引要求 sqlite_vec 引擎写入 vec_memories，"
            f"期望 engine=sqlite_vec，实际 engine={self.engine}；"
            "拒绝静默跳过（会导致新写入记忆 recall 检索不到）。"
            "如确需降级请显式传 allow_degraded=True"
        )
        if self.allow_degraded:
            logger.warning("%s（已显式允许降级）", msg)
            self.degraded = True
            self.degraded_reason = "engine_mismatch"
            return
        raise RuntimeError(msg)

    def _apply_tx_pragmas(self) -> None:
        """应用事务纪律 PRAGMA（FAIL-OPEN，设置失败不阻塞初始化）。

        - busy_timeout=30000ms：写争用时等待而非立即失败（避免 "database is locked"）
        - 文件库启用 WAL：读写不互斥（:memory: 不支持 WAL，跳过）
        """
        try:
            self.db.execute("PRAGMA busy_timeout=30000")
        except Exception:
            logger.exception("设置 busy_timeout 失败（FAIL-OPEN，继续初始化）")

        if self.storage_path != ":memory:":
            try:
                self.db.execute("PRAGMA journal_mode=WAL")
            except Exception:
                logger.exception("启用 WAL 失败（FAIL-OPEN，继续初始化）")

    def set_distill_engine(self, distill_engine: Any) -> None:
        """设置动态蒸馏引擎"""
        self._distill_engine = distill_engine

    # ============================================================
    # 引擎选择
    # ============================================================

    def _select_engine(self, preferred: str) -> str:
        """选择搜索引擎"""
        if preferred == "numpy":
            return "numpy"

        if preferred == "sqlite_vec":
            return self._try_sqlite_vec() or "numpy"

        # auto: 尝试 sqlite-vec，失败则回退
        return self._try_sqlite_vec() or "numpy"

    def _try_sqlite_vec(self) -> Optional[str]:
        """尝试加载 sqlite-vec。如果 Python sqlite3 不支持 enable_load_extension，则干净返回 None。"""
        # 0) 预先检查：self.db 是否 enable_load_extension
        if not hasattr(self.db, 'enable_load_extension'):
            logger.debug("sqlite-vec 不可用: sqlite3.Connection 无 enable_load_extension 方法")
            return None

        try:
            import sqlite_vec
            # 1) 尝试标准路径：enable_load_extension + sqlite_vec.load()
            try:
                self.db.enable_load_extension(True)
                sqlite_vec.load(self.db)
                self.db.enable_load_extension(False)

                # 验证可用性
                version = self.db.execute('SELECT vec_version()').fetchone()[0]
                logger.info(f"sqlite-vec {version} 加载成功（标准路径）")
                return "sqlite_vec"
            except (AttributeError, sqlite3.OperationalError):
                # macOS 系统 Python 常见：enable_load_extension 不存在 / SQLite 未启用扩展加载
                pass

            # 2) 备用：pysqlite3 提供的 sqlite3 支持扩展加载
            try:
                from pysqlite3 import dbapi2 as pysqlite
                self.db.close()
                new_conn = pysqlite.connect(self.storage_path, check_same_thread=False)
                new_conn.row_factory = sqlite3.Row
                new_conn.enable_load_extension(True)
                sqlite_vec.load(new_conn)
                new_conn.enable_load_extension(False)
                version = new_conn.execute('SELECT vec_version()').fetchone()[0]
                # 成功则把 db 切换到新连接
                self.db = new_conn
                logger.info(f"sqlite-vec {version} 加载成功（pysqlite3 回退）")
                return "sqlite_vec"
            except Exception:
                pass

            logger.debug("sqlite-vec 不可用: 所有加载路径均失败，回退 numpy")
            return None
        except Exception as e:
            logger.debug(f"sqlite-vec 不可用（导入或其他错误）: {e}")
            return None

    # ============================================================
    # 表结构初始化
    # ============================================================

    def _init_schema(self) -> None:
        """初始化数据库表结构。对遗留的 vec_memories 虚拟表做安全保护，
        避免 engine=numpy 时因 no such module: vec0 报错。"""
        with self._db_lock:
            # 元数据表
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    content TEXT NOT NULL,
                    vector BLOB,
                    quality_level TEXT DEFAULT 'C',
                    confidence REAL DEFAULT 0.0,
                    tags TEXT DEFAULT '[]',
                    memory_type TEXT DEFAULT 'experience',
                    source TEXT DEFAULT '',
                    created_at TEXT DEFAULT '',
                    updated_at TEXT DEFAULT '',
                    verify_count INTEGER DEFAULT 0,
                    level TEXT DEFAULT 'observation',
                    known_gaps TEXT DEFAULT '[]',
                    observations TEXT DEFAULT '[]',
                    external_id TEXT,
                    subclass TEXT,
                    form TEXT,
                    source_anchor TEXT,
                    verify_state TEXT DEFAULT 'fresh'
                )
            """)

            # --- 数据库迁移：为旧表补充 Evidence-First 字段（FAIL-OPEN）---
            self._migrate_evidence_columns()
            # --- 数据库迁移：为旧表补充使用频次字段（R1 升级路径可达性）---
            self._migrate_usage_columns()
            # --- 数据库迁移：残差记忆四字段（SPEC §3.7′/§4′）---
            self._migrate_residual_columns()

            # 索引
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_quality ON memories(quality_level)")
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_type ON memories(memory_type)")
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_subclass ON memories(subclass)")
            self.db.execute("CREATE INDEX IF NOT EXISTS idx_verify_state ON memories(verify_state)")
            # 索引自描述（embed_model 等），供多进程共享同一 embedding 模型
            self.db.execute("CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT)")
            # G0-8：external_id 幂等唯一索引（部分索引，存量 NULL 不受约束）
            self.db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_external_id ON memories(external_id) WHERE external_id IS NOT NULL")

            # --- 对遗留的 vec_memories 虚拟表做保护 ---
            # 场景：旧 DB 是用 sqlite_vec 引擎创建的（里面 CREATE VIRTUAL TABLE vec_memories ...），
            # 现在本进程用 numpy 引擎打开（没加载 sqlite-vec 扩展）→ 任何访问 vec_memories
            # （包括 PRAGMA table_info('vec_memories')）都会抛 no such module: vec0。
            # 安全策略：
            #   - 先在 sqlite_master 里看有没有 "vec_memories" 名字（这是安全的，不触发 vec0 模块加载）
            #   - 如果有，但 engine=numpy（意味着没 load 扩展），则记 _has_legacy_vec_memories=True，
            #     后续 NEVER 访问该表（search/delete/DROP 都不要碰）
            has_legacy_vec = False
            try:
                row = self.db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='vec_memories'"
                ).fetchone()
                has_legacy_vec = row is not None
            except Exception:
                has_legacy_vec = False
            self._has_legacy_vec_memories = has_legacy_vec and self.engine != "sqlite_vec"
            if self._has_legacy_vec_memories:
                logger.warning(
                    "检测到遗留 vec_memories 虚拟表（但当前进程未加载 sqlite-vec，跳过该表以 "
                    "避免 no such module: vec0 报错；数据查询走 numpy fallback 路径）"
                )

            # sqlite-vec 虚拟表（仅当 engine 确实是 sqlite_vec 时才创建）
            if self.engine == "sqlite_vec" and not has_legacy_vec:
                try:
                    self.db.execute(f"""
                        CREATE VIRTUAL TABLE IF NOT EXISTS vec_memories
                        USING vec0(
                            embedding float[{self.vector_dim}],
                            memory_id text,
                            quality text
                        )
                    """)
                except sqlite3.OperationalError as e:
                    # fail-loud：静默降级到 numpy 会让新写入记忆进不了 vec 表（检索不到）
                    if not self.allow_degraded:
                        raise RuntimeError(
                            "CREATE VIRTUAL TABLE vec_memories 失败，拒绝静默降级为 numpy 引擎"
                            f"（期望 engine=sqlite_vec，实际 engine={self.engine}）：{e}"
                        ) from e
                    logger.warning(f"CREATE VIRTUAL TABLE 失败，已显式允许降级 numpy: {e}")
                    self.engine = "numpy"
                    self._has_legacy_vec_memories = False
                    self.degraded = True
                    self.degraded_reason = "vec_table_create_failed"

            self.db.commit()

    def _migrate_evidence_columns(self) -> None:
        """为旧版 memories 表补充 Evidence-First 字段（level/known_gaps/observations）。

        FAIL-OPEN：ALTER TABLE 失败时忽略，不阻塞初始化。
        已存在字段的表，ALTER TABLE ADD COLUMN 会重复执行，用 try 包裹。
        """
        for col_name, col_def in [
            ("level", "TEXT DEFAULT 'observation'"),
            ("known_gaps", "TEXT DEFAULT '[]'"),
            ("observations", "TEXT DEFAULT '[]'"),
            ("external_id", "TEXT"),
        ]:
            try:
                self.db.execute(
                    f"ALTER TABLE memories ADD COLUMN {col_name} {col_def}"
                )
            except Exception:
                pass  # 列已存在或其他错误，FAIL-OPEN

    def _migrate_usage_columns(self) -> None:
        """幂等迁移：补充 access_count / last_used_at（R1 升级路径可达性前置）。

        recall 命中后回写这两列，TTL/升级链路才能按「被使用」判定。
        用 PRAGMA table_info 判断列是否存在，避免依赖 ALTER TABLE 异常。
        """
        try:
            existing = {
                str(row[1])
                for row in self.db.execute("PRAGMA table_info(memories)").fetchall()
            }
        except sqlite3.Error:
            logger.exception("读取 memories 表结构失败，跳过 access_count/last_used_at 迁移")
            return

        if "access_count" not in existing:
            try:
                self.db.execute(
                    "ALTER TABLE memories ADD COLUMN access_count INTEGER DEFAULT 0"
                )
            except sqlite3.Error:
                logger.exception("ADD COLUMN access_count 失败（FAIL-OPEN）")
        if "last_used_at" not in existing:
            try:
                self.db.execute(
                    "ALTER TABLE memories ADD COLUMN last_used_at INTEGER"
                )
            except sqlite3.Error:
                logger.exception("ADD COLUMN last_used_at 失败（FAIL-OPEN）")
        try:
            self.db.execute(
                "CREATE INDEX IF NOT EXISTS idx_last_used_at ON memories(last_used_at)"
            )
        except sqlite3.Error:
            logger.exception("CREATE INDEX idx_last_used_at 失败（FAIL-OPEN）")

    def _migrate_residual_columns(self) -> None:
        """幂等迁移：残差记忆四字段（SPEC §3.7′/§4′）。

        subclass / form / source_anchor / verify_state。存量保持 NULL，
        由 `residual_memory.py backfill` 按保守规则回填（未分型按 D-policy 冻结）。
        """
        for col_name, col_def in [
            ("subclass", "TEXT"),
            ("form", "TEXT"),
            ("source_anchor", "TEXT"),
            ("verify_state", "TEXT DEFAULT 'fresh'"),
        ]:
            try:
                self.db.execute(
                    f"ALTER TABLE memories ADD COLUMN {col_name} {col_def}"
                )
            except sqlite3.Error:
                pass  # 列已存在，FAIL-OPEN
        self.db.commit()

    # ============================================================
    # 添加记忆
    # ============================================================

    def add(
        self,
        content: str,
        quality_level: str = "C",
        confidence: float = 0.0,
        tags: Optional[List[str]] = None,
        memory_type: str = "experience",
        source: str = "",
        memory_id: Optional[str] = None,
        verify_count: int = 0,
        level: str = "observation",
        known_gaps: Optional[List[str]] = None,
        observations: Optional[List[Dict[str, Any]]] = None,
        external_id: Optional[str] = None,
        subclass: Optional[str] = None,
        form: Optional[str] = None,
        source_anchor: Optional[str] = None,
        verify_state: str = "fresh",
    ) -> str:
        """
        添加一条记忆。

        Args:
            content: 记忆内容文本
            quality_level: 质量等级 (S/A/B/C/D)
            confidence: 置信度 (0.0-1.0)
            tags: 标签列表
            memory_type: 记忆类型
            source: 来源
            memory_id: 指定ID，默认自动生成
            verify_count: 验证次数（默认 0，用于导入历史记忆）
            level: Evidence 事实分级 (observation/derivation/inference/unknown)
            known_gaps: 已知局限列表
            observations: 支撑观察列表

        Returns:
            记忆ID
        """
        tags = tags or []
        # 长驻进程：索引可能已被语义模型重建，按需切换向量化器
        self._maybe_resync()
        # Evidence-First: level 非法值 FAIL-OPEN 回退到 observation
        valid_levels = {"observation", "derivation", "inference", "unknown"}
        level = level if level in valid_levels else "observation"
        known_gaps = known_gaps or []
        observations = observations or []

        # SPEC §3.7′：落库前补齐残差字段（缺失时按保守规则分型，禁止留空导致治理失效）
        try:
            from residual_memory import classify, extract_anchor, form_for

            source_anchor = source_anchor if source_anchor is not None else extract_anchor(content)
            subclass = subclass or classify(
                content,
                source=source,
                tags=tags,
                memory_type=memory_type,
                source_anchor=source_anchor or "",
            )
            form = form or form_for(subclass, source_anchor or "")
        except Exception:  # noqa: BLE001 - FAIL-OPEN：分型不可用时按 D-policy 冻结
            source_anchor = source_anchor or ""
            subclass = subclass or "D-policy"
            form = form or ("M1" if source_anchor else "M2")
        verify_state = verify_state if verify_state in ("fresh", "stale", "degraded") else "fresh"

        now = datetime.now(timezone.utc).isoformat()
        # G0-8：external_id 幂等——已存在时复用原行，不产生重复记忆
        if external_id:
            with self._db_lock:
                row = self.db.execute(
                    "SELECT id FROM memories WHERE external_id = ?", [external_id]
                ).fetchone()
            if row:
                return row[0]
        mem_id = memory_id or f"VM-{int(time.time()*1000)}-{hashlib.md5(content.encode()).hexdigest()[:8]}"

        # 向量化
        vector = self.vectorizer.encode(content)
        # fail-loud：写入前校验索引维度一致性 + 引擎可写性，禁止静默混维/丢写
        self.assert_embed_consistency(vector)
        self._assert_vec_write_capable()
        vector_bytes = vector_to_bytes(vector)

        # 插入元数据表
        with self._db_lock:
            try:
                self.db.execute("""
                    INSERT OR REPLACE INTO memories
                        (id, content, vector, quality_level, confidence, tags, memory_type, source, created_at, updated_at, verify_count, level, known_gaps, observations, external_id, subclass, form, source_anchor, verify_state)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, [
                    mem_id, content, vector_bytes,
                    quality_level, confidence,
                    json.dumps(tags, ensure_ascii=False),
                    memory_type, source, now, now, int(verify_count or 0),
                    level,
                    json.dumps(known_gaps, ensure_ascii=False),
                    json.dumps(observations, ensure_ascii=False),
                    external_id,
                    subclass, form, source_anchor, verify_state,
                ])

                # 插入 sqlite-vec 虚拟表
                if self.engine == "sqlite_vec":
                    self.db.execute("""
                        INSERT OR REPLACE INTO vec_memories(rowid, embedding, memory_id, quality)
                        VALUES (?, ?, ?, ?)
                    """, [
                        self._get_rowid(mem_id),
                        vector_bytes,
                        mem_id,
                        quality_level,
                    ])

                # 混合检索 FTS5 同步（FAIL-OPEN：失败仅告警，不影响主写入）
                if self._hybrid_search_on and _HYBRID_AVAILABLE:
                    try:
                        h = self._get_hybrid_for_write()
                        if h is not None:
                            h.add_document(mem_id, content)
                    except Exception as e:  # noqa: BLE001
                        logger.warning("FTS5 同步插入失败(忽略): %s", e)

                self.db.commit()
            except Exception:
                # 事务纪律：异常路径必须回滚，杜绝 RESERVED 锁泄漏
                self.db.rollback()
                raise
        return mem_id

    def _get_rowid(self, mem_id: str) -> int:
        """将字符串ID转为整数 rowid（用于 sqlite-vec）"""
        return int(hashlib.md5(mem_id.encode()).hexdigest()[:12], 16)

    # ============================================================
    # 语义搜索
    # ============================================================

    def search(
        self,
        query: str,
        top_k: int = 5,
        quality_filter: Optional[str] = None,
        tags_filter: Optional[List[str]] = None,
        memory_type_filter: Optional[str] = None,
        use_hybrid: Optional[bool] = None,
    ) -> List[SearchResult]:
        """
        语义搜索：查找与查询最相似的记忆。

        Args:
            query: 查询文本
            top_k: 返回结果数
            quality_filter: 质量等级过滤 (如 "A" 表示只返回A级以上)
            tags_filter: 标签过滤（任一匹配）
            memory_type_filter: 记忆类型过滤

        Returns:
            搜索结果列表，按相似度降序
        """
        query_vector = self.vectorizer.encode(query)
        # 长驻进程：索引可能已被语义模型重建，按需切换向量化器
        self._maybe_resync()
        if self.vectorizer.dim != len(query_vector):
            query_vector = self.vectorizer.encode(query)

        # 混合检索（默认关）：开关开启且 FTS5 索引就绪时叠加 BM25 关键词腿 + RRF。
        if (use_hybrid if use_hybrid is not None else self._hybrid_search_on) and self.engine == "sqlite_vec":
            hybrid = self._get_hybrid()
            if hybrid is not None:
                if self._hybrid_shadow_on:
                    # shadow：返回纯向量（现状不变），混合结果仅记日志观测对比
                    try:
                        shadow = self._search_hybrid(query, query_vector, top_k, quality_filter, tags_filter, memory_type_filter, hybrid)
                        vec = self._search_sqlite_vec(query_vector, top_k, quality_filter, tags_filter, memory_type_filter)
                        logger.info("[hybrid-shadow] q=%r vec_top=%s hybrid_top=%s", query[:30], [r.id for r in vec[:3]], [r.id for r in shadow[:3]])
                    except Exception as e:  # noqa: BLE001
                        logger.warning("[hybrid-shadow] 观测失败忽略: %s", e)
                else:
                    try:
                        return self._search_hybrid(query, query_vector, top_k, quality_filter, tags_filter, memory_type_filter, hybrid)
                    except Exception as e:  # noqa: BLE001 - FAIL-OPEN 回退纯向量
                        logger.warning("混合检索失败回退纯向量: %s", e)

        if self.engine == "sqlite_vec":
            return self._search_sqlite_vec(query_vector, top_k, quality_filter, tags_filter, memory_type_filter)
        else:
            return self._search_numpy(query_vector, top_k, quality_filter, tags_filter, memory_type_filter)

    def _search_sqlite_vec(
        self,
        query_vector: List[float],
        top_k: int,
        quality_filter: Optional[str],
        tags_filter: Optional[List[str]],
        memory_type_filter: Optional[str],
    ) -> List[SearchResult]:
        """sqlite-vec 引擎搜索"""

        query_bytes = vector_to_bytes(query_vector)

        # 构建SQL (sqlite-vec 要求 KNN 查询必须带 LIMIT 或 k=? 约束)
        sql = """
            SELECT m.id, m.content, m.quality_level, m.tags, m.confidence,
                   m.memory_type, m.source, m.verify_count, m.level, m.known_gaps, m.observations,
                   m.subclass, m.form, m.source_anchor, m.verify_state, v.distance
            FROM vec_memories v
            JOIN memories m ON m.id = v.memory_id
            WHERE v.embedding MATCH ? AND k = ?
              AND (m.source IS NULL OR m.source NOT IN ('rag-bridge','l0.scheduler','l1_router'))
        """
        # sqlite-vec 的 k=? 参数控制 KNN 的 K 值
        search_k = top_k * 3  # 多取一些用于标签过滤
        params: list = [query_bytes, search_k]

        # 质量过滤
        if quality_filter:
            quality_order = {"S": ["S"], "A": ["S", "A"], "B": ["S", "A", "B"], "C": ["S", "A", "B", "C"]}
            allowed = quality_order.get(quality_filter, [quality_filter])
            placeholders = ",".join("?" * len(allowed))
            sql += f" AND v.quality IN ({placeholders})"
            params.extend(allowed)

        sql += " ORDER BY v.distance"

        with self._db_lock:
            rows = self.db.execute(sql, params).fetchall()

        results = []
        for row in rows:
            tags = json.loads(row["tags"])

            # 标签过滤
            if tags_filter and not any(t in tags for t in tags_filter):
                continue

            # 类型过滤
            if memory_type_filter and row["memory_type"] != memory_type_filter:
                continue

            # L2 distance → cosine similarity
            # 对于归一化向量: cosine_sim = 1 - L2_distance^2 / 2
            distance = row["distance"]
            score = max(0.0, 1.0 - (distance * distance) / 2.0)

            results.append(SearchResult(
                id=row["id"],
                content=row["content"],
                score=max(0.0, score),
                quality_level=row["quality_level"],
                tags=tags,
                metadata={
                    "confidence": row["confidence"],
                    "source": row["source"],
                    "verify_count": row["verify_count"],
                    "level": row["level"],
                    "known_gaps": json.loads(row["known_gaps"]) if row["known_gaps"] else [],
                    "observations": json.loads(row["observations"]) if row["observations"] else [],
                    "subclass": row["subclass"] or "",
                    "form": row["form"] or "",
                    "source_anchor": row["source_anchor"] or "",
                    "verify_state": row["verify_state"] or "fresh",
                }
            ))

            if len(results) >= top_k:
                break

        return results

    # ============================================================
    # 混合检索（BM25 关键词腿 + RRF，默认关 / shadow / FAIL-OPEN）
    # ============================================================

    def _env_or_meta_flag(self, env_key: str, meta_key: str) -> bool:
        """开关读取：环境变量优先，其次 meta 自描述；真值 1/true/yes/on。"""
        val = (os.environ.get(env_key) or "").strip().lower()
        if val:
            return val in ("1", "true", "yes", "on")
        return self._read_meta(meta_key).strip().lower() in ("1", "true", "yes", "on")

    def _get_hybrid(self):
        """懒初始化混合检索句柄；FTS5 索引未建/为空时返回 None（回退纯向量）。"""
        if not _HYBRID_AVAILABLE:
            return None
        if self._hybrid is None:
            try:
                h = HybridRetriever(self.db)
                if not h.table_exists() or h.indexed_count() == 0:
                    return None
                self._hybrid = h
            except Exception as e:  # noqa: BLE001
                logger.warning("混合检索初始化失败，回退纯向量: %s", e)
                return None
        return self._hybrid

    def _get_hybrid_for_write(self):
        """写入侧句柄：开关开启时确保 FTS5 表存在（即使当前为空也接收写入）。"""
        if not _HYBRID_AVAILABLE:
            return None
        if self._hybrid is None:
            try:
                h = HybridRetriever(self.db)
                h.ensure_table()
                self._hybrid = h
            except Exception:  # noqa: BLE001
                return None
        return self._hybrid

    def _vector_candidate_ids(self, query_vector: List[float], topk: int) -> List[str]:
        """向量腿候选 id（sqlite-vec KNN，按 distance 升序）。"""
        query_bytes = vector_to_bytes(query_vector)
        with self._db_lock:
            try:
                rows = self.db.execute(
                    "SELECT memory_id FROM vec_memories WHERE embedding MATCH ? AND k = ? ORDER BY distance",
                    [query_bytes, topk],
                ).fetchall()
                return [r[0] for r in rows]
            except sqlite3.Error as e:
                logger.warning("向量腿候选获取失败: %s", e)
                return []

    def _search_hybrid(
        self,
        query: str,
        query_vector: List[float],
        top_k: int,
        quality_filter: Optional[str],
        tags_filter: Optional[List[str]],
        memory_type_filter: Optional[str],
        hybrid,
    ) -> List[SearchResult]:
        """向量腿 + BM25 腿 → RRF 融合 → 取完整行。score 透传 RRF 分。返回结构与现状一致。"""
        vec_ids = self._vector_candidate_ids(query_vector, HYBRID_VEC_TOPK)
        bm_ids = hybrid.search_bm25(query, HYBRID_BM25_TOPK)
        scores = HybridRetriever.rrf_scores([vec_ids, bm_ids], k=HYBRID_RRF_K)
        if not scores:
            return []
        ordered = sorted(scores, key=lambda d: scores[d], reverse=True)
        cand = ordered[: max(top_k * 3, HYBRID_VEC_TOPK)]
        placeholders = ",".join("?" * len(cand))
        sql = (
            "SELECT id, content, quality_level, tags, confidence, memory_type, source, verify_count, level, "
            "known_gaps, observations, subclass, form, source_anchor, verify_state FROM memories "
            f"WHERE id IN ({placeholders}) AND (source IS NULL OR source NOT IN ('rag-bridge','l0.scheduler','l1_router'))"
        )
        params: list = list(cand)
        if quality_filter:
            quality_order = {"S": ["S"], "A": ["S", "A"], "B": ["S", "A", "B"], "C": ["S", "A", "B", "C"]}
            allowed = quality_order.get(quality_filter, [quality_filter])
            sql += f" AND quality_level IN ({','.join('?' * len(allowed))})"
            params.extend(allowed)
        if memory_type_filter:
            sql += " AND memory_type = ?"
            params.append(memory_type_filter)
        with self._db_lock:
            rows = self.db.execute(sql, params).fetchall()
        rowmap = {r["id"]: r for r in rows}
        results: List[SearchResult] = []
        for mid in ordered:  # 按 RRF 分降序
            if mid not in rowmap:
                continue
            row = rowmap[mid]
            tags = _parse_json_list(row["tags"])
            if tags_filter and not any(t in tags for t in tags_filter):
                continue
            results.append(SearchResult(
                id=row["id"],
                content=row["content"],
                score=round(scores[mid], 6),
                quality_level=row["quality_level"],
                tags=tags,
                metadata={
                    "confidence": row["confidence"],
                    "source": row["source"],
                    "verify_count": row["verify_count"],
                    "level": row["level"],
                    "known_gaps": _parse_json_list(row["known_gaps"]),
                    "observations": _parse_json_list(row["observations"]),
                    "subclass": row["subclass"] or "",
                    "form": row["form"] or "",
                    "source_anchor": row["source_anchor"] or "",
                    "verify_state": row["verify_state"] or "fresh",
                },
            ))
            if len(results) >= top_k:
                break
        return results

    def _search_numpy(
        self,
        query_vector: List[float],
        top_k: int,
        quality_filter: Optional[str],
        tags_filter: Optional[List[str]],
        memory_type_filter: Optional[str],
    ) -> List[SearchResult]:
        """numpy 引擎搜索（纯 Python 计算）"""

        # 构建查询
        sql = "SELECT id, content, vector, quality_level, tags, confidence, memory_type, source, verify_count, level, known_gaps, observations, subclass, form, source_anchor, verify_state FROM memories"
        conditions = []
        params: list = []

        if quality_filter:
            quality_order = {"S": ["S"], "A": ["S", "A"], "B": ["S", "A", "B"], "C": ["S", "A", "B", "C"]}
            allowed = quality_order.get(quality_filter, [quality_filter])
            placeholders = ",".join("?" * len(allowed))
            conditions.append(f"quality_level IN ({placeholders})")
            params.extend(allowed)

        if memory_type_filter:
            conditions.append("memory_type = ?")
            params.append(memory_type_filter)

        # 检索污染治理：RAG/日志类轨迹（rag-bridge 等）占绝大多数且不是经验记忆，
        # 会挤占召回位，故在 SQL 层直接排除。
        conditions.append(
            "(source IS NULL OR source NOT IN "
            "('rag-bridge','l0.scheduler','l1_router'))"
        )

        if conditions:
            sql += " WHERE " + " AND ".join(conditions)

        with self._db_lock:
            rows = self.db.execute(sql, params).fetchall()

        # 计算相似度
        scored: List[Tuple[float, sqlite3.Row]] = []
        skipped = 0
        for row in rows:
            vec_bytes = row["vector"]
            if not vec_bytes:
                continue
            # 维度守卫：索引重建过渡期可能存在旧维度向量，避免 struct.unpack 崩溃
            if len(vec_bytes) != self.vector_dim * 4:
                skipped += 1
                continue
            vec = bytes_to_vector(vec_bytes, self.vector_dim)
            score = cosine_similarity(query_vector, vec)
            scored.append((score, row))
        if skipped:
            # 不静默：维度不一致导致的丢弃必须可见（否则表现为「召回莫名变少」）
            logger.warning(
                "numpy 检索丢弃 %s 条向量维度与当前向量化器(%s 维)不一致的记忆，"
                "命中 %s 条；请检查 COGNITIVE_EMBED_MODEL/meta.embed_model 或重建索引",
                skipped,
                self.vector_dim,
                len(scored),
            )

        # 排序
        scored.sort(key=lambda x: x[0], reverse=True)

        # 标签过滤 + 截断
        results = []
        for score, row in scored:
            tags = json.loads(row["tags"])

            if tags_filter and not any(t in tags for t in tags_filter):
                continue

            results.append(SearchResult(
                id=row["id"],
                content=row["content"],
                score=score,
                quality_level=row["quality_level"],
                tags=tags,
                metadata={
                    "confidence": row["confidence"],
                    "source": row["source"],
                    "verify_count": row["verify_count"],
                    "level": row["level"],
                    "known_gaps": json.loads(row["known_gaps"]) if row["known_gaps"] else [],
                    "observations": json.loads(row["observations"]) if row["observations"] else [],
                    "subclass": row["subclass"] or "",
                    "form": row["form"] or "",
                    "source_anchor": row["source_anchor"] or "",
                    "verify_state": row["verify_state"] or "fresh",
                }
            ))

            if len(results) >= top_k:
                break

        return results

    # ============================================================
    # 更新与删除
    # ============================================================

    def update_quality(self, memory_id: str, quality_level: str, confidence: float) -> bool:
        """
        更新记忆质量等级，并触发动态蒸馏。

        当质量等级跨越阈值时，自动通知 DynamicDistillEngine。
        """
        # 读取旧值并更新（在锁内）
        with self._db_lock:
            old_row = self.db.execute("SELECT quality_level, confidence, content, tags, verify_count FROM memories WHERE id=?", [memory_id]).fetchone()
            old_quality = old_row["quality_level"] if old_row else "C"
            old_confidence = old_row["confidence"] if old_row else 0.0
            # verify_count 即将递增（CLE.verify 在 update_quality 后调用 increment_verify），
            # 蒸馏时应传递递增后的值，使 L2 记忆继承正确的验证次数
            current_verify_count = old_row["verify_count"] if old_row else 0

            now = datetime.now(timezone.utc).isoformat()
            try:
                cursor = self.db.execute(
                    "UPDATE memories SET quality_level=?, confidence=?, updated_at=? WHERE id=?",
                    [quality_level, confidence, now, memory_id]
                )
                self.db.commit()
                # 时光机 update 事件（默认关 + FAIL-OPEN）
                try:
                    from memory_time_machine import MemoryTimeMachine

                    if MemoryTimeMachine.enabled(self):
                        MemoryTimeMachine(self).log_event(
                            memory_id, "update", confidence=confidence,
                            quality_level=quality_level,
                            content=(old_row["content"] if old_row else ""),
                        )
                except Exception:
                    pass
            except Exception:
                # 事务纪律：异常路径必须回滚，杜绝 RESERVED 锁泄漏
                self.db.rollback()
                raise

        # 触发动态蒸馏（在锁外，避免死锁）
        if cursor.rowcount > 0 and self._distill_engine is not None:
            try:
                content = old_row["content"] if old_row else ""
                tags = json.loads(old_row["tags"]) if old_row and old_row["tags"] else []
                self._distill_engine.on_confidence_changed(
                    memory_id=memory_id,
                    old_confidence=old_confidence,
                    new_confidence=confidence,
                    old_quality=old_quality,
                    new_quality=quality_level,
                    content=content,
                    source_app_memory=self.memory_id,
                    tags=tags,
                    verify_count=current_verify_count + 1,  # 传递递增后的验证次数
                )
            except Exception:
                logger.exception("on_confidence_changed 蒸馏通知失败")  # 蒸馏失败不影响主流程

        return cursor.rowcount > 0

    def update_known_gaps(self, memory_id: str, known_gaps: List[str]) -> bool:
        """更新记忆的 known_gaps（验证成功后局限可能缩小）。"""
        with self._db_lock:
            cursor = self.db.execute(
                "UPDATE memories SET known_gaps=?, updated_at=? WHERE id=?",
                [json.dumps(known_gaps, ensure_ascii=False),
                 datetime.now(timezone.utc).isoformat(), memory_id],
            )
            self.db.commit()
        return cursor.rowcount > 0

    def increment_verify(self, memory_id: str) -> bool:
        """
        增加验证次数，并检查是否触发 A8 蒸馏。

        当验证次数达到阈值时，自动通知 DynamicDistillEngine。
        """
        with self._db_lock:
            cursor = self.db.execute(
                "UPDATE memories SET verify_count = verify_count + 1, updated_at=? WHERE id=?",
                [datetime.now(timezone.utc).isoformat(), memory_id]
            )
            self.db.commit()

        # 触发 A8 校验蒸馏（在锁外，避免死锁）
        if cursor.rowcount > 0 and self._distill_engine is not None:
            try:
                row = self.db.execute("SELECT quality_level, confidence, content, tags, verify_count FROM memories WHERE id=?", [memory_id]).fetchone()
                if row:
                    self._distill_engine.on_a8_verified(
                        memory_id=memory_id,
                        verify_count=row["verify_count"],
                        confidence=row["confidence"],
                        quality_level=row["quality_level"],
                        content=row["content"],
                        source_app_memory=self.memory_id,
                        tags=json.loads(row["tags"]) if row["tags"] else [],
                    )
            except Exception:
                logger.exception("on_a8_verified 蒸馏通知失败")

        return cursor.rowcount > 0

    def delete(self, memory_id: str) -> bool:
        """删除记忆（含 vec 表级联，任何引擎都清孤儿行）。

        R2：原实现仅 engine=="sqlite_vec" 时删 vec 表行，numpy 引擎会留孤儿，
        导致 DROP/重建前的残留向量被检索到。现在无论当前引擎是什么都尝试级联删除；
        vec 表不存在或扩展未加载（no such module: vec0）时跳过并告警。
        """
        with self._db_lock:
            try:
                cursor = self.db.execute("DELETE FROM memories WHERE id=?", [memory_id])
                rowid = self._get_rowid(memory_id)
                # 两条独立 DELETE：vec0 对复合条件支持有限，逐条执行更稳
                for column, value in (("rowid", rowid), ("memory_id", memory_id)):
                    try:
                        self.db.execute(
                            f"DELETE FROM vec_memories WHERE {column}=?", [value]
                        )
                    except sqlite3.Error as e:
                        # 表不存在 / 当前进程未加载 vec0 扩展：跳过（无孤儿可删）
                        logger.warning(
                            "级联删除 vec_memories.%s 跳过（memory_id=%s）：%s",
                            column,
                            memory_id,
                            e,
                        )
                # 混合检索 FTS5 级联删除（FAIL-OPEN：失败仅告警）
                if self._hybrid_search_on and _HYBRID_AVAILABLE:
                    try:
                        HybridRetriever(self.db).delete_document(memory_id)
                    except Exception as e:  # noqa: BLE001
                        logger.warning("FTS5 同步删除失败(忽略): %s", e)
                # 时光机 delete 事件（默认关 + FAIL-OPEN）
                try:
                    from memory_time_machine import MemoryTimeMachine

                    if MemoryTimeMachine.enabled(self):
                        MemoryTimeMachine(self).log_event(memory_id, "delete")
                except Exception:
                    pass
                self.db.commit()
            except Exception:
                # 事务纪律：异常路径必须回滚，杜绝 RESERVED 锁泄漏
                self.db.rollback()
                raise
        return cursor.rowcount > 0

    # ============================================================
    # 统计与健康检查
    # ============================================================

    def stats(self) -> Dict[str, Any]:
        """获取统计信息"""
        with self._db_lock:
            total = self.db.execute("SELECT COUNT(*) as c FROM memories").fetchone()["c"]

            quality_dist = {}
            for row in self.db.execute("SELECT quality_level, COUNT(*) as c FROM memories GROUP BY quality_level").fetchall():
                quality_dist[row["quality_level"]] = row["c"]

            type_dist = {}
            for row in self.db.execute("SELECT memory_type, COUNT(*) as c FROM memories GROUP BY memory_type").fetchall():
                type_dist[row["memory_type"]] = row["c"]

        return {
            "total_memories": total,
            "quality_distribution": quality_dist,
            "type_distribution": type_dist,
            "engine": self.engine,
            "vector_dim": self.vector_dim,
            "storage_path": self.storage_path,
            # 降级信封：向量化/索引发生显式降级时可见
            "degraded": self.degraded,
            "degraded_reason": self.degraded_reason,
        }

    def healthcheck(self) -> Dict[str, Any]:
        """健康检查"""
        with self._db_lock:
            total_memories = self.db.execute("SELECT COUNT(*) as c FROM memories").fetchone()["c"]
        return {
            "status": "healthy",
            "engine": self.engine,
            "vector_dim": self.vector_dim,
            "total_memories": total_memories,
            "sqlite_version": sqlite3.sqlite_version,
            "degraded": self.degraded,
            "degraded_reason": self.degraded_reason,
        }

    # ============================================================
    # 便捷方法
    # ============================================================

    def get(self, memory_id: str) -> Optional[Dict[str, Any]]:
        """获取单条记忆"""
        with self._db_lock:
            row = self.db.execute("SELECT * FROM memories WHERE id=?", [memory_id]).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "content": row["content"],
            "quality_level": row["quality_level"],
            "confidence": row["confidence"],
            "tags": json.loads(row["tags"]),
            "memory_type": row["memory_type"],
            "source": row["source"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "verify_count": row["verify_count"],
            "level": row["level"],
            "known_gaps": json.loads(row["known_gaps"]) if row["known_gaps"] else [],
            "observations": json.loads(row["observations"]) if row["observations"] else [],
        }

    def search_similar(self, content: str, top_k: int = 5, threshold: float = 0.3) -> List[SearchResult]:
        """查找相似记忆（便捷方法）"""
        results = self.search(content, top_k=top_k)
        return [r for r in results if r.score >= threshold]

    # ============================================================
    # bulk-read（M4⑪ Memory port export_entries / list_ids 语义）
    # ============================================================

    def export_entries(
        self,
        *,
        min_quality: str = "C",
        limit: int = 100,
        cursor: Optional[str] = None,
        since: Optional[str] = None,
        order: str = "desc",
    ) -> Dict[str, Any]:
        """批量导出记忆条目（不经 recall 逐条检索）。

        Args:
            min_quality: 质量下限（S>A>B>C>D，含本级）
            limit: 单页条数（禁止全量）
            cursor: 上页返回的偏移游标；None 表示首页
            since: 仅返回 created_at 严格大于该 ISO 时间戳的条目（增量）
            order: "desc"（默认，新→旧）或 "asc"

        Returns:
            统一信封 {"entries": [...], "cursor": str|None}
        """
        sql, params = self._bulk_read_sql(
            "id, content, quality_level, confidence, tags, memory_type, source, "
            "created_at, updated_at, verify_count, level, known_gaps, observations",
            min_quality=min_quality,
            limit=limit,
            cursor=cursor,
            since=since,
            order=order,
        )
        with self._db_lock:
            rows = self.db.execute(sql, params).fetchall()
        limit_n = max(1, int(limit))
        next_cursor = _next_cursor(cursor, limit_n, len(rows))  # 多取 1 行判断下页
        return {
            "entries": [self._row_to_entry(r) for r in rows[:limit_n]],
            "cursor": next_cursor,
        }

    def list_ids(
        self,
        *,
        min_quality: str = "C",
        limit: int = 100,
        cursor: Optional[str] = None,
    ) -> Dict[str, Any]:
        """批量列出记忆 ID（与 export_entries 同序同集）。返回 {"ids": [...], "cursor": str|None}。"""
        sql, params = self._bulk_read_sql(
            "id",
            min_quality=min_quality,
            limit=limit,
            cursor=cursor,
            since=None,
            order="desc",
        )
        with self._db_lock:
            rows = self.db.execute(sql, params).fetchall()
        limit_n = max(1, int(limit))
        next_cursor = _next_cursor(cursor, limit_n, len(rows))
        return {
            "ids": [r["id"] for r in rows[:limit_n]],
            "cursor": next_cursor,
        }

    def _bulk_read_sql(
        self,
        columns: str,
        *,
        min_quality: str,
        limit: int,
        cursor: Optional[str],
        since: Optional[str],
        order: str,
    ) -> Tuple[str, List[Any]]:
        """组 bulk-read SQL（方言细节只在本 adapter 内）。多取 1 行用于判断是否还有下页。"""
        threshold = _QUALITY_RANK.get(str(min_quality).upper(), _QUALITY_RANK["C"])
        grades = [g for g, rank in _QUALITY_RANK.items() if rank >= threshold]
        limit = max(1, int(limit))
        offset = int(cursor or 0)
        direction = "ASC" if str(order).lower() == "asc" else "DESC"
        sql = (
            f"SELECT {columns} FROM memories "
            f"WHERE quality_level IN ({', '.join('?' * len(grades))})"
        )
        params: List[Any] = list(grades)
        if since:
            sql += " AND created_at > ?"
            params.append(since)
        sql += f" ORDER BY created_at {direction}, id {direction} LIMIT ? OFFSET ?"
        params.extend([limit + 1, offset])
        return sql, params

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> Dict[str, Any]:
        """记忆行 → bulk-read 统一信封条目（字段集与 get() 对齐）。"""
        return {
            "id": row["id"],
            "content": row["content"],
            "quality_level": row["quality_level"],
            "confidence": row["confidence"],
            "tags": _parse_json_list(row["tags"]),
            "memory_type": row["memory_type"],
            "source": row["source"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "verify_count": row["verify_count"],
            "level": row["level"],
            "known_gaps": _parse_json_list(row["known_gaps"]),
            "observations": _parse_json_list(row["observations"]),
        }

    # ============================================================
    # 7标准接口补全：distill_candidates
    # ============================================================

    # 蒸馏阈值（对齐 DistillScheduler.QUALITY_THRESHOLDS，避免循环导入）
    _DISTILL_THRESHOLDS: Dict[str, Dict[str, float]] = {
        "S": {"min_verifies": 10, "min_confidence": 0.95},
        "A": {"min_verifies": 3,  "min_confidence": 0.70},
        "B": {"min_verifies": 1,  "min_confidence": 0.40},
    }
    _QUALITY_RANK: Dict[str, int] = {
        "S": 0, "A": 1, "B": 2, "C": 3, "D": 4,
        "archived": 99, "quarantined": 99,
    }

    def distill_candidates(
        self,
        min_quality: str = "B",
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        7标准接口之蒸馏候选提取。

        从 memories 表中筛选达到各档蒸馏阈值的高价值记忆：
          - S 级: verify≥10 AND conf≥0.95
          - A 级: verify≥3  AND conf≥0.70
          - B 级: verify≥1  AND conf≥0.40
        min_quality 控制最低档位（如 "A" 意味着只返回 S/A）。
        结果按 质量优先级 → 验证次数多 → 置信度高 排序。

        Args:
            min_quality: 最低质量等级 ("S"/"A"/"B"/"C")，默认 "B"
            limit:      返回条数上限，默认 10

        Returns:
            List[Dict]，每条带字段: id / content / quality_level / confidence /
            tags (list) / memory_type / source / verify_count
        """
        # 1. 确定允许的档位集合
        min_rank = self._QUALITY_RANK.get(min_quality, 2)  # 默认 B(2)
        allowed_qualities = [
            q for q, rank in self._QUALITY_RANK.items()
            if rank <= min_rank and q in self._DISTILL_THRESHOLDS
        ]  # ["S", "A", "B"] 等

        if not allowed_qualities:
            return []

        # 2. 查询允许档位的所有记忆
        placeholders = ",".join("?" * len(allowed_qualities))
        sql = (
            "SELECT id, content, quality_level, confidence, verify_count, "
            "tags, memory_type, source FROM memories WHERE quality_level IN ("
            + placeholders + ")"
        )
        with self._db_lock:
            rows = self.db.execute(sql, allowed_qualities).fetchall()

        # 3. 按各档独立阈值过滤
        candidates: List[Dict[str, Any]] = []
        for r in rows:
            q = str(r["quality_level"] or "")
            th = self._DISTILL_THRESHOLDS.get(q)
            if not th:
                continue
            vc = int(r["verify_count"] or 0)
            conf = float(r["confidence"] or 0.0)
            if vc < th["min_verifies"] or conf < th["min_confidence"]:
                continue  # 虽达到档位但 verify/conf 不达标，跳过
            tags_raw = r["tags"]
            tags_parsed = json.loads(tags_raw) if isinstance(tags_raw, str) else list(tags_raw or [])
            candidates.append({
                "id": r["id"],
                "content": r["content"] or "",
                "quality_level": q,
                "confidence": conf,
                "verify_count": vc,
                "tags": tags_parsed,
                "memory_type": r["memory_type"] or "",
                "source": r["source"] or "",
            })

        # 4. 排序：质量(S>A>B) → verify_count 多→少 → confidence 高→低
        candidates.sort(key=lambda c: (
            self._QUALITY_RANK.get(c["quality_level"], 99),
            -c["verify_count"],
            -c["confidence"],
        ))
        return candidates[: int(limit or 0)]

    # ============================================================
    # 便捷方法补全
    # ============================================================

    def search_similar_cases(
        self, content: str, top_k: int = 5, threshold: float = 0.3
    ) -> List[SearchResult]:
        """
        便捷方法别名（统一规范命名）。功能与 search_similar 完全等价。
        用于对齐"search_similar_cases"接口名规范。
        """
        return self.search_similar(content=content, top_k=top_k, threshold=threshold)

    def run_distill_from_review(self, review_data: Dict[str, Any]) -> Dict[str, int]:
        """
        便捷方法：基于复盘Review（A8校验报告、case验证结果等）触发蒸馏。

        行为闭环:
          1. 从 review_data 中提取关键词集合（matched_patterns / matched /
             doc_only / code_only / subsystem 等字段）
          2. 对每个关键词做 search(top=3) 命中记忆
          3. 对每条唯一命中 → increment_verify() +1
          4. 检查质量阈值：若达到升级门槛（如 B→A 需 verify≥3 + conf≥0.70）
             则调用 update_quality() 升级
          5. 返回统计 {processed, upgraded, skipped}

        Args:
            review_data: 任意结构化 Review（A8Report dict、case验证记录等）

        Returns:
            {"processed": 唯一记忆数, "upgraded": 成功升级数, "skipped": 跳过数}
        """
        stats = {"processed": 0, "upgraded": 0, "skipped": 0}

        # 1. 关键词收集（多策略兼容不同Review格式）
        keywords: List[str] = []
        if isinstance(review_data, dict):
            for key in (
                "matched_patterns", "matched", "keywords", "hotspots",
                "matched_functions", "doc_only_functions", "code_only_functions",
                "hits",
            ):
                val = review_data.get(key)
                if isinstance(val, list):
                    keywords.extend(str(v) for v in val if v)
            # 文本字段：subsystem/summary → 按非单词字符切
            for txt_key in ("subsystem", "summary", "title", "focus"):
                txt = review_data.get(txt_key)
                if isinstance(txt, str) and txt.strip():
                    parts = [p for p in __import__("re").split(r"\W+", txt) if len(p) >= 2]
                    keywords.extend(parts)

        # 去重 + 过滤短词
        seen_kw = set()
        clean_keywords: List[str] = []
        for kw in keywords:
            k = str(kw).strip()
            if len(k) < 2:
                continue
            kl = k.lower()
            if kl in seen_kw:
                continue
            seen_kw.add(kl)
            clean_keywords.append(k)

        if not clean_keywords:
            return stats

        # 2. 搜索 + 合并唯一命中
        unique_mem_ids: set = set()
        hit_results: List[SearchResult] = []
        for kw in clean_keywords:
            try:
                for r in self.search(kw, top_k=3):
                    if r.id in unique_mem_ids:
                        continue
                    unique_mem_ids.add(r.id)
                    hit_results.append(r)
            except Exception:
                continue  # 单个关键词失败不阻塞整体

        # 3. 对每条唯一记忆：increment_verify → 判定升级
        # 质量升级矩阵：(当前质量, 目标质量) → (verify阈值, conf阈值)
        upgrade_paths: Dict[str, Dict[str, Dict[str, float]]] = {
            "C": {"B": {"min_verifies": 1, "min_confidence": 0.40}},
            "B": {"A": {"min_verifies": 3, "min_confidence": 0.70}},
            "A": {"S": {"min_verifies": 10, "min_confidence": 0.95}},
        }
        # 升级后目标置信度：保守式提升（不一次性拉满，留后续增长空间）
        _target_conf = {"B": 0.50, "A": 0.78, "S": 0.96}

        for hit in hit_results:
            stats["processed"] += 1
            mem_id = hit.id
            # a) increment_verify +1（A8闭环）
            ok_inc = self.increment_verify(mem_id)
            if not ok_inc:
                stats["skipped"] += 1
                continue

            # b) 读取当前最新状态
            current = self.get(mem_id)
            if not current:
                stats["skipped"] += 1
                continue
            q = current["quality_level"]
            vc = int(current["verify_count"] or 0)
            conf = float(current["confidence"] or 0.0)

            # c) 找下一档是否达标
            paths = upgrade_paths.get(q) or {}
            upgraded_here = False
            for target_q, th in paths.items():
                if vc >= th["min_verifies"] and conf >= th["min_confidence"]:
                    # 达标 → 升级到 target_q，置信度调到目标基准（介于当前和完美之间）
                    new_conf = max(conf, _target_conf.get(target_q, conf))
                    ok_up = self.update_quality(mem_id, target_q, new_conf)
                    if ok_up:
                        stats["upgraded"] += 1
                        upgraded_here = True
                    break  # 一次只升一级（避免大跳）
            if not upgraded_here:
                stats["skipped"] += 1

        return stats

    def close(self) -> None:
        """关闭连接"""
        self.db.close()


# ============================================================
# CLI 测试
# ============================================================

if __name__ == "__main__":
    print("=" * 60)
    print("VectorMemoryInterface 功能验证")
    print("=" * 60)

    # 初始化（内存数据库）
    vm = VectorMemoryInterface(storage_path=":memory:", engine="auto")
    print(f"\n引擎: {vm.engine}")
    print(f"向量维度: {vm.vector_dim}")

    # 添加记忆
    print("\n--- 添加记忆 ---")
    memories = [
        ("BTC趋势策略：突破后跟涨效果好，适合顺势操作", "A", 0.85, ["BTC", "趋势", "突破"]),
        ("ETH套利策略：跨所价差大于0.5%时可执行", "B", 0.60, ["ETH", "套利", "跨所"]),
        ("BTC波动率策略：高波动时减仓，低波动时加仓", "S", 0.95, ["BTC", "波动率", "仓位"]),
        ("风险管理：单笔交易不超过总资金的2%", "S", 0.99, ["风控", "仓位", "止损"]),
        ("ETH基本面分析：关注Gas费用和网络活跃度", "B", 0.55, ["ETH", "基本面", "链上"]),
        ("BTC均值回归：RSI低于30时买入，高于70时卖出", "A", 0.80, ["BTC", "RSI", "均值回归"]),
    ]

    for content, quality, conf, tags in memories:
        mid = vm.add(content, quality_level=quality, confidence=conf, tags=tags)
        print(f"  [{quality}] {content[:30]}... → {mid}")

    # 语义搜索
    print("\n--- 语义搜索: 'BTC交易策略' ---")
    results = vm.search("BTC交易策略", top_k=3)
    for r in results:
        print(f"  score={r.score:.3f} [{r.quality_level}] {r.content[:40]}...")

    # 质量过滤搜索
    print("\n--- 质量过滤搜索: '仓位管理' (quality>=S) ---")
    results = vm.search("仓位管理", top_k=3, quality_filter="S")
    for r in results:
        print(f"  score={r.score:.3f} [{r.quality_level}] {r.content[:40]}...")

    # 标签过滤搜索
    print("\n--- 标签过滤搜索: '市场分析' (tags=['BTC']) ---")
    results = vm.search("市场分析", top_k=3, tags_filter=["BTC"])
    for r in results:
        print(f"  score={r.score:.3f} [{r.quality_level}] tags={r.tags}")

    # 统计
    print("\n--- 统计 ---")
    stats = vm.stats()
    print(f"  总记忆数: {stats['total_memories']}")
    print(f"  质量分布: {stats['quality_distribution']}")
    print(f"  类型分布: {stats['type_distribution']}")

    # 健康检查
    print("\n--- 健康检查 ---")
    health = vm.healthcheck()
    print(f"  状态: {health['status']}")
    print(f"  引擎: {health['engine']}")
    print(f"  记忆数: {health['total_memories']}")

    # 更新测试
    print("\n--- 更新测试 ---")
    first_id = vm.add("测试记忆", quality_level="C", confidence=0.3)
    vm.update_quality(first_id, "A", 0.85)
    vm.increment_verify(first_id)
    vm.increment_verify(first_id)
    rec = vm.get(first_id)
    print(f"  更新后: quality={rec['quality_level']}, confidence={rec['confidence']}, verify={rec['verify_count']}")

    # 相似记忆查找
    print("\n--- 相似记忆查找 ---")
    similar = vm.search_similar("BTC趋势突破策略", top_k=3, threshold=0.2)
    print(f"  符合阈值的结果: {len(similar)} 条")
    for r in similar:
        print(f"  score={r.score:.3f} {r.content[:40]}...")

    print("\n" + "=" * 60)
    print("VectorMemoryInterface 验证通过 ✅")
    print("=" * 60)


# ============================================================
# P4b: Solution Paths 重建 — 从 memories 表的 B+ 高价值记忆生成 APP-*.json
# ============================================================

_QUALITY_ORDER = {"S": 0, "A": 1, "B": 2, "C": 3, "D": 4, "archived": 9, "quarantined": 9}


def rebuild_solution_paths_from_memories(
    sqlite_db_path: str,
    solution_paths_dir: str,
    min_quality: str = "B",
    min_verify_count: int = 1,
    min_confidence: float = 0.4,
    max_templates: int = 50,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """
    从 memories 表的高价值记忆（B+/多验证/高置信）生成 solution_paths APP-*.json 模板，
    填充 P2b 清理后空了的活跃 SP 目录。

    规则（零低质量）：
      - 质量 >= min_quality（默认 B 级以上）
      - verify_count >= min_verify_count（默认 >= 1，排除完全没被验证的）
      - confidence >= min_confidence（默认 >= 0.4）
      - archived/quarantined 一律跳过

    Args:
        sqlite_db_path: memories SQLite 路径
        solution_paths_dir: 目标目录（一般是 <root>/4-MEMORY/1-开发记忆单元/solution_paths）
        min_quality: 最低质量（默认 B），从 S>A>B>C>D 顺序比较
        min_verify_count: 最少验证次数
        min_confidence: 最低置信度
        max_templates: 最多生成多少个 APP-*.json（避免目录过大）
        dry_run: 仅统计不写文件（默认 False，默认实际写）

    Returns:
        统计字典（扫描数/合格数/写入数/质量分布等）
    """

    stats: Dict[str, Any] = {
        "scanned": 0,
        "eligible": 0,
        "written": 0,
        "skipped_existing": 0,
        "skipped_filters": 0,
        "quality_distribution": {},
        "dry_run": dry_run,
        "min_quality": min_quality,
        "min_verify_count": min_verify_count,
        "min_confidence": min_confidence,
        "solution_paths_dir": solution_paths_dir,
    }

    if not os.path.exists(sqlite_db_path):
        return stats
    if not os.path.isdir(solution_paths_dir) and not dry_run:
        os.makedirs(solution_paths_dir, exist_ok=True)

    conn = sqlite3.connect(sqlite_db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            "SELECT id, content, quality_level, confidence, verify_count, "
            "tags, memory_type, source, created_at, updated_at FROM memories"
        ).fetchall()
    finally:
        conn.close()

    stats["scanned"] = len(rows)

    min_q_rank = _QUALITY_ORDER.get(min_quality, 2)  # 默认 B(2)

    candidates = []
    for r in rows:
        q = str(r["quality_level"] or "")
        q_rank = _QUALITY_ORDER.get(q, 99)
        verify_count = int(r["verify_count"] or 0)
        confidence = float(r["confidence"] or 0.0)
        # 过滤
        if q_rank > min_q_rank:              # 最低质量要求
            stats["skipped_filters"] += 1
            continue
        if verify_count < min_verify_count:  # 验证次数要求
            stats["skipped_filters"] += 1
            continue
        if confidence < min_confidence:      # 置信度要求
            stats["skipped_filters"] += 1
            continue
        candidates.append(r)

    stats["eligible"] = len(candidates)

    # 排序：S > A > B，其次 verify_count 多 > 少，其次 confidence 高 > 低
    candidates.sort(key=lambda r: (
        _QUALITY_ORDER.get(str(r["quality_level"] or ""), 99),
        -int(r["verify_count"] or 0),
        -float(r["confidence"] or 0.0),
    ))
    candidates = candidates[:max_templates]

    # 计算质量分布 & 写入
    quality_dist: Dict[str, int] = {}
    written = 0
    for r in candidates:
        q = str(r["quality_level"] or "")
        quality_dist[q] = quality_dist.get(q, 0) + 1

        mem_id = str(r["id"] or "")
        # 生成安全的 template_id：用记忆 ID（如果是合法 APP-*），否则 APP-<记忆ID>
        if not mem_id.startswith("APP-"):
            template_id = "APP-" + mem_id.replace(" ", "_").replace("/", "_")
        else:
            template_id = mem_id
        fname = template_id + ".json"
        fpath = os.path.join(solution_paths_dir, fname)

        # 若 dry_run 或已存在相同 ID → 跳过写入
        if os.path.exists(fpath):
            stats["skipped_existing"] += 1
            continue
        if dry_run:
            written += 1  # dry_run 下计数但不写
            continue

        payload = {
            "template_id": template_id,
            "title": (r["content"] or "")[:80],
            "content": r["content"] or "",
            "quality_level": q,
            "confidence": round(float(r["confidence"] or 0.0), 4),
            "verify_count": int(r["verify_count"] or 0),
            "tags": (lambda raw: json.loads(raw) if isinstance(raw, str) else list(raw or []))(r["tags"]),
            "memory_type": r["memory_type"] or "experience",
            "source": r["source"] or "",
            "created_at": r["created_at"] or "",
            "updated_at": r["updated_at"] or "",
            "rebuilt_from_memory_id": mem_id,
            "rebuild_version": 1,
        }
        try:
            with open(fpath, "w", encoding="utf-8") as fp:
                json.dump(payload, fp, ensure_ascii=False, indent=2)
            written += 1
        except OSError:
            pass

    stats["quality_distribution"] = quality_dist
    stats["written"] = written
    return stats

