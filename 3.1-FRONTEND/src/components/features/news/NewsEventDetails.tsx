'use client';

import type { ReactNode } from 'react';
import { V3Badge } from '@/components';
import {
  FILTER_REASON_LABELS,
  MAPPING_SOURCE_LABELS,
  REVIEW_REASON_LABELS,
  assetLabel,
  event29Label,
  fmtNumber,
  fmtPct,
  type NewsItem,
} from './news-types';

const PART_LABELS: Record<string, string> = {
  type: '类型匹配',
  sentiment: '情绪',
  recency: '时效',
  source: '来源',
  corroboration: '多源印证',
  crypto_boost: '加密加权',
};

const QUALITY_NOTE_LABELS: Record<string, string> = {
  actor_missing: '主体缺失',
  surprise_missing: '预期差缺失',
  capacity_missing: '承接力缺失',
  positioning_missing: '仓位数据缺失',
};

function Field({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="min-w-0">
      <span className="text-slate-600">{label}</span>
      <div className="text-slate-300 break-words">{value ?? '--'}</div>
    </div>
  );
}

/** 展开行：新闻事实、实体、影响力分项与29事件先验分区展示。 */
export function NewsEventDetails({ item }: { item: NewsItem }) {
  const event = item.event29;
  const tags = item.tags ?? {};
  const targets = event?.targets ?? [];
  const entities = item.entities ?? [];
  const regions = tags.region ?? [];
  const assetClasses = tags.asset_class ?? [];

  return (
    <div className="space-y-3 rounded-lg border border-slate-700/30 bg-slate-900/30 p-3 text-[10px]">
      <section>
        <p className="mb-2 font-medium text-slate-400">新闻事实与标签</p>
        <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
          <Field label="发布主体" value={tags.actor || event?.actor} />
          <Field label="地区" value={regions.length ? regions.join(' / ') : '--'} />
          <Field label="影响范围" value={item.scope || '--'} />
          <Field label="资产类别" value={assetClasses.length ? assetClasses.map(assetLabel).join(' / ') : '--'} />
          <Field label="事件叶子类型" value={item.event_type || tags.event_type || '--'} />
          <Field label="标签置信度" value={fmtPct(tags.confidence)} />
          <Field label="情绪置信度" value={fmtPct(item.sentiment?.confidence)} />
          <Field label="原始来源" value={item.origin || '--'} />
          <Field label="来源 / 去重" value={`${item.source_count ?? 1} 源 / ${item.dup_count ?? 0} 条合并`} />
          <Field label="语言 / 重算" value={`${item.lang || '--'} / ${item.recomputed ? '是' : '否'}`} />
        </div>
      </section>

      {entities.length > 0 && (
        <section>
          <p className="mb-1.5 font-medium text-slate-400">关联实体（{entities.length}）</p>
          <div className="flex flex-wrap gap-1.5">
            {entities.map((entity, index) => (
              <span
                key={`${entity.symbol || entity.name || index}`}
                className="rounded border border-indigo-500/20 bg-indigo-500/10 px-2 py-1 text-indigo-200"
                title={[entity.role, entity.exchange, entity.evidence].filter(Boolean).join(' · ')}
              >
                {entity.name || entity.symbol || '未知实体'}
                {entity.symbol ? ` · ${entity.symbol}` : ''}
                {entity.role ? ` · ${entity.role}` : ''}
                {typeof entity.confidence === 'number' ? ` · ${fmtPct(entity.confidence)}` : ''}
              </span>
            ))}
          </div>
        </section>
      )}

      <section>
        <p className="mb-1.5 font-medium text-slate-400">影响力评分明细</p>
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {Object.entries(PART_LABELS).map(([key, label]) => (
            <span key={key} className="text-slate-500">
              {label} <span className="text-slate-300">{fmtNumber(item.parts?.[key], 3)}</span>
            </span>
          ))}
        </div>
      </section>

      <section className="border-t border-slate-700/30 pt-2">
        <div className="mb-2 flex flex-wrap items-center gap-1.5">
          <p className="font-medium text-slate-400">29 事件质量与矩阵先验</p>
          <V3Badge variant="default" label="非价格预测 / 非开仓建议" />
          {event && (
            <V3Badge
              variant={event.passes_news_filter ? (event.tighten_only ? 'warning' : 'info') : 'default'}
              label={FILTER_REASON_LABELS[event.filter_reason || ''] || event.filter_reason || '未评估'}
            />
          )}
        </div>
        {!event ? (
          <p className="text-slate-600">29 只读画像不可用，新闻原始字段不受影响。</p>
        ) : (
          <>
            <div className="grid grid-cols-2 gap-2 md:grid-cols-5">
              <Field label="canonical 事件" value={event29Label(event.event_type_29)} />
              <Field label="映射依据" value={MAPPING_SOURCE_LABELS[event.mapping_source || 'none'] || event.mapping_source || '--'} />
              <Field label="子类型" value={event.sub_type || '--'} />
              <Field label="可信度" value={fmtNumber(event.credibility, 3)} />
              <Field label="承接力" value={fmtNumber(event.capacity, 3)} />
              <Field label="质量分" value={fmtNumber(event.quality, 3)} />
              <Field
                label="预期差"
                value={event.surprise === null || event.surprise === undefined ? '--' : String(event.surprise)}
              />
              <Field label="多源印证" value={fmtNumber(event.corroboration, 3)} />
              <Field label="强度乘数" value={fmtNumber(event.strength_multiplier, 3)} />
              <Field label="仅收紧" value={event.tighten_only ? '是' : '否'} />
              <Field
                label="降级原因"
                value={(event.quality_notes ?? [])
                  .map((note) => QUALITY_NOTE_LABELS[note] || note)
                  .join('、') || '无'}
              />
            </div>
            {event.needs_review && (
              <p className="mt-2 rounded border border-amber-500/20 bg-amber-500/5 px-2 py-1 text-[10px] text-amber-400/90">
                分类待复核：{(event.review_reasons ?? []).map((reason) => REVIEW_REASON_LABELS[reason] || reason).join('、')}。
                已隐藏资产方向，避免把推断或上游标签冲突当成交易结论。
                {!!event.suppressed_target_count && `（抑制 ${event.suppressed_target_count} 个方向映射）`}
              </p>
            )}
            {event.tighten_only && !event.needs_review && (
              <p className="mt-2 text-[10px] text-amber-400/80">
                该事件在 29 口径中仅允许收紧；以下矩阵先验不进入 News 的可复核方向聚合，也不构成开仓或平仓建议。
              </p>
            )}
            {targets.length > 0 ? (
              <div className="mt-2 flex flex-wrap gap-1.5">
                {targets.slice(0, 24).map((target) => (
                  <span
                    key={`${target.kind}-${target.target}`}
                    className={`rounded px-1.5 py-0.5 ${
                      target.direction === 'long'
                        ? 'bg-emerald-500/10 text-emerald-300'
                        : target.direction === 'short'
                          ? 'bg-rose-500/10 text-rose-300'
                          : 'bg-slate-700/40 text-slate-400'
                    }`}
                    title={`事件矩阵 sign=${target.sign}；bucket=${target.bucket || '--'}`}
                  >
                    {assetLabel(target.target)} {target.direction === 'long' ? '+' : target.direction === 'short' ? '-' : '·'}
                  </span>
                ))}
                {targets.length > 24 && <span className="text-slate-500">+{targets.length - 24}</span>}
              </div>
            ) : (
              <p className="mt-1.5 text-slate-600">
                {event.needs_review ? '分类复核前不展示资产方向。' : '该事件暂无可映射的资产方向先验。'}
              </p>
            )}
          </>
        )}
      </section>
    </div>
  );
}
