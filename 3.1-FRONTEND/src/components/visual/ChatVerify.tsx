'use client';

// 对话验收：自然语言 → 29 域 `scripts.ask`（19 取数 → 检索包 → 决策包 → LLM）。
// 前端零推理：只渲染后端返回的证据与回答；LLM 不可用时后端会给确定性证据摘要，
// 这里用「证据摘要」徽标如实标注，不把摘要伪装成模型结论。

import { useCallback, useEffect, useRef, useState } from 'react';

interface Citation {
  id: string;
  kind: string;
  label: string;
  detail: string;
}

interface Candidate {
  event_id?: string;
  event_type?: string | null;
  event_subtype?: string | null;
  bucket?: string | null;
  release_at?: string | null;
}

interface Analog {
  n_pool?: number | null;
  n?: number | null;
  k?: number | null;
  direction?: string | null;
  direction_prob?: Record<string, number> | null;
  hit_rate?: number | null;
  horizons?: Record<string, Record<string, number | null>> | null;
  degraded?: string[];
  neighbors?: { case_id?: string; release_at?: string; distance?: number; time_weight?: number }[];
}

interface Cycle {
  current_quadrant?: Record<string, number> | null;
  next_quadrant?: Record<string, number> | null;
  n?: number | null;
  degraded?: string[];
}

interface Market {
  pm_implied_bps?: number | null;
  tables_available?: boolean;
  degraded?: string[];
}

interface TextHit {
  rank?: number;
  snippet?: string | null;
  body?: string | null;
  body_available?: boolean;
}

interface TextEvidence {
  query?: string | null;
  n?: number;
  bodies_available?: number;
  hits?: TextHit[];
  degraded?: string[];
}

interface Frame {
  symbol?: string;
  frame_id?: string;
  bucket?: string | null;
  degraded?: string[];
}

interface Frames {
  frames?: Frame[];
  n?: number;
  degraded?: string[];
}

interface DecisionEvidence {
  verdict?: string;
  direction?: number;
  direction_source?: string;
  confidence?: number | null;
  p_mag?: { value?: number | null; tau_hi?: number | null; gate?: string; source?: string };
  sem?: { sem_dir?: number | null; promoted?: boolean };
  matrix_consensus?: { sign?: number; sub_type?: string | null; canonical_event_type?: string; degraded?: string[] };
  degraded?: string[];
}

interface ChatAnswer {
  ok?: boolean;
  mode?: 'event' | 'clarify';
  question?: string;
  answer?: string;
  answer_source?: string;
  reason?: string;
  as_of?: string;
  candidates?: Candidate[];
  citations?: Citation[];
  cited_ids?: string[];
  degraded?: string[];
  error?: string;
  evidence?: {
    event?: Candidate;
    analog?: Analog;
    cycle_prior?: Cycle;
    market_implied?: Market;
    text_evidence?: TextEvidence;
    asset_frames?: Frames;
    decision?: DecisionEvidence;
  };
  llm?: { used?: boolean; provider?: string | null; model?: string | null; reason?: string; latency_s?: number | null };
}

type ChatMessage =
  | { id: number; role: 'user'; text: string }
  | { id: number; role: 'assistant'; data: ChatAnswer };

const EXAMPLES = [
  'CPI 对 BTC 有什么影响？',
  'FOMC 对美股指数怎么看？',
  '非农对美元汇率的影响',
  'CPI 怎么看',
];

const VERDICT_TONE: Record<string, string> = {
  confirm: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
  veto: 'border-rose-500/30 bg-rose-500/10 text-rose-300',
  abstain: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
};

function fmt(value?: number | null, digits = 3): string {
  return value === null || value === undefined ? '—' : Number(value).toFixed(digits);
}

function pct(value?: number | null): string {
  return value === null || value === undefined ? '—' : `${(Number(value) * 100).toFixed(1)}%`;
}

function probText(map?: Record<string, number> | null): string {
  if (!map) return '—';
  const parts = Object.entries(map)
    .filter(([, value]) => value !== null && value !== undefined)
    .map(([key, value]) => `${key} ${pct(value)}`);
  return parts.length ? parts.join(' / ') : '—';
}

// 本机模型给的是绝对路径，徽标只显示末段目录名（如 Qwen3.5-4B-MLX-4bit）
function shortModel(model?: string | null): string {
  const text = String(model ?? '');
  return text.split('/').filter(Boolean).pop() ?? text;
}

function Chip({ text, tone = 'slate' }: { text: string; tone?: string }) {
  const tones: Record<string, string> = {
    slate: 'border-slate-700 bg-slate-900/60 text-slate-400',
    ok: 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300',
    warn: 'border-amber-500/30 bg-amber-500/10 text-amber-300',
    info: 'border-sky-500/30 bg-sky-500/10 text-sky-300',
    rose: 'border-rose-500/30 bg-rose-500/10 text-rose-300',
  };
  return (
    <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] ${tones[tone] ?? tones.slate}`}>
      {text}
    </span>
  );
}

function Card({
  title,
  children,
  tone = 'slate',
}: {
  title: string;
  children: React.ReactNode;
  tone?: string;
}) {
  const border =
    tone === 'warn'
      ? 'border-amber-500/20 bg-amber-500/5'
      : tone === 'rose'
        ? 'border-rose-500/20 bg-rose-500/5'
        : 'border-slate-800 bg-slate-900/40';
  return (
    <div className={`rounded-lg border px-3 py-2 ${border}`}>
      <p className="text-[10px] text-slate-500">{title}</p>
      <div className="mt-1 space-y-0.5 text-[11px] text-slate-300">{children}</div>
    </div>
  );
}

function CandidateList({
  candidates,
  disabled,
  onPick,
}: {
  candidates: Candidate[];
  disabled: boolean;
  onPick: (item: Candidate) => void;
}) {
  if (!candidates.length) return null;
  return (
    <div className="mt-2 flex flex-wrap gap-1.5">
      {candidates.map((item) => (
        <button
          key={`${item.event_id}-${item.bucket}`}
          type="button"
          disabled={disabled}
          onClick={() => onPick(item)}
          className="rounded-full border border-indigo-500/40 bg-indigo-500/10 px-2.5 py-1 text-[10px] text-indigo-200 transition hover:bg-indigo-500/20 disabled:opacity-50"
        >
          {item.event_type ?? '—'} · {item.bucket ?? '—'}
          <span className="ml-1 text-indigo-400/70">{(item.release_at ?? '').slice(0, 10)}</span>
        </button>
      ))}
    </div>
  );
}

function AnswerBlock({
  data,
  onPick,
  disabled,
}: {
  data: ChatAnswer;
  onPick: (question: string, candidate: Candidate) => void;
  disabled: boolean;
}) {
  if (!data.ok && data.error) {
    return (
      <div className="rounded-lg border border-rose-500/20 bg-rose-500/5 px-3 py-2 text-[11px] text-rose-300">
        链路不可用：{data.error}
        {data.reason ? ` · ${data.reason}` : ''}
      </div>
    );
  }

  const evidence = data.evidence;
  const decision = evidence?.decision;
  const answerSourceLabel = data.answer_source === 'llm' ? '模型推理' : data.answer_source === 'clarify' ? '待选定事件' : '证据摘要';

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-1.5">
        <Chip text={answerSourceLabel} tone={data.answer_source === 'llm' ? 'ok' : 'warn'} />
        {data.llm?.model ? <Chip text={`${data.llm.provider ?? ''} · ${shortModel(data.llm.model)}`} tone="info" /> : null}
        {data.as_of ? <Chip text={`as_of ${data.as_of.slice(0, 16)}Z`} /> : null}
        {evidence?.event ? <Chip text={`${evidence.event.event_type ?? '—'} · ${evidence.event.bucket ?? '—'}`} /> : null}
        {(data.degraded?.length ?? 0) > 0 ? <Chip text={`降级 ${data.degraded?.length} 项`} tone="warn" /> : null}
      </div>

      <p className="whitespace-pre-wrap break-words rounded-lg border border-slate-800 bg-slate-950/40 px-3 py-2 text-[12px] leading-relaxed text-slate-200">
        {data.answer || '（空回答）'}
      </p>

      {data.mode === 'clarify' ? (
        <div>
          <p className="text-[10px] text-slate-500">
            事件不唯一（{data.reason}），请点选后重问，系统不会替你猜：
          </p>
          <CandidateList
            candidates={data.candidates ?? []}
            disabled={disabled}
            onPick={(item) => onPick(data.question ?? '请概述该事件', item)}
          />
        </div>
      ) : null}

      {decision ? (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[10px] ${VERDICT_TONE[decision.verdict ?? ''] ?? VERDICT_TONE.abstain}`}>
            裁决 {decision.verdict ?? '—'}
          </span>
          <Chip text={`direction ${decision.direction ?? 0}（${decision.direction_source ?? 'none'}）`} />
          <Chip text={`p_mag ${fmt(decision.p_mag?.value)} / tau_hi ${fmt(decision.p_mag?.tau_hi)}`} />
          <Chip text={`矩阵 sign ${decision.matrix_consensus?.sign ?? 0}`} />
        </div>
      ) : null}

      {evidence?.analog ? (
        <div className="grid gap-2 sm:grid-cols-2">
          <Card title="历史类比池（12 近邻，不融合）">
            <p>
              池内 {evidence.analog.n_pool ?? '—'} · 入池 {evidence.analog.n ?? '—'} · k={evidence.analog.k ?? '—'}
            </p>
            <p>方向分布 {probText(evidence.analog.direction_prob)}</p>
            <p>
              历史方向 {evidence.analog.direction ?? '—'} · 命中率 {pct(evidence.analog.hit_rate)}
            </p>
            <p>
              20 日分位 p10 {fmt(evidence.analog.horizons?.['20d']?.p10)} / p50{' '}
              {fmt(evidence.analog.horizons?.['20d']?.p50)} / p90 {fmt(evidence.analog.horizons?.['20d']?.p90)}
            </p>
          </Card>
          <Card title="周期先验（象限 × 转移矩阵）">
            <p>当前 {probText(evidence.cycle_prior?.current_quadrant)}</p>
            <p>下一 {probText(evidence.cycle_prior?.next_quadrant)}</p>
            <p>样本 n={evidence.cycle_prior?.n ?? '—'}</p>
          </Card>
          <Card title="市场隐含（预测市场）">
            <p>pm_implied_bps {fmt(evidence.market_implied?.pm_implied_bps, 1)}</p>
            <p>PM 表可用 {String(evidence.market_implied?.tables_available ?? false)}</p>
          </Card>
          <Card title="资产横切面（40 域 leader）">
            {(evidence.asset_frames?.frames ?? []).length ? (
              (evidence.asset_frames?.frames ?? []).map((frame) => (
                <p key={frame.symbol}>
                  {frame.symbol} · {frame.bucket ?? '—'} · {frame.frame_id ?? '—'}
                </p>
              ))
            ) : (
              <p className="text-slate-500">无横切面（degraded 见下）</p>
            )}
          </Card>
        </div>
      ) : null}

      {evidence?.text_evidence ? (
        <Card title={`文本证据（41 检索 · 命中 ${evidence.text_evidence.n ?? 0} / 有正文 ${evidence.text_evidence.bodies_available ?? 0}）`}>
          {(evidence.text_evidence.hits ?? []).length ? (
            (evidence.text_evidence.hits ?? []).map((hit) => (
              <p key={hit.rank} className="line-clamp-2 text-slate-400">
                #{hit.rank} {hit.snippet ?? hit.body ?? '—'}
              </p>
            ))
          ) : (
            <p className="text-slate-500">无命中（{evidence.text_evidence.degraded?.join(', ') || '空结果'}）</p>
          )}
        </Card>
      ) : null}

      {(data.citations?.length ?? 0) > 0 ? (
        <div>
          <p className="text-[10px] text-slate-500">
            证据白名单（模型只能引用这些 id；实际引用 {data.cited_ids?.length ?? 0} 条）
          </p>
          <div className="mt-1 flex flex-wrap gap-1">
            {(data.citations ?? []).map((item) => (
              <span
                key={item.id}
                title={item.detail}
                className={`inline-flex items-center rounded border px-1.5 py-0.5 font-mono text-[9px] ${
                  data.cited_ids?.includes(item.id)
                    ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-300'
                    : 'border-slate-700 bg-slate-900/60 text-slate-500'
                }`}
              >
                {item.id}
              </span>
            ))}
          </div>
        </div>
      ) : null}

      {(data.degraded?.length ?? 0) > 0 ? (
        <div className="flex flex-wrap gap-1">
          {(data.degraded ?? []).map((item) => (
            <Chip key={item} text={item} tone={item.startsWith('llm') || item.startsWith('citation') ? 'warn' : 'slate'} />
          ))}
        </div>
      ) : null}
    </div>
  );
}

export function ChatVerify({ embedded = false }: { embedded?: boolean }) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const nextId = useRef(1);
  const endRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView({ block: 'end' });
  }, [messages, loading]);

  const ask = useCallback(async (question: string, eventId?: string) => {
    const text = question.trim();
    if (!text || loading) return;
    setError('');
    setLoading(true);
    const userId = nextId.current++;
    setMessages((prev) => [...prev, { id: userId, role: 'user', text: eventId ? `${text}（指定事件 ${eventId.slice(0, 8)}）` : text }]);
    try {
      const res = await fetch('/api/visual/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ question: text, event_id: eventId ?? '' }),
      });
      const data = (await res.json()) as ChatAnswer;
      setMessages((prev) => [...prev, { id: nextId.current++, role: 'assistant', data }]);
      if (!res.ok && !data.ok) setError(data.error ?? `HTTP ${res.status}`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [loading]);

  const pickCandidate = useCallback(
    (question: string, candidate: Candidate) => {
      if (!candidate.event_id) return;
      void ask(question, candidate.event_id);
    },
    [ask],
  );

  return (
    <section className="space-y-3">
      {!embedded && (
        <header>
          <h2 className="text-sm font-semibold text-slate-100">事件对话验收</h2>
          <p className="mt-1 text-[11px] text-slate-500">
            链路：19 统一取数 → 29 检索包（类比/周期/市场隐含/文本/横切面）→ 决策包（R1 门控 × R2 弃权 × 矩阵）→ LLM。
            无模型 key 时后端回退为确定性证据摘要，并显式标注「证据摘要」。
          </p>
        </header>
      )}

      <div className="min-h-[240px] space-y-3 rounded-lg border border-slate-800 bg-slate-950/30 p-3">
        {messages.length === 0 ? (
          <div className="space-y-2">
            <p className="text-[11px] text-slate-400">
              问一个事件问题，例如「CPI 对 BTC 有什么影响？」。系统只会引用自己算出的证据，不会编造。
            </p>
            <div className="flex flex-wrap gap-1.5">
              {EXAMPLES.map((item) => (
                <button
                  key={item}
                  type="button"
                  onClick={() => void ask(item)}
                  className="rounded-full border border-slate-700 bg-slate-900/60 px-2.5 py-1 text-[10px] text-slate-300 transition hover:border-indigo-500/40 hover:text-indigo-200"
                >
                  {item}
                </button>
              ))}
            </div>
          </div>
        ) : (
          messages.map((message) =>
            message.role === 'user' ? (
              <div key={message.id} className="flex justify-end">
                <p className="max-w-[85%] rounded-lg border border-indigo-500/30 bg-indigo-500/10 px-3 py-1.5 text-[11px] text-indigo-100">
                  {message.text}
                </p>
              </div>
            ) : (
              <div key={message.id} className="rounded-lg border border-slate-800 bg-slate-900/40 px-3 py-2">
                <AnswerBlock data={message.data} onPick={pickCandidate} disabled={loading} />
              </div>
            ),
          )
        )}
        {loading ? (
          <p className="text-[11px] text-slate-500">推理中（取数 + 检索 + 决策 + 模型）…</p>
        ) : null}
        <div ref={endRef} />
      </div>

      {error ? (
        <p className="rounded-lg border border-rose-500/20 bg-rose-500/5 px-3 py-1.5 text-[11px] text-rose-300">
          {error}
        </p>
      ) : null}

      <form
        onSubmit={(event) => {
          event.preventDefault();
          const text = input;
          setInput('');
          void ask(text);
        }}
        className="flex gap-2"
      >
        <input
          value={input}
          onChange={(event) => setInput(event.target.value)}
          placeholder="例：CPI 超预期后，BTC 未来两周的历史表现如何？"
          maxLength={500}
          className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-[12px] text-slate-200 placeholder:text-slate-600 focus:border-indigo-500/50 focus:outline-none"
        />
        <button
          type="submit"
          disabled={loading || !input.trim()}
          className="rounded-lg border border-indigo-500/40 bg-indigo-500/15 px-4 py-2 text-[12px] text-indigo-200 transition hover:bg-indigo-500/25 disabled:opacity-40"
        >
          发送
        </button>
      </form>

      <p className="text-[10px] text-slate-600">
        证据口径：类比池 12 近邻 + 5 年半衰期；周期先验为象限×转移矩阵；R2 未落地时 direction 恒 0（只门控不反转）；
        缺失一律显式降级，不补 0、不插值。
      </p>
    </section>
  );
}

export default ChatVerify;
