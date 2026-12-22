"use client";

import { useCallback, useEffect, useState } from "react";

interface MacroSummary {
  available: boolean;
  event_type: string | null;
  phase: string | null;
  regime: string | null;
  direction: string | null;
  strength: number | null;
  confidence: number | null;
  open_block: string | null;
  tighten_only: boolean | null;
  reason: string | null;
  chain_trace: string[];
}

interface ArbiterSummary {
  mode?: string | null;
  version?: string | null;
  applied?: boolean | null;
  killed?: boolean | null;
  reason?: string | null;
  error?: string | null;
}

interface AssetImpact {
  bucket: string;
  direction?: string | null;
  sensitivity?: number | null;
  block_side?: string | null;
  blockable?: boolean | null;
  event_class?: string | null;
  event_type?: string | null;
  tier?: string | null;
  strength?: number | null;
  confidence?: number | null;
  expires_at?: string | null;
  reason?: string | null;
  conflict?: boolean;
  sources?: Array<Record<string, unknown>>;
}

/** 子板块层（SPEC-29 美股子板块细分 §5.1） */
interface SubSectorImpact {
  sub_sector_id: string;
  name: string;
  parent_bucket: string;
  direction: "long" | "short" | "neutral" | string;
  value: number;
  sensitivity: number;
  block_side: "long" | "short" | "both" | "none" | string;
  blockable: boolean;
  inherit: boolean;
  tradable: boolean;
  members: number;
  reason_code: string;
  event_class?: string | null;
  event_type?: string | null;
  tier?: string | null;
  strength?: number | null;
  confidence?: number | null;
  expires_at?: string | null;
  reason?: string | null;
}

interface OpenBlockState {
  mode?: string | null;
  by_bucket?: Record<
    string,
    {
      mode?: string | null;
      reason?: string | null;
      decision_id?: string | null;
    }
  > | null;
}

/** M1 影子预测（SPEC-29 M1 影子预测前端只读展示）：只读，不参与准入 */
interface M1BucketProbability {
  p_up?: number | null;
  coverage?: number | null;
  missing?: string[] | null;
}

interface M1Summary {
  available?: boolean | null;
  reason?: string | null;
  label_horizon?: string | null;
  model_dir?: string | null;
  manifest_hash?: string | null;
  shadow_allowed?: boolean | null;
  live_allowed?: boolean | null;
  calibrated?: boolean | null;
  as_of?: string | null;
  coverage?: number | null;
  missing_price_buckets?: string[] | null;
  probabilities?: Record<string, M1BucketProbability> | null;
}

interface CurrentState {
  updated_at: string | null;
  state: string | null;
  mode: string | null;
  reason: string | null;
  open_block_global?: OpenBlockState | null;
  active_since: string | null;
  active_direction: string | null;
  targets: unknown[];
  macro: MacroSummary;
  arbiter?: ArbiterSummary | null;
  asset_impacts?: AssetImpact[];
  sub_sector_impacts?: SubSectorImpact[];
  sub_sector_mode?: string | null;
  sub_sector_meta?: Record<string, unknown> | null;
  m1?: M1Summary | null;
}

interface HistoryItem {
  audit_id: string | null;
  updated_at: string | null;
  state: string | null;
  reason: string | null;
  macro: MacroSummary;
}

interface ShadowClose {
  shadow: boolean;
  ts: string | null;
  symbol: string | null;
  pos_side: string | null;
  qty: number | null;
  entry_px: number | null;
  veto_strength: number | null;
  asset_class: string | null;
  event_id: string | null;
  elapsed_h: number | null;
  would_be_pnl: number | null;
  px_24h_later: number | null;
}

interface EventReasoningData {
  current: CurrentState | null;
  history: HistoryItem[];
  shadow_closes?: ShadowClose[];
  meta: { source: string[]; data_quality: string; last_update?: string | null };
  timestamp?: string;
  error?: string;
}

function fmtTime(v: string | null | undefined): string {
  if (!v) return "—";
  const d = new Date(v);
  return Number.isFinite(d.getTime())
    ? d.toLocaleString("zh-CN", { hour12: false })
    : v;
}

function fmtNum(v: number | null | undefined, digits = 2): string {
  return typeof v === "number" && Number.isFinite(v) ? v.toFixed(digits) : "—";
}

/** 0-1 浮点 → 百分比文本；缺省/null/非数值统一显示 — */
function fmtPct(v: number | null | undefined, digits = 1): string {
  return typeof v === "number" && Number.isFinite(v)
    ? `${(v * 100).toFixed(digits)}%`
    : "—";
}

function directionColor(dir: string | null | undefined): string {
  if (dir === "short") return "text-red-400";
  if (dir === "long") return "text-emerald-400";
  return "text-slate-400";
}

function stateColor(s: string | null | undefined): string {
  if (s === "active")
    return "bg-emerald-500/15 text-emerald-400 border-emerald-500/30";
  if (s === "inactive")
    return "bg-slate-700/40 text-slate-400 border-slate-600/40";
  return "bg-slate-700/40 text-slate-400 border-slate-600/40";
}

const BUCKET_LABELS: Record<string, string> = {
  crypto_l1l2: "Crypto L1/L2",
  crypto_l3l4: "Crypto L3/L4",
  us_index: "US 指数",
  us_etf: "US ETF",
  us_stock: "US 个股",
  precious_metal: "贵金属",
  energy: "能源",
  industrial_metal: "工业金属",
  rates_credit: "利率/信用",
  fx: "外汇",
  apac_index: "亚太指数",
  cn_equity: "中国权益",
};

const BUCKET_GROUPS: Array<{ key: string; label: string; buckets: string[] }> =
  [
    {
      key: "crypto",
      label: "加密资产",
      buckets: ["crypto_l1l2", "crypto_l3l4"],
    },
    {
      key: "us_equity",
      label: "美股",
      buckets: ["us_index", "us_etf", "us_stock"],
    },
    {
      key: "commodity",
      label: "商品",
      buckets: ["precious_metal", "energy", "industrial_metal"],
    },
    { key: "rates_fx", label: "利率与外汇", buckets: ["rates_credit", "fx"] },
    { key: "asia", label: "亚太 / 中国", buckets: ["apac_index", "cn_equity"] },
  ];

// 子板块两级视图：资产族 → 子板块（顺序与 SPEC §2 一致）
const SUB_SECTOR_GROUPS: Array<{ key: string; label: string; ids: string[] }> =
  [
    {
      key: "us_stock",
      label: "美股 · 个股",
      ids: [
        "us_ai_compute",
        "us_ai_platform",
        "us_growth_theme",
        "us_crypto_equity",
        "us_financials",
        "us_energy_equity",
        "us_industrials",
      ],
    },
    {
      key: "us_etf",
      label: "美股 · ETF",
      ids: [
        "us_etf_broad",
        "us_etf_semi",
        "us_etf_energy",
        "us_etf_health",
        "us_etf_nuclear",
        "us_etf_financials",
        "us_etf_consumer",
      ],
    },
    {
      key: "commodity",
      label: "商品",
      ids: [
        "energy_crude",
        "energy_gas",
        "metal_gold",
        "metal_silver",
        "metal_pgm",
        "metal_copper",
        "metal_aluminum",
        "metal_lithium",
      ],
    },
    {
      key: "haven",
      label: "避险",
      ids: ["haven_gold", "haven_treasury", "haven_jpy", "haven_usd"],
    },
  ];

// 空态原因码 → 文案（禁止统一显示「无影响」）
const SUB_SECTOR_REASON_LABELS: Record<string, string> = {
  registered: "显式登记",
  inherit_parent: "继承父桶方向",
  inherit_zero: "继承父桶中性",
  registry_alias: "沿用同族赛道",
  tighten_only: "仅收紧 · 不拦",
  no_tradable_member: "无可交易标的 · 仅推演",
  unregistered: "未登记 · 不拦不放",
  layer_disabled: "子板块层未启用",
  conflict: "双归属冲突 · 已放行",
};

function subSectorEmptyLabel(code: string | undefined): string {
  return SUB_SECTOR_REASON_LABELS[code || ""] || "无活跃影响";
}

function blockSideLabel(side: string | null | undefined): string {
  if (side === "long") return "拦多";
  if (side === "short") return "拦空";
  if (side === "both") return "双向禁开";
  return "仅观察 / 收紧";
}

function blockSideClass(side: string | null | undefined): string {
  if (side === "both") return "border-red-500/40 bg-red-500/10 text-red-300";
  if (side === "long" || side === "short")
    return "border-amber-500/40 bg-amber-500/10 text-amber-300";
  return "border-slate-600/40 bg-slate-700/40 text-slate-400";
}

function blockSideBar(side: string | null | undefined): string {
  if (side === "both") return "bg-red-400";
  if (side === "long" || side === "short") return "bg-amber-400";
  return "bg-slate-500";
}

// chain_trace 中与方向结论相关的步骤高亮
function traceStepClass(step: string): string {
  if (step.includes("→")) {
    if (
      step.includes("short") ||
      step.includes("block_both") ||
      step.includes("tighten_only")
    ) {
      return "border-red-500/30 bg-red-500/5";
    }
    if (step.includes("long")) return "border-emerald-500/30 bg-emerald-500/5";
    return "border-indigo-500/30 bg-indigo-500/5";
  }
  return "border-slate-700 bg-slate-800/40";
}

function ChainTrace({
  trace,
  compact = false,
}: {
  trace: string[];
  compact?: boolean;
}) {
  if (!trace || trace.length === 0) {
    return (
      <div className="text-xs text-slate-500 italic">
        无推理链（chain_trace 为空）
      </div>
    );
  }
  return (
    <ol className={`space-y-1.5 ${compact ? "" : ""}`}>
      {trace.map((step, i) => (
        <li
          key={i}
          className={`flex gap-2 items-start rounded border px-2.5 py-1.5 text-xs ${traceStepClass(step)}`}
        >
          <span className="shrink-0 w-5 text-right font-mono text-slate-500">
            {i + 1}
          </span>
          <span className="text-slate-200 break-all">{step}</span>
        </li>
      ))}
    </ol>
  );
}

function AssetImpactCard({ impact }: { impact: AssetImpact }) {
  const sensitivity =
    typeof impact.sensitivity === "number"
      ? Math.max(0, Math.min(1, impact.sensitivity))
      : 0;
  const conflict = Boolean(impact.conflict);
  return (
    <div
      className={`rounded-lg border p-2.5 space-y-1.5 ${
        conflict
          ? "border-red-500/40 bg-red-500/5"
          : "border-slate-700/50 bg-slate-800/30"
      }`}
    >
      <div className="flex items-center justify-between gap-1">
        <span className="text-xs font-semibold text-slate-200">
          {BUCKET_LABELS[impact.bucket] || impact.bucket}
        </span>
        <div className="flex items-center gap-1">
          {impact.event_class && (
            <span
              className={`text-[10px] px-1 py-0.5 rounded border ${
                impact.event_class === "A_calendar"
                  ? "border-indigo-500/40 bg-indigo-500/10 text-indigo-300"
                  : "border-cyan-500/40 bg-cyan-500/10 text-cyan-300"
              }`}
            >
              {impact.event_class === "A_calendar" ? "A" : "B"}
            </span>
          )}
          {impact.tier && (
            <span className="text-[10px] px-1 py-0.5 rounded bg-slate-700/50 text-slate-400">
              {impact.tier}
            </span>
          )}
        </div>
      </div>
      <div className="flex items-center justify-between text-[11px]">
        <span className={`font-semibold ${directionColor(impact.direction)}`}>
          {impact.direction || "neutral"}
        </span>
        <span
          className={`px-1.5 py-0.5 rounded border ${blockSideClass(impact.block_side)}`}
        >
          {blockSideLabel(impact.block_side)}
        </span>
      </div>
      {typeof impact.confidence === "number" && impact.confidence < 0.55 && (
        <div className="text-[10px] text-amber-400/80">
          方向为事件矩阵的预期影响方向；置信度偏低，门禁按低置信处理，仅供观察
        </div>
      )}
      <div>
        <div className="flex justify-between text-[10px] text-slate-500">
          <span>敏感度</span>
          <span>{fmtNum(sensitivity, 2)}</span>
        </div>
        <div className="h-1.5 rounded bg-slate-700/50 overflow-hidden">
          <div
            className={`h-full ${blockSideBar(impact.block_side)}`}
            style={{ width: `${Math.round(sensitivity * 100)}%` }}
          />
        </div>
      </div>
      <div className="grid grid-cols-2 gap-1 text-[10px] text-slate-500">
        <span>
          强度 <span className="text-slate-300">{fmtNum(impact.strength)}</span>
        </span>
        <span>
          置信{" "}
          <span className="text-slate-300">{fmtNum(impact.confidence)}</span>
        </span>
      </div>
      {impact.expires_at && (
        <div className="text-[10px] text-slate-500">
          到期 {fmtTime(impact.expires_at)}
        </div>
      )}
      {impact.reason && (
        <div className="text-[10px] text-slate-500 break-all">
          {impact.reason}
        </div>
      )}
      {conflict && (
        <div className="text-[10px] text-red-400">A/B 冲突 → 该桶双边禁开</div>
      )}
    </div>
  );
}

function SubSectorImpactCard({ impact }: { impact: SubSectorImpact }) {
  const sensitivity =
    typeof impact.sensitivity === "number"
      ? Math.max(0, Math.min(1, impact.sensitivity))
      : 0;
  const active =
    impact.block_side === "long" ||
    impact.block_side === "short" ||
    impact.block_side === "both";
  return (
    <div
      className={`rounded-lg border p-2.5 space-y-1.5 ${
        active
          ? "border-amber-500/40 bg-amber-500/5"
          : "border-slate-700/50 bg-slate-800/30"
      }`}
    >
      <div className="flex items-center justify-between gap-1">
        <span className="text-xs font-semibold text-slate-200">
          {impact.name}
        </span>
        <span className="text-[10px] px-1 py-0.5 rounded bg-slate-700/50 text-slate-400">
          {impact.members} 只
        </span>
      </div>
      <div className="flex items-center justify-between text-[11px]">
        <span className={`font-semibold ${directionColor(impact.direction)}`}>
          {impact.direction || "neutral"}
        </span>
        <span
          className={`px-1.5 py-0.5 rounded border ${blockSideClass(impact.block_side)}`}
        >
          {blockSideLabel(impact.block_side)}
        </span>
      </div>
      <div>
        <div className="flex justify-between text-[10px] text-slate-500">
          <span>敏感度</span>
          <span>
            {fmtNum(sensitivity, 2)} · value {impact.value > 0 ? "+" : ""}
            {impact.value}
          </span>
        </div>
        <div className="h-1.5 rounded bg-slate-700/50 overflow-hidden">
          <div
            className={`h-full ${blockSideBar(impact.block_side)}`}
            style={{ width: `${Math.round(sensitivity * 100)}%` }}
          />
        </div>
      </div>
      <div className="flex flex-wrap items-center gap-1 text-[10px] text-slate-500">
        <span className="px-1 rounded bg-slate-700/40">
          {impact.inherit ? "继承" : "显式"}
        </span>
        <span>
          {SUB_SECTOR_REASON_LABELS[impact.reason_code] || impact.reason_code}
        </span>
        {!impact.tradable && (
          <span className="text-amber-500/80">无可交易标的</span>
        )}
      </div>
      {impact.expires_at && (
        <div className="text-[10px] text-slate-500">
          到期 {fmtTime(impact.expires_at)}
        </div>
      )}
      {impact.reason && (
        <div className="text-[10px] text-slate-500 break-all">
          {impact.reason}
        </div>
      )}
    </div>
  );
}

function AssetImpactBoard({
  impacts,
  arbiter,
  openBlockGlobal,
  subSectorImpacts,
  subSectorMode,
}: {
  impacts: AssetImpact[];
  arbiter?: ArbiterSummary | null;
  openBlockGlobal?: OpenBlockState | null;
  subSectorImpacts?: SubSectorImpact[];
  subSectorMode?: string | null;
}) {
  const byBucket = new Map(impacts.map((impact) => [impact.bucket, impact]));
  const subRows = subSectorImpacts || [];
  const subEnabled = (subSectorMode || "off") !== "off" && subRows.length > 0;
  const bySub = new Map(subRows.map((row) => [row.sub_sector_id, row]));
  const [view, setView] = useState<"sector" | "bucket">(
    subEnabled ? "sector" : "bucket",
  );

  useEffect(() => {
    // 子板块数据从无到有时自动进入两级视图；off 时自动回落到 12 桶兼容视图
    setView(subEnabled ? "sector" : "bucket");
  }, [subEnabled]);

  return (
    <div className="rounded-lg border border-slate-700/50 bg-slate-900/20 p-3 space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <div className="text-xs font-semibold text-slate-200">
            资产影响看板（{view === "sector" ? "资产族 → 子板块" : "按资产族"}）
          </div>
          <div className="text-[11px] text-slate-500">
            同一事件对不同资产影响不同；仅风险桶拦截开仓，观察桶只展示。当前
            open_block: {openBlockGlobal?.mode || "none"}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1 text-[10px]">
          <button
            type="button"
            onClick={() => setView("sector")}
            className={`px-1.5 py-0.5 rounded border ${
              view === "sector"
                ? "border-indigo-500/50 bg-indigo-500/15 text-indigo-300"
                : "border-slate-600/40 bg-slate-700/40 text-slate-400"
            }`}
          >
            子板块
          </button>
          <button
            type="button"
            onClick={() => setView("bucket")}
            className={`px-1.5 py-0.5 rounded border ${
              view === "bucket"
                ? "border-indigo-500/50 bg-indigo-500/15 text-indigo-300"
                : "border-slate-600/40 bg-slate-700/40 text-slate-400"
            }`}
          >
            12 桶兼容
          </button>
          {subSectorMode && subSectorMode !== "off" && (
            <span
              className={`px-1.5 py-0.5 rounded border ${
                subSectorMode === "live"
                  ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                  : "border-cyan-500/40 bg-cyan-500/10 text-cyan-300"
              }`}
            >
              子板块 {subSectorMode}
            </span>
          )}
          {arbiter && (
            <>
              <span className="px-1.5 py-0.5 rounded border border-slate-600/40 bg-slate-700/40 text-slate-300">
                {arbiter.mode || "—"}
              </span>
              <span
                className={`px-1.5 py-0.5 rounded border ${
                  arbiter.applied
                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                    : "border-slate-600/40 bg-slate-700/40 text-slate-400"
                }`}
              >
                {arbiter.applied ? "live" : "shadow"}
              </span>
              {arbiter.killed && (
                <span className="px-1.5 py-0.5 rounded border border-red-500/40 bg-red-500/10 text-red-300">
                  KILL
                </span>
              )}
              {arbiter.reason && (
                <span className="text-slate-500">{arbiter.reason}</span>
              )}
            </>
          )}
        </div>
      </div>
      {impacts.length === 0 && !subEnabled && (
        <div className="rounded border border-amber-500/30 bg-amber-500/5 p-2 text-[11px] text-amber-400/90">
          当前无活跃事件影响；arbiter 每 60s 更新，页面每 30s 同步。
        </div>
      )}
      {view === "sector" ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {SUB_SECTOR_GROUPS.map((group) => (
            <div key={group.key} className="space-y-2">
              <div className="text-[11px] font-semibold text-slate-400 border-b border-slate-700/50 pb-1">
                {group.label}
              </div>
              {group.ids.map((id) => {
                const row = bySub.get(id);
                if (row) return <SubSectorImpactCard key={id} impact={row} />;
                return (
                  <div
                    key={id}
                    className="rounded-lg border border-slate-700/30 bg-slate-800/10 p-2 text-[10px] text-slate-600"
                  >
                    {id} · {subEnabled ? "无活跃影响" : "子板块层未启用"}
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      ) : (
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          {BUCKET_GROUPS.map((group) => (
            <div key={group.key} className="space-y-2">
              <div className="text-[11px] font-semibold text-slate-400 border-b border-slate-700/50 pb-1">
                {group.label}
              </div>
              {group.buckets.map((bucket) => {
                const impact = byBucket.get(bucket);
                return impact ? (
                  <AssetImpactCard key={bucket} impact={impact} />
                ) : (
                  <div
                    key={bucket}
                    className="rounded-lg border border-slate-700/30 bg-slate-800/10 p-2 text-[10px] text-slate-600"
                  >
                    {BUCKET_LABELS[bucket] || bucket} · 无影响
                  </div>
                );
              })}
            </div>
          ))}
        </div>
      )}
      <div className="rounded border border-amber-500/20 bg-amber-500/5 p-2 text-[10px] text-amber-400/80">
        板块方向为事件矩阵的预期影响，非价格预测，不构成投资建议。方向取值
        -2..+2（符号即方向，绝对值即强度档）； 敏感度 = |value|/2，范围 0–1。
        {subSectorMode === "shadow" &&
          " 影子模式：门禁暂不消费本页子板块结论。"}
      </div>
    </div>
  );
}

function MacroCard({ macro, label }: { macro: MacroSummary; label: string }) {
  if (!macro || !macro.available) {
    return (
      <div className="rounded-lg border border-slate-700/50 bg-slate-800/30 p-3">
        <div className="text-xs text-slate-500">
          {label}：无活跃宏观事件推理（macro unavailable）
        </div>
      </div>
    );
  }
  return (
    <div className="rounded-lg border border-slate-700/50 bg-slate-800/30 p-3 space-y-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-semibold text-slate-300">{label}</span>
        <span className="text-[10px] uppercase tracking-wide text-slate-500">
          {macro.event_type || "—"}
        </span>
        <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-700/50 text-slate-300">
          {macro.phase || "—"}
        </span>
        {macro.regime && (
          <span className="text-[10px] px-1.5 py-0.5 rounded bg-slate-700/50 text-slate-400">
            regime={macro.regime}
          </span>
        )}
      </div>
      <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs">
        <div>
          <div className="text-slate-500">方向</div>
          <div className={`font-semibold ${directionColor(macro.direction)}`}>
            {macro.direction || "neutral"}
          </div>
        </div>
        <div>
          <div className="text-slate-500">强度</div>
          <div className="text-slate-200">{fmtNum(macro.strength)}</div>
        </div>
        <div>
          <div className="text-slate-500">置信度</div>
          <div className="text-slate-200">{fmtNum(macro.confidence)}</div>
        </div>
        <div>
          <div className="text-slate-500">open_block</div>
          <div className="text-slate-200">{macro.open_block || "—"}</div>
        </div>
      </div>
      {macro.reason && (
        <div className="text-xs text-slate-400">
          <span className="text-slate-500">reason：</span>
          {macro.reason}
        </div>
      )}
      <div>
        <div className="text-[11px] text-slate-500 mb-1.5">
          推理链路 chain_trace
        </div>
        <ChainTrace trace={macro.chain_trace} />
      </div>
    </div>
  );
}

type M1Tone = "long" | "short" | "mid";

const M1_TONE_TEXT: Record<M1Tone, string> = {
  long: "text-emerald-400",
  short: "text-red-400",
  mid: "text-slate-400",
};

const M1_TONE_BAR: Record<M1Tone, string> = {
  long: "bg-emerald-500/70",
  short: "bg-red-500/70",
  mid: "bg-slate-500/70",
};

/** 与拦截阈值同口径的视觉分档（≥55% / ≤45%），只影响颜色，不产生任何动作 */
function m1Tone(p: number): M1Tone {
  if (p >= 0.55) return "long";
  if (p <= 0.45) return "short";
  return "mid";
}

const RULE_BLOCK_LABEL: Record<string, string> = {
  long: "空单",
  short: "多单",
  both: "双向",
  none: "不拦",
};

/** 拦截侧文案：none 独立成「不拦」，避免出现「拦不拦」这类拼接病句 */
function ruleBlockText(blockSide: string | null | undefined): string {
  const side = blockSide || "none";
  if (side === "none") return "不拦";
  return `拦${RULE_BLOCK_LABEL[side] || ""}`;
}

function M1PredictionCard({
  m1,
  impacts,
}: {
  m1?: M1Summary | null;
  impacts: AssetImpact[];
}) {
  const horizon = m1?.label_horizon || "24h";
  const probabilities = m1?.probabilities || {};
  const missingBuckets = m1?.missing_price_buckets || [];

  const impactByBucket = new Map<string, AssetImpact>();
  for (const impact of impacts) {
    if (impact?.bucket) impactByBucket.set(impact.bucket, impact);
  }

  const modelRows = Object.entries(probabilities)
    .filter(
      ([, item]) =>
        typeof item?.p_up === "number" && Number.isFinite(item.p_up as number),
    )
    .map(([bucket, item]) => ({ bucket, p: item.p_up as number, item }));

  const modelBuckets = new Set(modelRows.map((row) => row.bucket));
  // 规则基准覆盖、但模型没有产出的桶：明确标注「模型不可用 → 回退规则」
  // 只取规则层真正给出拦截侧的桶（block_side≠none），避免观察桶刷屏
  const ruleActiveBuckets = new Set(
    impacts
      .filter((impact) => impact?.block_side && impact.block_side !== "none")
      .map((impact) => impact.bucket),
  );
  const ruleOnlyBuckets = Array.from(ruleActiveBuckets).filter(
    (bucket) => !modelBuckets.has(bucket),
  );

  const rows = [
    ...modelRows
      .map((row) => ({ ...row, fallback: false }))
      .sort((a, b) => b.p - a.p),
    ...ruleOnlyBuckets.map((bucket) => ({
      bucket,
      p: null as number | null,
      item: undefined,
      fallback: true,
    })),
  ];

  const modelAvailable = Boolean(m1?.available) && modelRows.length > 0;
  const ruleCoverage = ruleActiveBuckets.size;

  return (
    <div className="rounded-lg border border-slate-700/50 bg-slate-800/20 p-3 space-y-2.5">
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs font-semibold text-slate-200">
          M1 模型预测 · {horizon}
        </span>
        <span className="text-[10px] px-1.5 py-0.5 rounded border border-violet-500/40 bg-violet-500/10 text-violet-300">
          模型=展示
        </span>
        <span className="text-[10px] px-1.5 py-0.5 rounded border border-sky-500/40 bg-sky-500/10 text-sky-300">
          规则=实际生效拦截
        </span>
        <span className="text-[10px] px-1.5 py-0.5 rounded border border-red-500/40 bg-red-500/10 text-red-400">
          未准入
        </span>
        {m1?.calibrated && (
          <span className="text-[10px] px-1.5 py-0.5 rounded border border-emerald-500/40 bg-emerald-500/10 text-emerald-400">
            已校准
          </span>
        )}
        {m1?.as_of && (
          <span className="text-[11px] text-slate-500">
            推理 {fmtTime(m1.as_of)}
          </span>
        )}
      </div>

      {rows.length === 0 ? (
        <div className="text-xs text-slate-500">
          本次事件无受影响桶 · 模型与规则均未给出方向
          {m1?.reason ? ` · reason: ${m1.reason}` : ""}
        </div>
      ) : (
        <>
          {!modelAvailable && (
            <div className="text-[11px] text-amber-400/90">
              模型不可用（
              {m1?.reason ||
                (m1?.available ? "本次事件无模型覆盖桶" : "未产出")}
              ）· 拦截按规则基线执行
            </div>
          )}
          <div className="space-y-1.5">
            <div className="flex items-center gap-2 text-[10px] text-slate-500">
              <span className="w-28 shrink-0">资产桶</span>
              <span className="flex-1">模型预测 p_up（上行概率）</span>
              <span className="w-40 text-right">
                规则基线（方向 / 强度 / 拦截侧）
              </span>
              <span className="w-16 text-right">实际生效</span>
            </div>
            {rows.map(({ bucket, p, item, fallback }) => {
              const impact = impactByBucket.get(bucket);
              const tone: M1Tone = typeof p === "number" ? m1Tone(p) : "mid";
              const missingCount = item?.missing?.length ?? 0;
              const ruleActive = Boolean(
                impact?.block_side && impact.block_side !== "none",
              );
              const effect = ruleActive
                ? fallback
                  ? "规则(回退)"
                  : "规则"
                : "仅展示";
              return (
                <div
                  key={bucket}
                  className="flex items-center gap-2 text-[11px]"
                >
                  <span
                    className="w-28 shrink-0 truncate text-slate-300"
                    title={bucket}
                  >
                    {BUCKET_LABELS[bucket] || bucket}
                  </span>
                  <span className="flex-1 flex items-center gap-1.5">
                    {typeof p === "number" ? (
                      <>
                        <span className="relative flex-1 h-1.5 rounded bg-slate-700/50 overflow-hidden">
                          <span
                            className={`block h-full ${M1_TONE_BAR[tone]}`}
                            style={{ width: `${Math.round(p * 100)}%` }}
                          />
                          {/* 50% 参考线：概率普遍低于 0.3 时避免「进度条几乎为空」的误读 */}
                          <span className="absolute left-1/2 top-0 h-full w-px bg-slate-500/60" />
                        </span>
                        <span
                          className={`w-12 text-right font-mono ${M1_TONE_TEXT[tone]}`}
                        >
                          {fmtPct(p)}
                        </span>
                        <span className="w-10 text-right text-slate-600">
                          缺{missingCount}
                        </span>
                      </>
                    ) : (
                      <span className="w-full text-right text-slate-600">
                        不可用
                      </span>
                    )}
                  </span>
                  <span className="w-40 text-right truncate">
                    {impact ? (
                      <>
                        <span className={directionColor(impact.direction)}>
                          {impact.direction === "long"
                            ? "多"
                            : impact.direction === "short"
                              ? "空"
                              : "中性"}
                        </span>
                        <span className="text-slate-500">
                          {" · "}
                          {fmtNum(impact.strength)} ·{" "}
                          {ruleBlockText(impact.block_side)}
                        </span>
                      </>
                    ) : (
                      <span className="text-slate-600">无规则影响</span>
                    )}
                  </span>
                  <span
                    className={`w-16 text-right ${
                      effect === "规则(回退)"
                        ? "text-amber-400/90"
                        : effect === "规则"
                          ? "text-sky-300/90"
                          : "text-slate-600"
                    }`}
                  >
                    {effect}
                  </span>
                </div>
              );
            })}
          </div>
        </>
      )}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[10px] text-slate-500">
        <span>模型覆盖率 {fmtPct(m1?.coverage)}</span>
        <span>规则覆盖 {ruleCoverage} 桶</span>
        {m1?.manifest_hash && <span>模型 {m1.manifest_hash.slice(0, 8)}</span>}
        {missingBuckets.length > 0 && (
          <span>{missingBuckets.length} 个桶缺价格序列</span>
        )}
        <span className="text-slate-600">
          模型预测仅用于展示（拦截命中率未达准入线）；实际拦截仍由规则基线执行，
          模型不可用时以规则基线为准。本节不产生开平仓决策。
        </span>
      </div>
    </div>
  );
}

export function EventReasoningPanel() {
  const [data, setData] = useState<EventReasoningData | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [lastRefresh, setLastRefresh] = useState<number>(0);
  const [autoRefresh, setAutoRefresh] = useState(true);

  const load = useCallback(async (force = false, silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await fetch(
        `/api/fundamental/event-reasoning${force ? "?force=1" : ""}`,
        { cache: "no-store" },
      );
      const d: EventReasoningData = await res.json();
      setData(d);
      setError(d?.error || null);
      setLastRefresh(Date.now());
    } catch (e) {
      setError(String(e));
    } finally {
      if (!silent) setLoading(false);
    }
  }, []);

  useEffect(() => {
    load(false, false);
  }, [load]);

  // 30s 自动同步（页面不可见时暂停）；gate 每 60s 更新，API 侧缓存 15s
  useEffect(() => {
    if (!autoRefresh) return;
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") load(false, true);
    }, 30_000);
    return () => clearInterval(timer);
  }, [autoRefresh, load]);

  const current = data?.current;
  const history = data?.history || [];
  const shadowCloses = data?.shadow_closes || [];
  const isSample = (data?.meta?.source || []).includes("sample_dev");

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-sm font-bold text-slate-200">
            29 域事件驱动推理链路
          </h2>
          <p className="text-xs text-slate-500">
            展示宏观事件 → 政策预期 → 实际利率 →
            风险资产方向的推理链（chain_trace），便于核查推理是否合理。
          </p>
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-1 text-[11px] text-slate-500">
            <input
              type="checkbox"
              checked={autoRefresh}
              onChange={(e) => setAutoRefresh(e.target.checked)}
              className="accent-indigo-500"
            />
            自动 30s
          </label>
          <button
            onClick={() => load(true, false)}
            className="px-3 py-1.5 rounded-lg text-xs bg-indigo-600/20 text-indigo-400 hover:bg-indigo-600/30 transition-colors"
          >
            刷新
          </button>
        </div>
      </div>

      {loading && <div className="text-xs text-slate-500">加载中…</div>}

      {!loading && error && (
        <div className="rounded-lg border border-red-500/30 bg-red-500/5 p-3 text-xs text-red-400">
          加载失败：{error}
        </div>
      )}

      {!loading && !error && (
        <>
          {/* 状态条 */}
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span
              className={`px-2 py-0.5 rounded border ${stateColor(current?.state)}`}
            >
              state: {current?.state || "unknown"}
            </span>
            <span className="px-2 py-0.5 rounded border border-slate-600/40 bg-slate-700/40 text-slate-300">
              mode: {current?.mode || "—"}
            </span>
            {current?.arbiter && (
              <span
                className={`px-2 py-0.5 rounded border ${
                  current.arbiter.applied
                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                    : "border-slate-600/40 bg-slate-700/40 text-slate-400"
                }`}
              >
                arbiter: {current.arbiter.mode || "—"} ·{" "}
                {current.arbiter.applied ? "live" : "shadow"}
                {current.arbiter.killed ? " · KILL" : ""}
              </span>
            )}
            <span className="text-slate-500">
              数据: {fmtTime(current?.updated_at || data?.meta?.last_update)}
              {lastRefresh
                ? ` · UI ${new Date(lastRefresh).toLocaleTimeString()}`
                : ""}
            </span>
            {isSample && (
              <span className="px-2 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-400">
                开发样本预览（sample_dev）— 非实盘实时数据
              </span>
            )}
            {current?.active_direction && (
              <span
                className={`font-semibold ${directionColor(current.active_direction)}`}
              >
                active_direction: {current.active_direction}
              </span>
            )}
          </div>

          {/* 当前推理 */}
          {current ? (
            <>
              <MacroCard
                macro={current.macro}
                label="当前推理（最新 VetoState）"
              />
              <M1PredictionCard
                m1={current.m1}
                impacts={current.asset_impacts || []}
              />
              <AssetImpactBoard
                impacts={current.asset_impacts || []}
                arbiter={current.arbiter}
                openBlockGlobal={current.open_block_global}
                subSectorImpacts={current.sub_sector_impacts || []}
                subSectorMode={current.sub_sector_mode || "off"}
              />
            </>
          ) : (
            <div className="rounded-lg border border-slate-700/50 bg-slate-800/30 p-3 text-xs text-slate-500">
              无 VetoState 数据（29 域 runtime/event_veto_state.json
              缺失或未运行）
            </div>
          )}

          {/* 历史审计 */}
          <div>
            <div className="text-xs font-semibold text-slate-300 mb-2">
              最近审计历史（event_gate_audit · {history.length} 条）
            </div>
            {history.length === 0 ? (
              <div className="text-xs text-slate-500 italic">无审计记录</div>
            ) : (
              <div className="space-y-1.5">
                {history.map((h) => {
                  const key = h.audit_id || String(h.updated_at);
                  const open = expanded[key];
                  return (
                    <div
                      key={key}
                      className="rounded-lg border border-slate-700/50 bg-slate-800/20 p-2.5"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="text-slate-500 font-mono">
                            {h.audit_id || "—"}
                          </span>
                          <span className="text-slate-400">
                            {fmtTime(h.updated_at)}
                          </span>
                          <span
                            className={`px-1.5 py-0.5 rounded border ${stateColor(h.state)}`}
                          >
                            {h.state}
                          </span>
                          {h.macro?.available ? (
                            <span
                              className={`font-semibold ${directionColor(h.macro.direction)}`}
                            >
                              {h.macro.event_type} · {h.macro.direction} · conf=
                              {fmtNum(h.macro.confidence)}
                            </span>
                          ) : (
                            <span className="text-slate-500">
                              macro unavailable
                            </span>
                          )}
                        </div>
                        {h.macro?.chain_trace?.length > 0 && (
                          <button
                            onClick={() =>
                              setExpanded((p) => ({ ...p, [key]: !p[key] }))
                            }
                            className="text-[11px] text-indigo-400 hover:text-indigo-300 shrink-0"
                          >
                            {open
                              ? "收起链路"
                              : `展开链路 (${h.macro.chain_trace.length})`}
                          </button>
                        )}
                      </div>
                      {h.reason && (
                        <div className="text-[11px] text-slate-500 mt-1">
                          {h.reason}
                        </div>
                      )}
                      {open && h.macro?.chain_trace?.length > 0 && (
                        <div className="mt-2">
                          <ChainTrace trace={h.macro.chain_trace} compact />
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>

          {/* 影子平仓（G-15） */}
          <div>
            <div className="flex flex-wrap items-center gap-2 mb-2">
              <div className="text-xs font-semibold text-slate-300">
                影子平仓（would-close · {shadowCloses.length} 条）
              </div>
              <span className="text-[10px] px-1.5 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-400">
                影子 · 未真实成交
              </span>
            </div>
            <div className="text-[11px] text-slate-500 mb-2">
              影子模式只枚举“本会平”的逆向持仓、不下单；反事实 PnL
              为平仓后收益（&gt;0 表示平仓方向正确），仅供参考。
            </div>
            {shadowCloses.length === 0 ? (
              <div className="text-xs text-slate-500 italic">
                无影子平仓记录
              </div>
            ) : (
              <div className="space-y-1.5">
                {shadowCloses
                  .slice()
                  .reverse()
                  .map((s, i) => {
                    const pnl = s.would_be_pnl;
                    return (
                      <div
                        key={`${s.symbol}-${s.ts}-${i}`}
                        className="rounded-lg border border-amber-500/20 bg-amber-500/5 p-2.5"
                      >
                        <div className="flex flex-wrap items-center gap-2 text-xs">
                          <span className="text-[10px] px-1.5 py-0.5 rounded border border-amber-500/40 bg-amber-500/10 text-amber-400">
                            影子
                          </span>
                          <span className="font-mono text-slate-200">
                            {s.symbol || "—"}
                          </span>
                          <span
                            className={`font-semibold ${directionColor(s.pos_side)}`}
                          >
                            {s.pos_side || "—"}
                          </span>
                          <span className="text-slate-400">
                            {fmtTime(s.ts)}
                          </span>
                          <span className="text-slate-500">
                            强度 {fmtNum(s.veto_strength)}
                          </span>
                          <span className="text-slate-500">
                            距事件 {fmtNum(s.elapsed_h, 1)}h
                          </span>
                          {s.asset_class && (
                            <span className="text-slate-500">
                              {s.asset_class}
                            </span>
                          )}
                        </div>
                        <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 mt-1.5 text-[11px]">
                          <div>
                            <span className="text-slate-500">qty </span>
                            <span className="text-slate-200">
                              {fmtNum(s.qty, 4)}
                            </span>
                          </div>
                          <div>
                            <span className="text-slate-500">entry </span>
                            <span className="text-slate-200">
                              {fmtNum(s.entry_px, 4)}
                            </span>
                          </div>
                          <div>
                            <span className="text-slate-500">24h价 </span>
                            <span className="text-slate-200">
                              {fmtNum(s.px_24h_later, 4)}
                            </span>
                          </div>
                          <div>
                            <span className="text-slate-500">反事实PnL </span>
                            <span
                              className={
                                pnl == null
                                  ? "text-slate-400"
                                  : pnl > 0
                                    ? "text-emerald-400"
                                    : "text-red-400"
                              }
                            >
                              {pnl == null
                                ? "待回填"
                                : `${(pnl * 100).toFixed(2)}%`}
                            </span>
                          </div>
                        </div>
                      </div>
                    );
                  })}
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
