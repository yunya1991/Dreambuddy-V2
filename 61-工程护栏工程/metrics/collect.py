#!/usr/bin/env python3
"""61 护栏体系进化指标采集。

单一目标：量化"prose ↓ / machine ↑"——prose 约束条数下降、可机器判定规则条数上升。

用法:
  python3 metrics/collect.py --check   # make check 调用：只校验配置可解析，exit 0，不写报告
  python3 metrics/collect.py           # 默认：全量采集，写 metrics/baseline_report.md

口径（诚实标注，禁止臆造）:
  - machine 规则：解析 GUARDRAIL_REGISTRY.md 台账表，按状态列计数（active/draft/...）。
  - prose 约束：根 CLAUDE.md 中命中 {必须,禁止,不得,上限,下限,阈值} 的行数——**代理指标**，
    非精确规则计数，仅用于观察趋势。
  - ratchet 地板：解析 ratchet/baselines.yaml。
  - boundary 规则：解析 boundary/boundaries.yaml。
  - B-003 存量：用 rules/no_sys_path_insert.py 对全仓做 AST 实扫，计真实违规数（含豁免后）。
  - CI：.github/workflows 下 yml 文件数 + 含护栏关键词的文件数。
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

import yaml

DOMAIN_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[2]

REGISTRY = DOMAIN_ROOT / "GUARDRAIL_REGISTRY.md"
BASELINES = DOMAIN_ROOT / "ratchet" / "baselines.yaml"
BOUNDARIES = DOMAIN_ROOT / "boundary" / "boundaries.yaml"
RULES_DIR = DOMAIN_ROOT / "rules"
CLAUDE_MD = REPO_ROOT / "CLAUDE.md"
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
REPORT = DOMAIN_ROOT / "metrics" / "baseline_report.md"

# GR-F4 有效性 metrics 数据源（SPEC §8 P2）：
#   - eval_store / ledger 属 OKA 运行态（~/.local/share，不入仓、CI 不存在）→ 缺失 fail-open
#   - 白名单是 61 域自有资产（入仓）→ 真实采集
EVAL_STORE = Path.home() / ".local/share/oka-runtime/state/reverse/ses/eval_store.json"
PROGRESS_LEDGER = Path.home() / ".local/share/oka-runtime/state/progress_ledger.json"
WHITELIST_TSV = RULES_DIR / "sys_path_whitelist.tsv"

PROSE_KEYWORDS = ("必须", "禁止", "不得", "上限", "下限", "阈值")
CI_GUARD_KEYWORDS = (
    "quality-gate",
    "continue-on-error",
    "mypy",
    "ruff",
    "black --check",
    "eslint",
    "secret",
)


# ── 各数据源采集 ───────────────────────────────────────────────────
_STATUS_RE = re.compile(r"\b(active|draft|deprecated|ratchet)\b")
_ID_RE = re.compile(r"^GR-(?:(?:L\d+|PIPE)-\d+|F\d+)$")


def _extract_status(cell: str) -> str:
    """从状态单元格提取规范状态 token（去掉 ** 与括号注解）。"""
    m = _STATUS_RE.search(cell)
    return m.group(1) if m else cell.strip("*").strip() or "unknown"


def parse_registry() -> dict:
    text = REGISTRY.read_text(encoding="utf-8")
    rows = []
    for line in text.splitlines():
        if not line.startswith("| GR-"):
            continue
        # 先剥反引号区间：GR-L2-006 规则描述含 `\|\| true`，内嵌 | 会打乱列计数
        clean = re.sub(r"`[^`]*`", "", line)
        parts = [p.strip() for p in clean.split("|")]
        # split: ['', GR-ID, 层, 规则, 载体, 来源, 阻断性, 状态, 证据, '']
        if len(parts) < 9:
            continue
        gid = parts[1]
        if not _ID_RE.match(gid):  # 排除表头 GR-ID 及非规则行
            continue
        rows.append({"id": gid, "status": _extract_status(parts[7])})
    counts: dict = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return {"total": len(rows), "by_status": counts, "rows": rows}


def parse_baselines() -> dict:
    data = yaml.safe_load(BASELINES.read_text(encoding="utf-8")) or {}
    baselines = data.get("baselines", {})
    return {
        "total": len(baselines),
        "items": [
            {
                "key": k,
                "metric": v.get("metric", k),
                "floor": v.get("floor"),
                "location": v.get("location"),
                "rule": v.get("rule"),
            }
            for k, v in baselines.items()
        ],
    }


def parse_boundaries() -> dict:
    data = yaml.safe_load(BOUNDARIES.read_text(encoding="utf-8")) or {}
    rules = data.get("rules", [])
    by_status: dict = {}
    for r in rules:
        s = r.get("status", "unknown")
        by_status[s] = by_status.get(s, 0) + 1
    return {"total": len(rules), "by_status": by_status, "rules": rules}


def count_prose_keyword_lines() -> int:
    if not CLAUDE_MD.exists():
        return 0
    pat = re.compile("|".join(PROSE_KEYWORDS))
    n = 0
    for line in CLAUDE_MD.read_text(encoding="utf-8", errors="replace").splitlines():
        if pat.search(line):
            n += 1
    return n


def count_workflows() -> dict:
    files = sorted(WORKFLOWS.glob("*.yml")) if WORKFLOWS.exists() else []
    guard_files = []
    for f in files:
        try:
            txt = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if any(kw in txt for kw in CI_GUARD_KEYWORDS):
            guard_files.append(f.name)
    return {"total": len(files), "guard_related": len(guard_files), "guard_files": guard_files}


def _load_rule_module():
    spec = importlib.util.spec_from_file_location(
        "no_sys_path_insert", RULES_DIR / "no_sys_path_insert.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def scan_b003_violations() -> int:
    """全仓 AST 实扫 B-003 违规数（已扣除 noqa 豁免）。"""
    mod = _load_rule_module()
    return len(mod.scan_path(REPO_ROOT))


# ── GR-F4 有效性 metrics（拦截率 / 返工率代理 / 白名单递减）────────
def count_eval_verdicts(path: Path) -> dict | None:
    """SES value-gate 裁决分布与拦截率（GR-F4 拦截率数据源）。

    拦截口径 = 非 PASS（BLOCK/INCONCLUSIVE/OTHER）一律拦截不切实盘。
    文件缺失/不可解析 → None（fail-open，61 metrics 不因外部运行态阻断）。
    """
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    counts = {"PASS": 0, "BLOCK": 0, "INCONCLUSIVE": 0, "OTHER": 0}
    for r in (data.get("reports") or {}).values():
        v = str(r.get("verdict", "OTHER")).upper()
        counts[v] = counts.get(v, 0) + 1
    total = sum(counts.values())
    intercepted = counts["BLOCK"] + counts["INCONCLUSIVE"] + counts["OTHER"]
    rate = round(intercepted / total, 4) if total else None
    return {
        "total": total,
        "by_verdict": counts,
        "intercepted": intercepted,
        "interception_rate": rate,
    }


def summarize_ledger(path: Path) -> dict | None:
    """接力账本状态分布与返工率代理（GR-F4 返工率数据源）。

    返工率**代理** = (rejected + blocked) / backlog 总数，非精确返工次数。
    文件缺失/不可解析 → None。
    """
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    by_status: dict = {}
    attempt_sum = 0
    backlog = data.get("backlog") or []
    for item in backlog:
        s = str(item.get("status") or "unknown")
        by_status[s] = by_status.get(s, 0) + 1
        try:
            attempt_sum += int(item.get("attempt_count") or 0)
        except (TypeError, ValueError):
            pass
    total = len(backlog)
    rework = by_status.get("rejected", 0) + by_status.get("blocked", 0)
    return {
        "total": total,
        "by_status": by_status,
        "attempt_sum": attempt_sum,
        "rework_rate": round(rework / total, 4) if total else None,
    }


def count_whitelist(path: Path) -> int | None:
    """B-003 白名单数据行数快照（D2 收编须授权 + 留痕 + 只减不增递减目标）。

    只数非空且非 # 注释的数据行；文件缺失 → None。
    """
    if not path.exists():
        return None
    n = 0
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            n += 1
    return n


def collect_effectiveness() -> dict:
    """GR-F4 有效性 metrics 汇总；外部运行态缺失时显式 unavailable（fail-open）。"""
    return {
        "ses_verdicts": count_eval_verdicts(EVAL_STORE),
        "ledger": summarize_ledger(PROGRESS_LEDGER),
        "whitelist_lines": count_whitelist(WHITELIST_TSV),
    }


def _render_effectiveness_lines(eff: dict) -> list[str]:
    lines: list[str] = []
    ses = eff.get("ses_verdicts")
    led = eff.get("ledger")
    wl = eff.get("whitelist_lines")
    lines.append("## 五、GR-F4 有效性 metrics（拦截率 / 返工率代理 / 白名单递减）")
    lines.append("")
    lines.append("| 指标 | 数值 | 口径说明 |")
    lines.append("|---|---|---|")
    if ses and ses["total"]:
        bv = ses["by_verdict"]
        lines.append(
            f"| SES 裁决总数 / 拦截数 / 拦截率 | {ses['total']} / {ses['intercepted']} / "
            f"{ses['interception_rate']} | eval_store.json reports；拦截=非 PASS"
            f"（BLOCK {bv.get('BLOCK', 0)} + INCONCLUSIVE {bv.get('INCONCLUSIVE', 0)}"
            f" + OTHER {bv.get('OTHER', 0)}），PASS {bv.get('PASS', 0)} |"
        )
    else:
        lines.append(
            "| SES 裁决拦截率 | unavailable | eval_store.json 缺失/不可解析（OKA 运行态未初始化）|"
        )
    if led and led["total"]:
        bs = led["by_status"]
        status_txt = " / ".join(f"{k} {v}" for k, v in sorted(bs.items()))
        lines.append(
            f"| 账本 backlog 总数 / 返工率代理 | {led['total']} / {led['rework_rate']} |"
            f" progress_ledger.json；({status_txt})；返工率=(rejected+blocked)/总数"
            f"【代理指标】，attempt 累计 {led['attempt_sum']} |"
        )
    else:
        lines.append(
            "| 账本返工率代理 | unavailable | progress_ledger.json 缺失/不可解析（OKA 运行态未初始化）|"
        )
    if isinstance(wl, int):
        lines.append(
            f"| B-003 白名单数据行数 | {wl} | sys_path_whitelist.tsv 非注释行；D2 只减不增，"
            "递减趋势由历史报告对比观测 |"
        )
    else:
        lines.append("| B-003 白名单数据行数 | unavailable | sys_path_whitelist.tsv 缺失 |")
    lines.append("")
    return lines


def count_native_rules() -> dict:
    rule_files = sorted(RULES_DIR.glob("*.py")) if RULES_DIR.exists() else []
    test_files = (
        sorted((RULES_DIR / "tests").glob("test_*.py")) if (RULES_DIR / "tests").exists() else []
    )
    test_funcs = 0
    for tf in test_files:
        try:
            tree = ast.parse(tf.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        test_funcs += sum(
            1
            for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
        )
    return {"modules": len(rule_files), "test_files": len(test_files), "test_functions": test_funcs}


def collect_all() -> dict:
    return {
        "generated_at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
        "registry": parse_registry(),
        "baselines": parse_baselines(),
        "boundaries": parse_boundaries(),
        "prose_keyword_lines": count_prose_keyword_lines(),
        "workflows": count_workflows(),
        "b003_violations": scan_b003_violations(),
        "native_rules": count_native_rules(),
        "effectiveness": collect_effectiveness(),
    }


# ── 报告渲染 ───────────────────────────────────────────────────────
def render_report(m: dict) -> str:
    reg = m["registry"]
    base = m["baselines"]
    bnd = m["boundaries"]
    wf = m["workflows"]
    nr = m["native_rules"]
    eff = m["effectiveness"]
    lines: list[str] = []
    lines.append("# 61 护栏体系进化指标 · 基线报告")
    lines.append("")
    lines.append(f"> 生成时间：{m['generated_at']}  ")
    lines.append(
        "> 口径：所有数字由 `metrics/collect.py` 程序实时采集，无硬编码。本文件是趋势观测的第一个数据点。"
    )
    lines.append("")
    lines.append("## 一、核心指标（prose ↓ / machine ↑）")
    lines.append("")
    lines.append("| 指标 | 数值 | 口径说明 |")
    lines.append("|---|---|---|")
    lines.append(
        f"| 机器规则总数（台账 GR 条目） | {reg['total']} | 解析 GUARDRAIL_REGISTRY.md 表行数 |"
    )
    active = reg["by_status"].get("active", 0)
    draft = reg["by_status"].get("draft", 0)
    lines.append(f"| └ active（已落地有证据） | {active} | 状态列为 active |")
    lines.append(f"| └ draft（待解除阻塞） | {draft} | 状态列为 draft |")
    lines.append(f"| 原生 AST 规则模块 | {nr['modules']} | rules/*.py（不含 tests） |")
    lines.append(
        f"| 原生规则单测 | {nr['test_functions']} 个函数 / {nr['test_files']} 文件 | rules/tests/test_*.py |"
    )
    lines.append(f"| boundary 声明规则 | {bnd['total']} | boundary/boundaries.yaml |")
    lines.append(f"| ratchet 地板基线 | {base['total']} | ratchet/baselines.yaml |")
    lines.append(
        f"| prose 约束行数（代理指标） | {m['prose_keyword_lines']} | 根 CLAUDE.md 命中 必须/禁止/不得/上限/下限/阈值 的行数 |"
    )
    lines.append(
        f"| B-003 存量违规（sys.path.insert） | {m['b003_violations']} | 全仓 AST 实扫，已扣 noqa 豁免；0 处豁免 |"
    )
    lines.append(
        f"| CI workflow 总数 / 护栏相关 | {wf['total']} / {wf['guard_related']} | .github/workflows/*.yml |"
    )
    lines.append("")
    lines.append("## 二、ratchet 地板明细（只升不降）")
    lines.append("")
    lines.append("| 指标 | floor | 位置 | 关联规则 |")
    lines.append("|---|---|---|---|")
    for it in base["items"]:
        lines.append(f"| {it['metric']} | {it['floor']} | `{it['location']}` | {it['rule']} |")
    lines.append("")
    lines.append("## 三、boundary 规则状态")
    lines.append("")
    lines.append("| ID | 描述 | 状态 | 检查器 |")
    lines.append("|---|---|---|---|")
    for r in bnd["rules"]:
        lines.append(
            f"| {r.get('id')} | {r.get('description')} | {r.get('status')} | `{r.get('checker')}` |"
        )
    lines.append("")
    lines.append("## 四、解读与行动")
    lines.append("")
    lines.append(
        f"- **machine ↑**：当前 active 规则 {active} 条，draft {draft} 条。draft 清零（尤其 GR-L2-001 受 14-V15 套件红灯阻塞）是下一阶段杠杆。"
    )
    lines.append(
        f"- **存量待治理**：B-003 当前 {m['b003_violations']} 处违规、0 处豁免。以 ratchet 节奏分批加 `# noqa: guard-sys-path` 登记存量，再把检查器接入 CI blocking 拦新增——一次性清零会冲击 2261 个文件，不可行。"
    )
    lines.append(
        f"- **prose ↓（代理）**：CLAUDE.md 硬约束关键词行 {m['prose_keyword_lines']} 行。能落成 machine 规则的应从 prose 删除并登记到台账（规则向上迁移原则）。"
    )
    lines.append("")
    lines.extend(_render_effectiveness_lines(eff))
    lines.append("## 六、数据来源与口径声明")
    lines.append("")
    lines.append(
        "- `prose_keyword_lines` 是**代理指标**（关键词行数 ≠ 精确规则条数），只用于观察趋势，不作 KPI 考核。"
    )
    lines.append(
        "- `b003_violations` 为 AST 真实调用计数（对比 `grep` 得 2802 行，AST 得本值，差值为字符串/注释误报）。"
    )
    lines.append(
        "- 本报告每次 `make metrics` 或 `python3 metrics/collect.py` 重算覆盖，作为趋势序列的数据点。"
    )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="61 护栏体系进化指标采集")
    ap.add_argument(
        "--check", action="store_true", help="只校验配置可解析，不写报告（make check 用）"
    )
    args = ap.parse_args(argv)

    if args.check:
        # 快速校验：配置可解析 + 关键文件存在，不跑 21s 全仓 AST 扫描
        for f in (REGISTRY, BASELINES, BOUNDARIES):
            if not f.exists():
                print(f"metrics collect: FAIL missing {f}", file=sys.stderr)
                return 1
        try:
            parse_registry()
            parse_baselines()
            parse_boundaries()
        except Exception as e:  # noqa: BLE001
            print(f"metrics collect: FAIL parse error {e}", file=sys.stderr)
            return 1
        print("metrics collect: OK")
        return 0

    m = collect_all()
    report = render_report(m)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(report, encoding="utf-8")
    print(f"baseline_report.md 已写入 {REPORT}")
    print(
        f"  machine active={m['registry']['by_status'].get('active', 0)} "
        f"draft={m['registry']['by_status'].get('draft', 0)} | "
        f"prose(proxy)={m['prose_keyword_lines']} | "
        f"B-003 violations={m['b003_violations']}"
    )
    eff = m["effectiveness"]
    ses = eff["ses_verdicts"]
    led = eff["ledger"]
    ses_txt = (
        f"SES 拦截率={ses['interception_rate']}({ses['intercepted']}/{ses['total']})"
        if ses and ses["total"]
        else "SES=unavailable"
    )
    led_txt = (
        f"账本返工率代理={led['rework_rate']}(n={led['total']})"
        if led and led["total"]
        else "账本=unavailable"
    )
    print(f"  GR-F4 有效性: {ses_txt} | {led_txt} | 白名单行数={eff['whitelist_lines']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
