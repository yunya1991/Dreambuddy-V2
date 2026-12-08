'use client';

import { useEffect, useMemo, useState } from 'react';
import { RegimeQuadrantCard, type CycleRegime } from './RegimeQuadrantCard';
import { AnalogCaseTable, type AnalogCase } from './AnalogCaseTable';
import {
  ForecastFanChart,
  type ForecastData,
  type HorizonDistribution,
} from './ForecastFanChart';
import { FedIndicatorGrid } from './FedIndicatorGrid';
import { CalibrationBadge, type CalibrationData } from './CalibrationBadge';

interface ApiEnvelope<T> {
  ok: boolean;
  availability: 'ok' | 'partial' | 'none';
  degraded: string[];
  as_of: string;
  data: T | null;
}

interface StateData {
  regime: CycleRegime | null;
  features: Record<string, unknown> | null;
  coverage: Record<string, unknown> | null;
  shadow: boolean;
}

interface CasesData {
  items: AnalogCase[];
}

type LoadResult<T> = { envelope: ApiEnvelope<T> | null; error: string | null };

const EMPTY_RESULT = { envelope: null, error: null };

const QUADRANT_LABELS: Record<string, string> = {
  reflation: '再通胀',
  recovery: '复苏',
  overheat: '过热',
  stagflation: '滞胀',
  unknown: '未知',
};

const DEGRADED_LABELS: Record<string, string> = {
  low_n: '低样本',
  stale_data: '数据过期',
  macro_missing: '宏观数据缺失',
  no_analog_history: '历史类比缺失',
  no_cases: '历史案例缺失',
  no_predictions: '样本外预测缺失',
  pm_missing: '预测市场维度缺失',
};

const EVENT_OPTIONS = [
  ['fomc', 'FOMC'],
  ['cpi', 'CPI'],
  ['nfp', '非农'],
  ['ppi', 'PPI'],
  ['pmi', 'PMI'],
  ['gdp', 'GDP'],
  ['retail_sales', '零售销售'],
] as const;

const BUCKET_OPTIONS = [
  ['crypto_l1l2', 'Crypto L1/L2'],
  ['crypto_l3l4', 'Crypto L3/L4'],
  ['us_index', 'US 指数'],
  ['us_etf', 'US ETF'],
  ['us_stock', 'US 个股'],
  ['precious_metal', '贵金属'],
  ['rates_credit', '利率/信用'],
  ['fx', '外汇'],
] as const;

function finite(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function pct(value: number | null | undefined, digits = 2): string {
  return finite(value) ? `${(value * 100).toFixed(digits)}%` : '—';
}

function coverageText(coverage: Record<string, unknown> | null | undefined): string {
  if (!coverage) return '—';
  const entries = Object.entries(coverage);
  if (entries.length === 0) return '—';
  return entries
    .filter(([, value]) => value === null || ['string', 'number', 'boolean'].includes(typeof value))
    .map(([key, value]) => `${key}=${String(value)}`)
    .join(' · ') || '详见数据降级';
}

function ErrorBlock({ message }: { message: string }) {
  return (
    <div className="rounded-lg border border-red-500/30 bg-red-500/5 p-3 text-xs text-red-400">
      加载失败：{message}
    </div>
  );
}

function UnavailableBlock({ text, degraded }: { text: string; degraded: string[] }) {
  return (
    <div className="rounded-lg border border-amber-500/30 bg-amber-500/5 p-3 text-xs text-amber-300/90">
      <p>{text}</p>
      {degraded.length > 0 && <p className="mt-1 text-[10px]">降级原因：{degraded.join('、')}</p>}
    </div>
  );
}

function CurrentVsAnalog({ data }: { data: ForecastData }) {
  const analog = data.analog;
  const row: HorizonDistribution | undefined = analog?.horizons?.['20d'];
  const n = row?.n ?? analog?.n;
  const lowN = finite(n) && n < 8;
  return (
    <section aria-label="现状 vs 历史类比" className="min-w-0 space-y-2">
      <div>
        <h2 className="text-xs font-semibold text-slate-200">现状 vs 历史类比</h2>
        <p className="text-[11px] text-slate-500">当前门禁结论与历史邻域只读对照，不回写交易参数。</p>
      </div>
      <div className="grid min-w-0 grid-cols-1 md:grid-cols-2 gap-3">
        <article className="rounded-lg border border-slate-700/50 bg-slate-800/30 p-3">
          <div className="text-[10px] text-slate-500">现状输出 · 当前门禁</div>
          <div className="mt-1 text-sm font-semibold text-indigo-300">
            {data.current?.direction || '—'}
          </div>
          <div className="mt-1 text-[10px] text-slate-500">n={data.current?.n ?? '—'} · shadow</div>
        </article>
        <article
          className={`rounded-lg border border-slate-700/50 bg-slate-800/30 p-3 ${
            lowN ? 'opacity-50 grayscale' : ''
          }`}
        >
          <div className="text-[10px] text-slate-500">历史类比 · 20d 分布</div>
          <div className="mt-1 text-sm font-semibold text-slate-200">中位 {pct(row?.p50)}</div>
          <div className="mt-1 text-[10px] text-slate-400">
            P10–P90 {pct(row?.p10)} / {pct(row?.p90)}
          </div>
          <div className="mt-1 flex flex-wrap gap-x-2 text-[10px] text-slate-500">
            <span>n={n ?? '—'}</span>
            <span>n_eff={finite(row?.n_eff ?? analog?.n_eff) ? (row?.n_eff ?? analog?.n_eff)!.toFixed(1) : '—'}</span>
            <span>命中率 {pct(analog?.hit_rate, 1)}</span>
            {lowN && <span>低样本</span>}
          </div>
        </article>
      </div>
    </section>
  );
}

export function HistoricalCyclePanel() {
  const [eventType, setEventType] = useState('fomc');
  const [bucket, setBucket] = useState('crypto_l1l2');
  const [refreshKey, setRefreshKey] = useState(0);
  const [loading, setLoading] = useState(true);
  const [showCases, setShowCases] = useState(false);
  const [showFed, setShowFed] = useState(false);
  const [stateResult, setStateResult] = useState<LoadResult<StateData>>(EMPTY_RESULT);
  const [forecastResult, setForecastResult] = useState<LoadResult<ForecastData>>(EMPTY_RESULT);
  const [casesResult, setCasesResult] = useState<LoadResult<CasesData>>(EMPTY_RESULT);
  const [calibrationResult, setCalibrationResult] = useState<LoadResult<CalibrationData>>(EMPTY_RESULT);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    const params = new URLSearchParams({ event_type: eventType, bucket });
    const caseParams = new URLSearchParams({ event_type: eventType, bucket, limit: '20' });
    const calibrationParams = new URLSearchParams({
      event_type: eventType,
      bucket,
      window: 'registered',
    });

    async function request<T>(url: string): Promise<LoadResult<T>> {
      try {
        const response = await fetch(url, { cache: 'no-store' });
        const body = (await response.json()) as ApiEnvelope<T> & { error?: string };
        if (!response.ok || body.ok !== true) {
          throw new Error(body.error || `HTTP ${response.status || 'error'}`);
        }
        return { envelope: body, error: null };
      } catch (error) {
        return { envelope: null, error: String(error) };
      }
    }

    void Promise.all([
      request<StateData>('/api/fundamental/event-cycle/state'),
      request<ForecastData>(`/api/fundamental/event-cycle/forecast?${params.toString()}`),
      request<CasesData>(`/api/fundamental/event-cycle/cases?${caseParams.toString()}`),
      request<CalibrationData>(`/api/fundamental/event-cycle/calibration?${calibrationParams.toString()}`),
    ]).then(([state, forecast, cases, calibration]) => {
      if (!alive) return;
      setStateResult(state);
      setForecastResult(forecast);
      setCasesResult(cases);
      setCalibrationResult(calibration);
      setLoading(false);
    });

    return () => {
      alive = false;
    };
  }, [eventType, bucket, refreshKey]);

  const stateEnvelope = stateResult.envelope;
  const forecastEnvelope = forecastResult.envelope;
  const casesEnvelope = casesResult.envelope;
  const calibrationEnvelope = calibrationResult.envelope;
  const stateData = stateEnvelope?.data;
  const forecastData = forecastEnvelope?.data;
  const casesData = casesEnvelope?.data;
  const calibrationData = calibrationEnvelope?.data;
  const analog = forecastData?.analog;
  const analogN = analog?.n ?? analog?.horizons?.['20d']?.n;
  const asOf =
    stateEnvelope?.as_of || forecastEnvelope?.as_of || casesEnvelope?.as_of || calibrationEnvelope?.as_of;
  const quadrant = stateData?.regime?.quadrant || 'unknown';
  const degraded = useMemo(() => {
    const values = [
      ...(stateEnvelope?.degraded || []),
      ...(forecastEnvelope?.degraded || []),
      ...(casesEnvelope?.degraded || []),
      ...(calibrationEnvelope?.degraded || []),
      ...(analog?.degraded || []),
      ...(forecastData?.cycle?.degraded || []),
    ];
    return Array.from(new Set(values));
  }, [stateEnvelope, forecastEnvelope, casesEnvelope, calibrationEnvelope, analog, forecastData]);

  return (
    <div className="min-w-0 max-w-full space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-sm font-bold text-slate-200">历史周期推演</h2>
          <p className="text-xs text-slate-500">象限 × 历史类比 × 周期先验 × 样本外校准，仅供只读研究。</p>
        </div>
        <div className="flex flex-wrap items-end gap-2">
          <label className="text-[10px] text-slate-500">
            <span className="mb-1 block">事件类型</span>
            <select
              value={eventType}
              onChange={(event) => setEventType(event.target.value)}
              className="rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-300"
            >
              {EVENT_OPTIONS.map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <label className="text-[10px] text-slate-500">
            <span className="mb-1 block">资产桶</span>
            <select
              value={bucket}
              onChange={(event) => setBucket(event.target.value)}
              className="max-w-36 rounded border border-slate-700 bg-slate-900 px-2 py-1.5 text-xs text-slate-300"
            >
              {BUCKET_OPTIONS.map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          <button
            type="button"
            onClick={() => setRefreshKey((value) => value + 1)}
            className="rounded-lg bg-indigo-600/20 px-3 py-1.5 text-xs text-indigo-400 hover:bg-indigo-600/30"
          >
            刷新
          </button>
        </div>
      </div>

      <div className="min-w-0 rounded-lg border border-slate-700/50 bg-slate-900/30 p-3 text-[11px]">
        <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2">
          <span className="rounded border border-amber-500/50 bg-amber-500/15 px-2 py-1 font-semibold text-amber-300">
            影子 / 未参与实盘
          </span>
          <span className="text-slate-500">as_of</span>
          <time className="break-all font-mono text-slate-300">{asOf || '—'}</time>
          <span className="rounded border border-indigo-500/30 bg-indigo-500/10 px-1.5 py-0.5 text-indigo-300">
            象限 {QUADRANT_LABELS[quadrant] || quadrant}
          </span>
          <span data-testid="cycle-sample-count" className={finite(analogN) && analogN < 8 ? 'text-slate-500' : 'text-slate-300'}>
            n={analogN ?? '—'} · n_eff={finite(analog?.n_eff) ? analog.n_eff.toFixed(1) : '—'}
            {finite(analogN) && analogN < 8 ? ' · 低样本' : ''}
          </span>
          <span className="break-all text-slate-500">
            数据覆盖：{coverageText(stateData?.coverage)}
          </span>
          <span className={`break-all ${degraded.length ? 'text-amber-400' : 'text-slate-500'}`}>
            数据降级：{degraded.length ? degraded.map((item) => DEGRADED_LABELS[item] || item).join('、') : '无'}
          </span>
        </div>
      </div>

      {loading && <div role="status" className="text-xs text-slate-500">分块加载中…</div>}

      {stateResult.error ? (
        <ErrorBlock message={stateResult.error} />
      ) : stateEnvelope?.availability === 'none' ? (
        <UnavailableBlock
          text="缺少宏观增长/通胀与象限数据。请补齐 INDPRO、CPI/PCE 及有效覆盖后重试。"
          degraded={stateEnvelope.degraded}
        />
      ) : stateData ? (
        <RegimeQuadrantCard
          regime={stateData.regime}
          nextQuadrant={forecastData?.cycle?.next_quadrant}
        />
      ) : !loading ? (
        <UnavailableBlock text="状态数据为空。请检查 regime 日频产物与特征快照。" degraded={[]} />
      ) : null}

      {forecastResult.error ? (
        <ErrorBlock message={forecastResult.error} />
      ) : forecastEnvelope?.availability === 'none' ? (
        <UnavailableBlock
          text="缺少历史类比或周期先验数据。请补齐历史案例 outcome、行情收益与象限转移矩阵后重试。"
          degraded={forecastEnvelope.degraded}
        />
      ) : forecastData ? (
        <>
          <CurrentVsAnalog data={forecastData} />
          <ForecastFanChart data={forecastData} />
        </>
      ) : !loading ? (
        <UnavailableBlock text="预测数据为空。请检查 analog 与 cycle 产物。" degraded={[]} />
      ) : null}

      <section className="min-w-0 rounded-lg border border-slate-700/50 bg-slate-800/20">
        <button
          type="button"
          aria-expanded={showCases}
          aria-controls="historical-analog-cases"
          onClick={() => setShowCases((value) => !value)}
          className="flex w-full min-w-0 items-center justify-between gap-2 px-3 py-2.5 text-left"
        >
          <span className="text-xs font-semibold text-slate-300">历史案例</span>
          <span className="text-[10px] text-slate-500">
            n={casesData?.items.length ?? 0} · {showCases ? '收起' : '展开'}
          </span>
        </button>
        {showCases && (
          <div id="historical-analog-cases" className="min-w-0 border-t border-slate-700/50 p-3">
            {casesResult.error ? (
              <ErrorBlock message={casesResult.error} />
            ) : casesEnvelope?.availability === 'none' ? (
              <UnavailableBlock
                text="缺少历史案例与收益结局。请回填 event_cases.jsonl 及 outcome 后重试。"
                degraded={casesEnvelope.degraded}
              />
            ) : (
              <AnalogCaseTable items={casesData?.items || []} />
            )}
          </div>
        )}
      </section>

      <section className="min-w-0 rounded-lg border border-slate-700/50 bg-slate-800/20">
        <button
          type="button"
          aria-expanded={showFed}
          aria-controls="fed-cycle-indicators"
          onClick={() => setShowFed((value) => !value)}
          className="flex w-full items-center justify-between gap-2 px-3 py-2.5 text-left"
        >
          <span className="text-xs font-semibold text-slate-300">美联储指标</span>
          <span className="text-[10px] text-slate-500">{showFed ? '收起' : '展开'}</span>
        </button>
        {showFed && (
          <div id="fed-cycle-indicators" className="min-w-0 border-t border-slate-700/50 p-3">
            {stateData?.features ? (
              <FedIndicatorGrid features={stateData.features} />
            ) : (
              <UnavailableBlock
                text="缺少宏观特征快照。请补齐收益率曲线、通胀、就业、NFCI 与政策路径数据。"
                degraded={stateEnvelope?.degraded || []}
              />
            )}
          </div>
        )}
      </section>

      {calibrationResult.error ? (
        <ErrorBlock message={calibrationResult.error} />
      ) : calibrationEnvelope?.availability === 'none' ? (
        <UnavailableBlock
          text="缺少样本外预测与结果回写。请积累 shadow 预测并完成 walk-forward 校准后重试。"
          degraded={calibrationEnvelope.degraded}
        />
      ) : calibrationData ? (
        <CalibrationBadge overall={calibrationData.overall} groups={calibrationData.groups} />
      ) : !loading ? (
        <UnavailableBlock text="校准数据为空。请检查预注册窗口与回写产物。" degraded={[]} />
      ) : null}

      <footer className="rounded-lg border border-slate-700/40 bg-slate-900/20 p-3 text-[10px] leading-5 text-slate-500">
        方法与口径：analog 为唯一主基线，current 与 cycle 仅作独立对照，禁止融合；分位带为历史经验分布而非收益承诺。
        所有分组保留 n / n_eff，低样本灰显；校准须使用 walk-forward 与预注册窗口，未过准入门仅供参考。
      </footer>
    </div>
  );
}

export default HistoricalCyclePanel;
