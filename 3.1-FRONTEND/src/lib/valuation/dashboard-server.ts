import { execFile } from 'child_process';
import path from 'path';
import { promisify } from 'util';
import { NextResponse } from 'next/server';

const execFileAsync = promisify(execFile);

// 云端 systemd 仅注入 COGNITIVE_PYTHON（指向带 numpy 等依赖的 venv）；
// 必须优先使用，否则系统 python3 缺依赖会导致估值接口运行时 500。
const PYTHON_BIN = process.env.COGNITIVE_PYTHON || process.env.PYTHON || 'python3';

type Command = 'overview' | 'detail' | 'coverage' | 'hypotheses' | 'methods';
type CacheEntry = { at: number; data: unknown };
type InflightEntry = { promise: Promise<unknown> };

const COMMANDS = new Set<Command>([
  'overview',
  'detail',
  'coverage',
  'hypotheses',
  'methods',
]);
const TTL_MS: Record<Command, number> = {
  overview: 30_000,
  detail: 30_000,
  coverage: 300_000,
  hypotheses: 60_000,
  methods: 300_000,
};
const TIMEOUT_MS: Record<Command, number> = {
  overview: 60_000,
  detail: 60_000,
  coverage: 60_000,
  hypotheses: 30_000,
  methods: 30_000,
};
const STATUS_VALUES = new Set([
  'all',
  'allowed',
  'not_allowed',
  'not_emitted',
  'method_not_configured',
  'computed_on_demand',
]);
const SAFE_MESSAGES: Record<string, string> = {
  invalid_symbol: 'symbol 缺失或格式非法',
  symbol_not_registered: '该资产未登记到估值 peer group',
  invalid_status: '资产状态筛选值非法',
  invalid_query: '查询参数不合法',
  latest_snapshot_invalid: '最新估值快照不可用',
  registry_invalid: '估值 peer 注册表不可用',
  dal_unavailable: '估值数据库不可读',
  coverage_unavailable: '覆盖质量暂时不可用',
  report_invalid: '审计报告格式无效',
};

const cache = new Map<string, CacheEntry>();
const inflight = new Map<string, InflightEntry>();

function repoRoot(): string {
  return process.env.DREAMBUDDY_ROOT || path.resolve(process.cwd(), '..');
}

function errorResponse(code: string, message: string, status: number) {
  return NextResponse.json(
    { success: false, error: { code, message } },
    { status },
  );
}

function parseBoolean(value: string | null, name: string): boolean {
  if (value === null || value === '') return false;
  if (value === 'true' || value === '1') return true;
  if (value === 'false' || value === '0') return false;
  throw new QueryError('invalid_query', `${name} 必须为布尔值`, 400);
}

class QueryError extends Error {
  code: string;
  status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.code = code;
    this.status = status;
  }
}

function buildArgs(command: Command, params: URLSearchParams): string[] {
  const args = ['-m', 'valuation.dashboard_cli', command];
  const read = (key: string) => params.get(key);
  const append = (flag: string, value: string | null, maxLength: number) => {
    if (value === null || value === '') return;
    if (value.length > maxLength) {
      throw new QueryError('invalid_query', `${flag} 参数过长`, 400);
    }
    args.push(flag, value);
  };

  if (command === 'overview') {
    const status = read('status');
    if (status && !STATUS_VALUES.has(status)) {
      throw new QueryError('invalid_status', '资产状态筛选值非法', 400);
    }
    append('--asset-class', read('asset_class'), 64);
    append('--peer-group', read('peer_group'), 128);
    append('--status', status, 64);
    append('--q', read('q'), 64);
    if (parseBoolean(read('allowed_only'), 'allowed_only')) {
      args.push('--allowed-only');
    }
  } else if (command === 'detail') {
    const symbol = (read('symbol') || '').trim().toUpperCase();
    if (!symbol || symbol.length > 32 || !/^[A-Z0-9._-]+$/.test(symbol)) {
      throw new QueryError('invalid_symbol', 'symbol 缺失或格式非法', 400);
    }
    args.push('--symbol', symbol);
  }

  for (const key of params.keys()) {
    const allowed = command === 'overview'
      ? new Set(['asset_class', 'peer_group', 'status', 'allowed_only', 'q'])
      : command === 'detail'
        ? new Set(['symbol'])
        : new Set<string>();
    if (!allowed.has(key)) {
      throw new QueryError('invalid_query', `不支持的查询参数: ${key}`, 400);
    }
  }
  return args;
}

function cacheKey(command: Command, args: string[]): string {
  return `${command}:${args.slice(3).join('\u0000')}`;
}

function cliEnvironment(): NodeJS.ProcessEnv {
  const root = repoRoot();
  const memoryL4Path = path.join(root, '11-易经推理系统', 'scripts', 'memory_l4');
  const pythonPath = path.join(memoryL4Path, 'force_vector');
  return {
    ...process.env,
    // valuation 的相对导入只依赖本目录；前置 force_vector 可避免执行上层
    // __init__.py。保留 memory_l4 以兼容部署环境中的其他包级依赖。
    PYTHONPATH: [pythonPath, memoryL4Path, process.env.PYTHONPATH]
      .filter(Boolean)
      .join(path.delimiter),
    ...(process.env.VALUATION_SNAPSHOT_DIR
      ? { VALUATION_SNAPSHOT_DIR: process.env.VALUATION_SNAPSHOT_DIR }
      : {}),
    ...(process.env.VALUATION_DAL_PATH
      ? { VALUATION_DAL_PATH: process.env.VALUATION_DAL_PATH }
      : {}),
    ...(process.env.VALUATION_BACKTEST_REPORT
      ? { VALUATION_BACKTEST_REPORT: process.env.VALUATION_BACKTEST_REPORT }
      : {}),
    ...(process.env.VALUATION_INTERVAL_REPORT
      ? { VALUATION_INTERVAL_REPORT: process.env.VALUATION_INTERVAL_REPORT }
      : {}),
  };
}

async function execute(command: Command, args: string[]): Promise<unknown> {
  const root = repoRoot();
  const { stdout } = await execFileAsync(PYTHON_BIN, args, {
    cwd: root,
    env: cliEnvironment(),
    timeout: TIMEOUT_MS[command],
    maxBuffer: 10 * 1024 * 1024,
    killSignal: 'SIGKILL',
  });
  let parsed: {
    success?: boolean;
    data?: unknown;
    error?: { code?: unknown; http_status?: unknown };
  };
  try {
    parsed = JSON.parse(String(stdout).trim()) as typeof parsed;
  } catch {
    throw new QueryError('invalid_cli_response', '估值查询返回无效结果', 503);
  }
  if (!parsed || parsed.success !== true) {
    const code = String(parsed?.error?.code || 'query_failed');
    const status = Number(parsed?.error?.http_status || 503);
    throw new QueryError(code, SAFE_MESSAGES[code] || '估值查询失败', status);
  }
  return parsed.data;
}

export async function handleValuationRequest(
  segments: string[],
  params: URLSearchParams,
  method = 'GET',
) {
  if (method !== 'GET') {
    return NextResponse.json(
      { success: false, error: { code: 'method_not_allowed', message: '仅支持 GET' } },
      { status: 405, headers: { Allow: 'GET' } },
    );
  }
  if (segments.length !== 2 || segments[0] !== 'valuation') {
    return errorResponse('not_found', '估值接口不存在', 404);
  }
  const command = segments[1] as Command;
  if (!COMMANDS.has(command)) {
    return errorResponse('not_found', '估值查询不存在', 404);
  }

  let args: string[];
  try {
    args = buildArgs(command, params);
  } catch (error) {
    if (error instanceof QueryError) {
      return errorResponse(error.code, error.message, error.status);
    }
    return errorResponse('invalid_query', '查询参数不合法', 400);
  }

  const key = cacheKey(command, args);
  const cached = cache.get(key);
  if (cached && Date.now() - cached.at < TTL_MS[command]) {
    return NextResponse.json({ success: true, data: cached.data });
  }
  const pending = inflight.get(key);
  if (pending) {
    try {
      const data = await pending.promise;
      return NextResponse.json({ success: true, data });
    } catch (error) {
      return toErrorResponse(error);
    }
  }

  const promise = execute(command, args);
  inflight.set(key, { promise });
  try {
    const data = await promise;
    cache.set(key, { at: Date.now(), data });
    return NextResponse.json({ success: true, data });
  } catch (error) {
    return toErrorResponse(error);
  } finally {
    inflight.delete(key);
  }
}

function toErrorResponse(error: unknown) {
  if (error instanceof QueryError) {
    return errorResponse(error.code, error.message, error.status);
  }
  const stdout = (error as { stdout?: string })?.stdout;
  if (stdout) {
    try {
      const parsed = JSON.parse(String(stdout));
      const code = String(parsed?.error?.code || 'query_failed');
      const status = Number(parsed?.error?.http_status || 503);
      return errorResponse(code, SAFE_MESSAGES[code] || '估值查询失败', status);
    } catch {
      // 落到通用脱敏错误，不使用 error.message/stderr。
    }
  }
  return errorResponse('valuation_query_unavailable', '估值查询暂不可用', 503);
}

export function _clearValuationCacheForTests(): void {
  cache.clear();
  inflight.clear();
}
