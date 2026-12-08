import { readFile } from 'fs/promises';
import path from 'path';

export type EventCycleOperation = 'state' | 'cases' | 'forecast' | 'calibration' | 'baseline';
export type EventCycleAvailability = 'ok' | 'partial' | 'none';

export interface EventCycleEnvelope<T = any> {
  ok: true;
  availability: EventCycleAvailability;
  degraded: string[];
  as_of: string;
  data: T | null;
}

const DEFAULT_ROOT = path.join(process.cwd(), '..', '29-事件驱动策略系统', 'runtime');

function none(asOf: string, reason: string | string[]): EventCycleEnvelope {
  return { ok: true, availability: 'none', degraded: Array.isArray(reason) ? reason : [reason], as_of: asOf, data: null };
}

function requestedAsOf(params: URLSearchParams, now: number): string | null {
  const raw = params.get('as_of');
  if (!raw) return new Date(now).toISOString();
  const parsed = Date.parse(raw);
  return Number.isFinite(parsed) ? new Date(parsed).toISOString() : null;
}

async function readJsonl(root: string, name: string): Promise<any[]> {
  const raw = await readFile(path.join(root, name), 'utf8');
  return raw.split('\n').filter((line) => line.trim()).map((line) => JSON.parse(line));
}

function withSnapshotState(snapshot: any, asOf: string, data: any): EventCycleEnvelope {
  const requested = Date.parse(asOf);
  const snapshotTime = Date.parse(snapshot.as_of);
  if (!Number.isFinite(snapshotTime) || requested < snapshotTime) return none(asOf, 'as_of_before_snapshot');
  const degraded = new Set<string>(snapshot.degraded || []);
  if (requested - snapshotTime > 86400_000) degraded.add('stale_data');
  return {
    ok: true,
    availability: snapshot.availability || (degraded.size ? 'partial' : 'ok'),
    degraded: [...degraded].sort(),
    as_of: asOf,
    data,
  };
}

export async function queryEventCycle(
  operation: EventCycleOperation,
  params: URLSearchParams = new URLSearchParams(),
  root: string = DEFAULT_ROOT,
  now: number = Date.now(),
): Promise<EventCycleEnvelope> {
  const asOf = requestedAsOf(params, now);
  if (!asOf) return none(new Date(now).toISOString(), 'bad_as_of');
  try {
    const snapshot = JSON.parse(await readFile(path.join(root, 'cycle_snapshot.json'), 'utf8'));
    if (operation === 'state') {
      const targets = snapshot.targets || {};
      const selected = targets['fomc:us_index'] || Object.values(targets)[0] || null;
      return withSnapshotState(snapshot, asOf, {
        regime: snapshot.regime,
        features: selected?.features || null,
        coverage: snapshot.coverage || null,
        targets: Object.keys(targets).sort(),
        shadow: true,
      });
    }
    if (operation === 'baseline') {
      const eventType = params.get('event_type');
      const bucket = params.get('bucket');
      const items = (snapshot.forecasts || [])
        .filter((item: any) =>
          (!eventType || item.target?.event_type === eventType) && (!bucket || item.target?.bucket === bucket),
        )
        .map((item: any) => ({
          target: item.target,
          analog: item.analog,
          primary_baseline: 'analog',
          shadow: true,
        }))
        .sort((a: any, b: any) => String(a.target?.release_at).localeCompare(String(b.target?.release_at)));
      if (!items.length) return none(asOf, 'no_baseline_forecast');
      return withSnapshotState(snapshot, asOf, { items, primary_baseline: 'analog', shadow: true });
    }
    if (operation === 'forecast') {
      const eventType = params.get('event_type');
      const bucket = params.get('bucket');
      const row = (snapshot.forecasts || []).find((item: any) =>
        (!eventType || item.target?.event_type === eventType) && (!bucket || item.target?.bucket === bucket),
      );
      if (!row) return none(asOf, 'no_matching_forecast');
      return withSnapshotState(snapshot, asOf, row);
    }
    if (operation === 'calibration') {
      const windowName = params.get('window') || 'registered';
      if (windowName !== 'registered') return none(asOf, 'window_not_preregistered');
      const eventType = params.get('event_type');
      const bucket = params.get('bucket');
      const groups = (snapshot.calibration?.groups || []).filter((row: any) =>
        (!eventType || row.event_type === eventType) && (!bucket || row.bucket === bucket),
      );
      if (!groups.length) return none(asOf, 'no_calibration_group');
      return withSnapshotState(snapshot, asOf, {
        overall: snapshot.calibration?.overall || { admitted: false, label: '仅观察' },
        eval_plan: snapshot.calibration?.eval_plan,
        predictions: snapshot.calibration?.predictions,
        shadow_events: snapshot.calibration?.shadow_events,
        groups,
      });
    }
    if (operation === 'cases') {
      if (Date.parse(asOf) < Date.parse(snapshot.as_of)) return none(asOf, 'as_of_before_snapshot');
      const eventType = params.get('event_type');
      const bucket = params.get('bucket');
      const limit = Math.min(Math.max(Number.parseInt(params.get('limit') || '50', 10) || 50, 1), 200);
      const forecast = (snapshot.forecasts || []).find((item: any) =>
        (!eventType || item.target?.event_type === eventType) && (!bucket || item.target?.bucket === bucket),
      );
      const distances = new Map<string, number>(
        (forecast?.analog?.neighbors || [])
          .filter((row: any) => row.distance !== null && row.distance !== undefined)
          .map((row: any) => [String(row.case_id), Number(row.distance)]),
      );
      const cases = await readJsonl(root, 'event_cases.jsonl');
      const items = cases
        .filter((row) => (!eventType || row.event_type === eventType) && (!bucket || row.bucket === bucket))
        .filter((row) => Date.parse(row.release_at) <= Date.parse(asOf))
        .sort((a, b) => String(b.release_at).localeCompare(String(a.release_at)))
        .slice(0, limit)
        .map((row) => ({
          ...row,
          similarity: distances.has(String(row.case_id)) ? { distance: distances.get(String(row.case_id)) } : null,
        }));
      if (!items.length) return none(asOf, 'no_cases');
      return withSnapshotState(snapshot, asOf, { items, limit });
    }
    return none(asOf, 'unsupported_operation');
  } catch {
    return none(asOf, 'snapshot_unavailable');
  }
}
