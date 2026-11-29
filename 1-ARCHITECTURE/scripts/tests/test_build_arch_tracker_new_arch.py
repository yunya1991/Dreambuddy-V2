"""新架构（三层三链 + 域归档）开发进度采集器的 RED→GREEN 测试。

断言：生成器能实测 SPEC v0.3 定义的 M0–M3 治理落地状态、61 域 domain.yaml
覆盖、契约/AGENTS 登记、新架构运行体代码体量、层×链矩阵，并把结果挂到
collect_metrics()["new_arch"]，最终进入 data.js 载荷。

只断言结构契约与稳定值；易随落地推进而变化的精确数字（如 covered 计数）
不断言固定值，避免与 wiki 22→16 同类的漂移维护负担。
"""

import json
import os
import sys

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
SCRIPTS_DIR = os.path.dirname(TESTS_DIR)
sys.path.insert(0, SCRIPTS_DIR)

import build_arch_tracker as bat  # noqa: E402

# ── 目标目录契约（SPEC v0.3 §7）────────────────────────────────


def test_new_arch_domain_catalog_has_62_domains():
    """目标域名录 = 62 个域（L0 13 + L1 23 + L2 14 + 混合 3 + 横切 9，含新增 60）。"""
    cat = bat.NEW_ARCH_DOMAIN_CATALOG
    assert len(cat) == 62
    layers = {}
    for d in cat:
        assert d["domain_id"], "每个域必须有 domain_id"
        assert d["layer"] in {"L0", "L1", "L2", "cross"}
        assert d["primary_chain"] in {"trade", "product", "training", "cross"}
        layers[d["layer"]] = layers.get(d["layer"], 0) + 1
    # 混合域（11/23/48）按主层计入：L0 13+1=14，L1 23+2=25，L2 14，cross 8+1=9（60 新增）
    assert layers == {"L0": 14, "L1": 25, "L2": 14, "cross": 9}
    assert sum(layers.values()) == 62


def test_new_arch_domain_catalog_has_no_duplicate_ids():
    ids = [d["domain_id"] for d in bat.NEW_ARCH_DOMAIN_CATALOG]
    assert len(ids) == len(set(ids))


# ── M0–M3 阶段采集 ─────────────────────────────────────────────


def test_collect_new_arch_phases_structure():
    phases = bat.collect_new_arch_phases()
    assert set(phases.keys()) == {"M0", "M1", "M2", "M3"}
    for data in phases.values():
        assert "label" in data
        assert isinstance(data["total"], int) and data["total"] > 0
        assert isinstance(data["done"], int) and 0 <= data["done"] <= data["total"]
        assert len(data["items"]) == data["total"]
        for item in data["items"]:
            assert set(item.keys()) >= {"id", "label", "landed"}
            assert isinstance(item["landed"], bool)


def test_new_arch_m0_has_11_items_matching_spec():
    """SPEC §15 M0 共 11 项文件级落地物。"""
    items = bat.collect_new_arch_phases()["M0"]["items"]
    assert len(items) == 11
    ids = {i["id"] for i in items}
    assert ids == {f"M0-{n}" for n in range(1, 12)}


def test_new_arch_phases_done_equals_landed_item_count():
    for data in bat.collect_new_arch_phases().values():
        assert data["done"] == sum(1 for i in data["items"] if i["landed"])


# ── domain.yaml 覆盖 ───────────────────────────────────────────


def test_collect_new_arch_domain_yaml_structure():
    dy = bat.collect_new_arch_domain_yaml()
    assert dy["total"] == 62
    assert isinstance(dy["covered"], int) and 0 <= dy["covered"] <= 61
    assert dy["missing_count"] == dy["total"] - dy["covered"]
    assert len(dy["missing"]) == dy["missing_count"]


# ── 契约 / AGENTS ──────────────────────────────────────────────


def test_collect_new_arch_contracts_target_12():
    c = bat.collect_new_arch_contracts()
    assert c["total"] == 12
    assert isinstance(c["registered"], int) and 0 <= c["registered"] <= 12
    assert isinstance(c["manifest_exists"], bool)


def test_collect_new_arch_agents_target_8_domain():
    a = bat.collect_new_arch_agents()
    assert a["domain_total"] == 8
    assert isinstance(a["domain_done"], int) and 0 <= a["domain_done"] <= 8
    assert isinstance(a["root_agents"], bool)
    assert isinstance(a["llms_txt"], int) and a["llms_txt"] >= 0


# ── 新架构运行体代码资产 ────────────────────────────────────────


def test_collect_new_arch_code_assets_structure():
    assets = bat.collect_new_arch_code_assets()
    assert len(assets) >= 4
    names = {a["name"] for a in assets}
    # 至少覆盖核心运行体
    assert {"dreamos", "dream-harness-bridge"}.issubset(names)
    for a in assets:
        assert set(a.keys()) >= {"name", "path", "files", "lines", "tests"}
        assert isinstance(a["files"], int) and a["files"] >= 0
        assert isinstance(a["lines"], int) and a["lines"] >= 0
        assert isinstance(a["tests"], int) and a["tests"] >= 0


def test_new_arch_code_assets_dreamos_is_substantial_and_nodes_is_skeleton():
    """dreamos 是主运行体（>90K 行）；dreamos-nodes 目前是空骨架（<50 行）。"""
    assets = {a["name"]: a for a in bat.collect_new_arch_code_assets()}
    assert assets["dreamos"]["lines"] > 90_000
    assert assets["dreamos"]["tests"] > 30
    if "dreamos-nodes" in assets:
        # 空骨架信号：行数极少
        assert assets["dreamos-nodes"]["lines"] < 100


# ── 层×链矩阵 ──────────────────────────────────────────────────


def test_collect_new_arch_layer_chain_matrix_is_4x4():
    mx = bat.collect_new_arch_layer_chain_matrix()
    assert set(mx.keys()) == {"L0", "L1", "L2", "cross"}
    chains = {"trade", "product", "training", "cross"}
    total = 0
    for layer in mx.values():
        assert set(layer.keys()) == chains
        for cell in layer.values():
            assert "domains" in cell and "landed" in cell
            assert isinstance(cell["domains"], list)
            assert isinstance(cell["landed"], int)
            assert cell["landed"] <= len(cell["domains"])
            total += len(cell["domains"])
    # 矩阵覆盖全部 62 域（每域按 primary_chain 归一个单元格）
    assert total == 62


# ── L1 产品链能力地图 ──────────────────────────────────────────
# 用户 2026-11-29 澄清：L1 产品链不只是 7-产物中台 / 8-FEISHU；前端平台 tab
# （基本面/新闻/数据研究·技术图表/今日热门资产）+ 产品区（策略构建/策略管理）
# 在无大模型 API 下靠「检索 + 本地小模型意图联想」即可产出，均属 L1。


def test_l1_product_capability_map_covers_frontend_tabs():
    """L1 产品能力地图覆盖 7 个前端入口（与 navigation.ts 一致）。"""
    mp = bat.L1_PRODUCT_CAPABILITY_MAP
    assert len(mp) == 7
    labels = {m["nav_label"] for m in mp}
    assert labels == {
        "Agent 工作台",
        "基本面",
        "新闻",
        "数据研究 · 技术图表",
        "今日热门资产",
        "策略构建",
        "策略管理",
    }
    ids = [m["id"] for m in mp]
    assert len(ids) == len(set(ids))


def test_l1_product_capability_map_has_required_fields():
    for m in bat.L1_PRODUCT_CAPABILITY_MAP:
        assert set(m.keys()) >= {
            "id",
            "nav_label",
            "href",
            "capability",
            "data_source",
            "owning_domain",
            "l1_level",
            "probes",
        }
        assert m["l1_level"] in {"low", "high", "low+high"}
        assert isinstance(m["probes"], list) and m["probes"], f"{m['id']} 至少需要一个落地探针路径"


def test_collect_new_arch_l1_product_map_structure():
    mp = bat.collect_new_arch_l1_product_map()
    assert mp["total"] == 7
    assert 0 <= mp["landed"] <= mp["total"]
    assert isinstance(mp["items"], list) and len(mp["items"]) == 7
    for it in mp["items"]:
        assert set(it.keys()) >= {
            "id",
            "nav_label",
            "href",
            "capability",
            "data_source",
            "owning_domain",
            "l1_level",
            "mechanism",
            "probes_ok",
            "probes_total",
            "landed",
        }
        assert isinstance(it["landed"], bool)
        assert it["probes_ok"] <= it["probes_total"]
    # 现有 L1 产品链域只是承载产物/通知的部分，不等于全部产品能力
    assert set(mp["supporting_domains"]) == {"7-产物中台", "8-FEISHU"}


def test_l1_product_map_probes_all_exist_today():
    """当前仓库里 7 个入口的探针应全部存在（能力已在，只是看板未登记）。"""
    mp = bat.collect_new_arch_l1_product_map()
    for it in mp["items"]:
        assert it["landed"], f"{it['nav_label']} 探针缺失：{it}"


# ── L1 训练链能力地图 ──────────────────────────────────────────
# 用户 2026-11-29：L1 训练链除域级能力训练外，最核心是跨域协同
# 采集/汇总/聚合/过滤；矩阵里 L1×training 无编号域，需单列训练能力。


def test_l1_training_capability_map_has_required_fields():
    mp = bat.L1_TRAINING_CAPABILITY_MAP
    assert mp, "训练能力地图不能为空"
    ids = [m["id"] for m in mp]
    assert len(ids) == len(set(ids))
    for m in mp:
        assert set(m.keys()) >= {"id", "label", "capability", "mechanism", "owner", "probes"}
        assert isinstance(m["probes"], list) and m["probes"]


def test_collect_new_arch_l1_training_map_structure():
    mp = bat.collect_new_arch_l1_training_map()
    assert mp["total"] == len(bat.L1_TRAINING_CAPABILITY_MAP)
    assert 0 <= mp["landed"] <= mp["total"]
    assert isinstance(mp["items"], list) and len(mp["items"]) == mp["total"]
    for it in mp["items"]:
        assert set(it.keys()) >= {
            "id",
            "label",
            "capability",
            "mechanism",
            "owner",
            "probes_ok",
            "probes_total",
            "landed",
        }
        assert isinstance(it["landed"], bool)


def test_l1_training_core_cross_domain_capabilities_landed():
    """跨域协同采集/聚合/过滤/工作流（V1+V2+G3）应已落地。"""
    mp = bat.collect_new_arch_l1_training_map()
    landed_labels = {it["label"] for it in mp["items"] if it["landed"]}
    for must in ("跨域检索贯通（V1）", "联想聚合（V2）", "聚合工作流（G3）"):
        assert any(must in lbl for lbl in landed_labels), f"缺少已落地：{must}"


# ── L1 横切（cross）能力地图 ──────────────────────────────────
# L1×横切 是三条链共用的基础设施：跨域检索、统一信封/质量门禁、
# 意图注册表双端一致、只读 DAL、前端与 L1 同源。


def test_l1_cross_capability_map_has_required_fields():
    mp = bat.L1_CROSS_CAPABILITY_MAP
    assert mp, "横切能力地图不能为空"
    ids = [m["id"] for m in mp]
    assert len(ids) == len(set(ids))
    for m in mp:
        assert set(m.keys()) >= {"id", "label", "capability", "mechanism", "owner", "probes"}
        assert isinstance(m["probes"], list) and m["probes"]


def test_collect_new_arch_l1_cross_map_structure():
    mp = bat.collect_new_arch_l1_cross_map()
    assert mp["total"] == len(bat.L1_CROSS_CAPABILITY_MAP)
    assert 0 <= mp["landed"] <= mp["total"]
    assert len(mp["items"]) == mp["total"]
    for it in mp["items"]:
        assert set(it.keys()) >= {
            "id",
            "label",
            "capability",
            "mechanism",
            "owner",
            "probes_ok",
            "probes_total",
            "landed",
        }
        assert isinstance(it["landed"], bool)


def test_l1_cross_core_infra_all_landed_today():
    """横切基础设施（信封/意图注册表/只读 DAL/同源）当前均已存在。"""
    mp = bat.collect_new_arch_l1_cross_map()
    for it in mp["items"]:
        assert it["landed"], f"{it['label']} 探针缺失：{it}"


# ── 聚合与渲染接入 ──────────────────────────────────────────────


def test_stamp_asset_html_versions_any_local_js():
    """通用资产破缓存：interactions/charts/validation 等本地 js 都能打 ?v。"""
    html = (
        '<script src="assets/interactions.js"></script>'
        '<script src="assets/charts.js"></script>'
        '<script src="./assets/validation.js"></script>'
    )
    out = bat.stamp_asset_html(html, "assets/interactions.js", "aaaa1111")
    out = bat.stamp_asset_html(out, "assets/charts.js", "bbbb2222")
    out = bat.stamp_asset_html(out, "assets/validation.js", "cccc3333")
    assert "assets/interactions.js?v=aaaa1111" in out
    assert "assets/charts.js?v=bbbb2222" in out
    assert "./assets/validation.js?v=cccc3333" in out


def test_stamp_asset_html_idempotent_replaces_old_version():
    html = '<script src="assets/charts.js?v=old"></script>'
    out = bat.stamp_asset_html(html, "assets/charts.js", "new12345")
    assert out.count("assets/charts.js?v=new12345") == 1
    assert "old" not in out


def test_stamp_new_arch_html_delegates_to_generic():
    html = '<script src="assets/new_arch.js"></script>'
    out = bat.stamp_new_arch_html(html, "deadbeef")
    assert "assets/new_arch.js?v=deadbeef" in out


def test_new_arch_exposes_rust_pilot():
    """Rust 化试点跟踪项：决策 D-13=54 MERS、PyO3、planned，含实测基线与 G-LANG 前置。"""
    na = bat.collect_new_arch()
    rp = na["rust_pilot"]
    assert rp["decision_id"] == "D-13"
    assert "54" in rp["pilot"]["domain"]
    assert rp["pilot"]["method"] == "PyO3"
    assert rp["status"] == "planned"
    bl = {b["func"]: b for b in rp["baseline"]["kernels"]}
    assert rp["baseline"]["n"] == 100000
    assert bl["rolling_volatility"]["ms"] == 184.8
    assert bl["forward_returns"]["ms"] == 5.7
    assert "G-LANG" in rp["preconditions"]["gates"]
    assert any(s["phase"] == "S2" for s in rp["roadmap"])


def test_collect_metrics_exposes_new_arch():
    m = bat.collect_metrics()
    assert "new_arch" in m
    na = m["new_arch"]
    assert set(na.keys()) >= {
        "phases",
        "domain_yaml",
        "contracts",
        "agents",
        "code_assets",
        "layer_chain_matrix",
        "l1_product",
        "l1_training",
        "l1_cross",
    }


def test_render_data_js_includes_new_arch_payload():
    m = bat.collect_metrics()
    data_js = bat.render_data_js(m, [], [])
    # 能被 JS 解析出 __ARCH_DATA__，且含 new_arch
    body = data_js[data_js.index("=") + 1 :].rstrip().rstrip(";")
    payload = json.loads(body)
    assert "new_arch" in payload["metrics"]
    assert payload["metrics"]["new_arch"]["domain_yaml"]["total"] == 62


def test_new_arch_metrics_do_not_break_validation_banner():
    """new_arch 不进 DEFAULT_CLAIMED → 不触发漂移，横幅保持绿。"""
    result = bat.build()
    summary = bat.validation_summary(result["validation"])
    assert (
        summary["mismatch"] == 0
    ), f"横幅漂移了 {summary['mismatch']} 项：new_arch 不应进入声明基线"


def test_stamp_new_arch_html_is_idempotent_and_versioned():
    """new_arch.js 引用必须被 ?v=<hash> 破缓存（否则新板块因旧 JS 渲染不出）。"""
    html = '<script src="assets/new_arch.js"></script>'
    once = bat.stamp_new_arch_html(html, "abc12345")
    assert "assets/new_arch.js?v=abc12345" in once
    twice = bat.stamp_new_arch_html(once, "abc12345")
    assert twice == once  # 幂等
    # 不误伤 data.js
    assert (
        bat.stamp_new_arch_html('<script src="data.js"></script>', "x")
        == '<script src="data.js"></script>'
    )
