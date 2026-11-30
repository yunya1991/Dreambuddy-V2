'use client';

import React, { useCallback, useRef, useEffect, useState } from 'react';
import Link from 'next/link';
import { useSessionStore, useChainStore } from '@/stores';
import type { FinalSynthesisData } from '@/stores/session-store';
import { V3Badge } from '@/components';
import { startTaskStream, abortTaskStream } from '@/lib/stream/task-stream-manager';
import {
  canHandleL1WithSignal,
  fallbackIntent,
  type RouteConfidenceSignal,
} from '@/lib/l1-intent-registry';
import { newTraceId } from '@/lib/trace-id';
import { l2RouteFromRouteSignal } from '@/lib/l2-route';
import { reportSuggestFeedback } from '@/lib/suggest-feedback';

// 9 个子组件
import { MessageItem } from './MessageItem';
import { ChatInput } from './ChatInput';
import { ThinkingCard } from './ThinkingCard';
import { StreamingIndicator } from './StreamingIndicator';
import { StepConfirmation } from './StepConfirmation';
import { ReportExport } from './ReportExport';
import { EnhancementHints } from './EnhancementHints';
import { InsightCard } from './InsightCard';
import { RecommendationCard } from './RecommendationCard';
import { SynthesisChart } from './SynthesisChart';
import { VisualRenderer, type VisualSpec } from '@/components/visual';
import { DimensionHooks, type DimensionHook } from './DimensionHooks';
import { DecisionHooks, type DecisionHook } from './DecisionHooks';
import { StrategyHooks, type StrategyHook } from './StrategyHooks';
import { ExecutionReviewHooks, type ExecutionReviewHook } from './ExecutionReviewHooks';
import { MonitorHooks, type MonitorHook } from './MonitorHooks';
import { formatBrainstormMessage } from './brainstorm-format';

/** L1 建议器返回的可点击问法（SPEC v1.4 §9.3） */
type L1Suggestion = {
  intent: string;
  label: string;
  query: string;
  score?: number;
  entity?: string;
};

/**
 * ChatPanel — 聊天主面板 (DREAM OS 核心交互入口)
 *
 * 对接 /api/task/stream SSE 流式任务执行
 * 布局：
 *   - 顶部：当前会话信息 + 意图识别状态
 *   - 中间：消息列表（自动滚动到底部）+ 思考链 + 流式指示 + 步骤确认
 *   - 底部：快捷命令栏 + 输入框
 *
 * 接入 9 个 chat 子组件，消除孤儿状态。
 */
export function ChatPanel() {
  const {
    activeSessionId, messages, isStreaming, streamingContent,
    sLayerIntent, sessions, lastIntent, lastReportId, lastTaskStatus,
    pendingStepConfirmation, lastSynthesis, lastChartSpecs,
    createSession, setActiveSession, addMessage,
    setStreaming, setSLayerIntent,
    setCurrentTaskId, setLastIntent, setLastTaskStatus, setLastReportId,
    setPendingStepConfirmation, setLastChartSpecs, lastTaskError, setLastTaskError,
  } = useSessionStore();

  const { resetChain } = useChainStore();

  const [inputValue, setInputValue] = useState('');
  const [inputMode, setInputMode] = useState<'chat' | 'command'>('chat');
  // Phase 4.6：择优脑暴入口（开启后发送走 /api/agent/brainstorm 意图路由 + 双链脑暴）
  const [brainstormMode, setBrainstormMode] = useState(false);
  const [brainstormBusy, setBrainstormBusy] = useState(false);
  // L2 交接时后端返回的建议问法；点击后按普通消息重发，从而重新走 L1 门控（S1 下必中）
  const [l1Suggestions, setL1Suggestions] = useState<L1Suggestion[]>([]);
  // 建议批次号：每次收到一批新建议 +1，用于把曝光切分成 slate（NDCG 分组）
  const [l1SuggestionBatch, setL1SuggestionBatch] = useState(0);
  const l1ImpressionSentRef = useRef<Set<string>>(new Set());

  // 消息列表底部锚点
  const messagesEndRef = useRef<HTMLDivElement>(null);

  // 当前会话消息
  const currentMessages = activeSessionId ? (messages[activeSessionId] || []) : [];

  // 自动滚动到底部
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [currentMessages.length, streamingContent]);

  // SPEC-54e §3.7.1：建议曝光上报（按批次 slate 去重，含坑位与触发问题）
  useEffect(() => {
    if (l1Suggestions.length === 0) return;
    const sessionId = activeSessionId || 'anon';
    const slateId = `${sessionId}:${l1SuggestionBatch}`;
    const question = [...currentMessages].reverse().find((m) => m.role === 'user')?.content ?? '';
    l1Suggestions.forEach((s, index) => {
      if (!s.intent) return;
      const key = `${slateId}:${s.intent}:${index}`;
      if (l1ImpressionSentRef.current.has(key)) return;
      l1ImpressionSentRef.current.add(key);
      reportSuggestFeedback({
        action: 'impression',
        sessionId,
        intent: s.intent,
        entity: s.entity,
        messageId: slateId,
        rank: index + 1,
        question: String(question).slice(0, 200),
      });
    });
  }, [l1Suggestions, l1SuggestionBatch, activeSessionId, currentMessages]);

  // 如果没有活跃会话，自动创建一个
  useEffect(() => {
    if (!activeSessionId) {
      createSession('新会话');
    }
  }, [activeSessionId, createSession]);

  // 组件卸载不再关闭任务流：连接由 task-stream-manager 模块单例持有，切页不断流。

  // 发送消息到 /api/task/stream（连接生命周期由 task-stream-manager 管理）
  const sendToTaskStream = useCallback((userContent: string, sessionId: string, l1IntentHint?: string, traceId?: string, l2Route?: string) => {
    // 重置链路状态
    resetChain();

    startTaskStream({
      message: userContent,
      thinking_mode: 'deep',
      session_id: sessionId,
      lang: 'zh',
      trading_mode: 'ai_skill',
      // 交接协议 (SPEC v1.1 §4.2-3): L1 意图预测结果作为 L2 上下文
      ...(l1IntentHint ? { l1_intent_hint: l1IntentHint } : {}),
      // P1-1 trace 侧：认知裁决的 L2 路线随任务流透传，落 execution trace 的 sagc.route
      ...(l2Route ? { l2_route: l2Route } : {}),
      // 执行链 SPEC §6.2：入口生成、L1→L2 原样透传的跨链 trace
      ...(traceId ? { trace_id: traceId } : {}),
    });
  }, [resetChain]);

  // 发送消息（输入框与建议卡片共用）
  const submitContent = useCallback((raw: string) => {
    const content = raw.trim();
    if (!content || isStreaming || brainstormBusy) return;
    setL1Suggestions([]);

    // 从 store 读取最新的 activeSessionId，避免闭包竞态
    const storeState = useSessionStore.getState();
    let sessionId = storeState.activeSessionId;
    if (!sessionId) {
      sessionId = storeState.createSession('新会话');
    }

    // 添加用户消息
    storeState.addMessage(sessionId, {
      id: `msg-${Date.now()}`,
      role: 'user',
      content,
      timestamp: Date.now(),
    });

    setInputValue('');

    // Phase 4.6：择优脑暴开关 → 经后端 /api/agent/brainstorm（不直连编排器）
    if (brainstormMode) {
      setBrainstormBusy(true);
      (async () => {
        try {
          const res = await fetch('/api/agent/brainstorm', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ intent: content }),
          });
          const summary = await res.json();
          useSessionStore.getState().addMessage(sessionId as string, {
            id: `msg-${Date.now()}-brainstorm`,
            role: 'assistant',
            content: formatBrainstormMessage(summary),
            timestamp: Date.now(),
          });
        } catch (e) {
          useSessionStore.getState().addMessage(sessionId as string, {
            id: `msg-${Date.now()}-brainstorm`,
            role: 'assistant',
            content: formatBrainstormMessage({
              ok: false,
              degraded: true,
              error: e instanceof Error ? e.message : 'brainstorm_request_failed',
            }),
            timestamp: Date.now(),
          });
        } finally {
          setBrainstormBusy(false);
        }
      })();
      return;
    }

    // 设置流式状态
    // 三层路由器消费 (SPEC v1.0 §5 / PLAN P3):
    //   /api/data/query 门控 — route_signal.decision=L1_DIRECT 且置信度 >=0.7 才零 token 直答；
    //   否则转 /api/task/stream L2 SSE，并透传 l1_intent_hint 交接上下文。
    //   信号缺失/非法（FAIL-OPEN）→ canHandleL1WithSignal 内部退回 v2 静态特征校验。
    (async () => {
      // 入口统一生成 trace（执行链 SPEC §6.2 / PLAN T2-2）：L1 与 L2 共用，禁止 L2 侧重新生成
      const traceId = newTraceId();
      // L1 意图预测结果声明在 try 外，保证 L2 交接时可透传 l1_intent_hint
      let l1Intent: string | undefined;
      // 认知裁决的 L2 路线（P1-1）：随 L2 任务流透传，落 execution trace 的 sagc.route
      let l2Route: string | undefined;
      try {
        // 前端注册表先验（8 个 fallbackPattern 意图；通用意图由后端补充识别）
        const predictedIntent = fallbackIntent(content);
        const res = await fetch('/api/data/query', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ message: content, intent: predictedIntent || '', trace_id: traceId }),
        });
        if (res.ok) {
          const json = await res.json();
          const d = json?.data;
          if (d?.intent && d.intent !== 'unknown') l1Intent = d.intent;
          // 门控消费：合法 route_signal 以信号 decision/置信度为准，非法/缺失退回静态门控
          const routeSignal: RouteConfidenceSignal | null = d?.route_signal ?? null;
          l2Route = l2RouteFromRouteSignal(routeSignal);
          const canL1 = !!l1Intent && canHandleL1WithSignal(l1Intent, content, routeSignal);
          // L2 交接：展示后端建议问法（仅提示，不参与判决；点击重发即重新走 L1 门控）
          if (!(canL1 && d?.handled)) {
            setL1Suggestions(Array.isArray(d?.suggestions) ? (d.suggestions as L1Suggestion[]) : []);
            setL1SuggestionBatch((batch) => batch + 1);
          }
          if (canL1 && d?.handled && d.answer) {
            // L1 命中: 直接显示结果（零 token 秒回），消息附带门控信号元数据
            useSessionStore.getState().addMessage(sessionId, {
              id: `msg-${Date.now()}`,
              role: 'assistant',
              content: d.answer,
              timestamp: Date.now(),
              metadata: {
                intent: d.intent,
                source: 'l1-router',
                route_confidence: routeSignal?.route_confidence,
                decision: routeSignal?.decision,
                degraded: d.degraded === true || routeSignal?.degraded === true,
              },
            });
            return;
          }
        }
      } catch {
        // FAIL-OPEN: 路由器异常，降级到 L2 SSE 链路
      }
      // L1 未命中 → 走 L2 SSE 链路（交接协议: 携带 L1 意图预测上下文 + 同一 trace）
      useSessionStore.getState().setStreaming(true, '');
      sendToTaskStream(content, sessionId, l1Intent, traceId, l2Route);
    })();
  }, [isStreaming, brainstormBusy, brainstormMode, sendToTaskStream]);

  const handleSend = useCallback(() => {
    submitContent(inputValue);
  }, [inputValue, submitContent]);

  // 取消流式请求
  const handleCancel = useCallback(() => {
    abortTaskStream();
    const storeState = useSessionStore.getState();
    if (storeState.isStreaming) {
      const sessionId = storeState.activeSessionId;
      if (sessionId && storeState.streamingContent) {
        storeState.finalizeStreaming(sessionId);
      } else {
        storeState.setStreaming(false, '');
      }
    }
  }, []);

  // StepConfirmation 选择回调 — FAIL-OPEN: 当前仅 dismiss，实际 action 路由由 SSE 层处理
  const handleStepChoose = useCallback((action: 'continue' | 'finalize' | 'skip') => {
    setPendingStepConfirmation(null);
  }, [setPendingStepConfirmation]);

  // 快捷命令
  const quickCommands = [
    { label: '分析BTC行情', desc: '深度分析' },
    { label: '当前交易信号', desc: '信号扫描' },
    { label: '风控检查', desc: '风险评估' },
    { label: 'ETH基本面分析', desc: '基本面' },
  ];

  return (
    <div className="flex flex-col h-full">
      {/* 顶部：会话信息栏 */}
      <div className="shrink-0 px-4 py-2 border-b border-slate-700/20 flex items-center justify-between">
        <div className="flex items-center gap-2">
          {lastIntent ? (
            <>
              <V3Badge variant="sacg-s" dot>
                {lastIntent.type}
              </V3Badge>
              <span className="text-[10px] text-slate-500">
                置信度 {(lastIntent.confidence * 100).toFixed(0)}%
              </span>
            </>
          ) : (
            <V3Badge variant="info">{sLayerIntent || '等待输入'}</V3Badge>
          )}
          {isStreaming && (
            <V3Badge variant="warning" dot pulse>执行中</V3Badge>
          )}
          {lastTaskStatus === 'completed' && !isStreaming && (
            <V3Badge variant="success" dot>已完成</V3Badge>
          )}
          {lastTaskStatus === 'error' && !isStreaming && (
            <V3Badge variant="danger" dot>错误</V3Badge>
          )}
        </div>
        <div className="flex items-center gap-1">
          {/* 会话切换器 */}
          {sessions.length > 1 && (
            <select
              value={activeSessionId || ''}
              onChange={(e) => setActiveSession(e.target.value)}
              className="text-[10px] bg-slate-800/50 border border-slate-700/30 rounded px-1.5 py-0.5 text-slate-300"
            >
              {Array.from(new Map(sessions.map(s => [s.id, s])).values()).map(s => (
                <option key={s.id} value={s.id}>{s.title}</option>
              ))}
            </select>
          )}
        </div>
      </div>

      {/* 错误提示 */}
      {lastTaskError && (
        <div className="shrink-0 px-4 py-2 bg-red-950/30 border-b border-red-800/30 flex items-center justify-between">
          <span className="text-xs text-red-300">⚠ {lastTaskError}</span>
          <button onClick={() => setLastTaskError(null)} className="text-red-400 hover:text-red-300 text-xs">×</button>
        </div>
      )}

      {/* 消息列表 */}
      <div className="flex-1 overflow-y-auto px-4 py-3 space-y-4">
        {/* 空状态 */}
        {currentMessages.length === 0 && !isStreaming && (
          <div className="flex flex-col items-center justify-center h-full text-slate-500">
            <svg className="w-16 h-16 mb-4 opacity-30" fill="none" viewBox="0 0 24 24" stroke="currentColor">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1} d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z" />
            </svg>
            <p className="text-sm">DREAM OS 已就绪</p>
            <p className="text-xs text-slate-600 mt-1">输入问题或使用快捷命令开始对话</p>
          </div>
        )}

        {/* 消息渲染 — MessageItem */}
        {currentMessages.map((msg, idx) => {
          const isLast = idx === currentMessages.length - 1;
          const isLastAssistant = isLast && msg.role === 'assistant';
          return (
            <React.Fragment key={msg.id}>
              <MessageItem
                message={msg}
                isLast={isLast}
                streamingContent={isLast && isStreaming ? streamingContent : undefined}
                onSelectClarifyOption={(optionKey, optionLabel) => {
                  // 把用户选项作为新消息发送
                  if (activeSessionId) {
                    addMessage(activeSessionId, {
                      id: `msg_${Date.now()}`,
                      role: 'user',
                      content: optionLabel,
                      timestamp: Date.now(),
                    });
                    // 用 optionLabel 作为新一轮输入触发任务流
                    sendToTaskStream(optionLabel, activeSessionId);
                  }
                }}
              />
              {/* 最后一条 assistant 消息之后：报告链接 + 综合卡片 + 导出按钮 */}
              {isLastAssistant && !isStreaming && (
                <div className="ml-9 mt-2 space-y-3">
                  {lastReportId && (
                    <div>
                      <Link
                        href="/dashboard/reports"
                        className="text-xs text-blue-400 hover:text-blue-300 flex items-center gap-1"
                      >
                        📋 查看完整报告 →
                      </Link>
                    </div>
                  )}
                  {lastChartSpecs && lastChartSpecs.length > 0 && (
                    <div className="p-3 bg-gradient-to-b from-gray-800/40 to-gray-900/40 rounded-lg border border-gray-700/30">
                      <div className="text-[10px] text-gray-500 mb-2 flex items-center gap-1">
                        <svg className="w-3 h-3" fill="none" viewBox="0 0 24 24" stroke="currentColor">
                          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5} d="M9 19v-6a2 2 0 00-2-2H5a2 2 0 00-2 2v6a2 2 0 002 2h2a2 2 0 002-2zm0 0V9a2 2 0 012-2h2a2 2 0 012 2v10m-6 0a2 2 0 002 2h2a2 2 0 002-2m0 0V5a2 2 0 012-2h2a2 2 0 012 2v14a2 2 0 01-2 2h-2a2 2 0 01-2-2z" />
                        </svg>
                        <span>可视化分析</span>
                      </div>
                      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
                        {lastChartSpecs.map((chart, ci) => {
                          // SPEC-54 图规格（kind/spec_version）走统一渲染器；旧 ChartSpec（type）保持原样
                          if (chart?.kind && chart?.spec_version) {
                            return (
                              <div key={ci} className="sm:col-span-2 lg:col-span-3">
                                <VisualRenderer visual={chart as VisualSpec} />
                              </div>
                            );
                          }
                          const fullSpan = ['radar', 'bullet', 'heatmap', 'candlestick'].includes(chart.type);
                          return (
                            <div key={ci} className={fullSpan ? 'sm:col-span-2 lg:col-span-3' : ''}>
                              <SynthesisChart chart={chart} />
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                  <DimensionHooks
                    onSelect={(hook: DimensionHook) => {
                      // 点击维度钩子 → 发送对应 prompt 触发深度分析
                      if (activeSessionId) {
                        addMessage(activeSessionId, {
                          id: `msg_${Date.now()}`,
                          role: 'user',
                          content: hook.prompt,
                          timestamp: Date.now(),
                        });
                        sendToTaskStream(hook.prompt, activeSessionId);
                      }
                    }}
                    disabled={isStreaming}
                  />
                  <DecisionHooks
                    onSelect={(hook: DecisionHook) => {
                      if (activeSessionId) {
                        addMessage(activeSessionId, {
                          id: `msg_${Date.now()}`,
                          role: 'user',
                          content: hook.prompt,
                          timestamp: Date.now(),
                        });
                        sendToTaskStream(hook.prompt, activeSessionId);
                      }
                    }}
                    disabled={isStreaming}
                  />
                  <StrategyHooks
                    onSelect={(hook: StrategyHook) => {
                      if (activeSessionId) {
                        addMessage(activeSessionId, {
                          id: `msg_${Date.now()}`,
                          role: 'user',
                          content: hook.prompt,
                          timestamp: Date.now(),
                        });
                        sendToTaskStream(hook.prompt, activeSessionId);
                      }
                    }}
                    disabled={isStreaming}
                  />
                  <ExecutionReviewHooks
                    onSelect={(hook: ExecutionReviewHook) => {
                      if (activeSessionId) {
                        addMessage(activeSessionId, {
                          id: `msg_${Date.now()}`,
                          role: 'user',
                          content: hook.prompt,
                          timestamp: Date.now(),
                        });
                        sendToTaskStream(hook.prompt, activeSessionId);
                      }
                    }}
                    disabled={isStreaming}
                  />
                  <MonitorHooks
                    onSelect={(hook: MonitorHook) => {
                      if (activeSessionId) {
                        addMessage(activeSessionId, {
                          id: `msg_${Date.now()}`,
                          role: 'user',
                          content: hook.prompt,
                          timestamp: Date.now(),
                        });
                        sendToTaskStream(hook.prompt, activeSessionId);
                      }
                    }}
                    disabled={isStreaming}
                  />
                  <InsightCard
                    insights={lastSynthesis?.insights || []}
                    defaultExpandFirst
                  />
                  <RecommendationCard
                    recommendations={lastSynthesis?.recommendations || []}
                  />
                  <EnhancementHints
                    hints={lastSynthesis?.enhancement_hints || []}
                  />
                  <ReportExport
                    synthesis={(lastSynthesis ?? {}) as FinalSynthesisData}
                  />
                </div>
              )}
            </React.Fragment>
          );
        })}

        {/* ThinkingCard — 流式中显示 S0-S5 / research→execute 思维链 */}
        <ThinkingCard isStreaming={isStreaming} />

        {/* 流式输出 */}
        {isStreaming && streamingContent && (
          <div className="flex justify-start">
            <div className="max-w-[80%] rounded-xl px-4 py-2.5 text-sm leading-relaxed bg-slate-800/60 text-slate-200 border border-slate-700/30">
              <div className="whitespace-pre-wrap">{streamingContent}</div>
            </div>
          </div>
        )}

        {/* 流式输出指示器 — StreamingIndicator */}
        {isStreaming && (
          <div className="flex items-center gap-2 px-2">
            <StreamingIndicator isActive={isStreaming} stepName="DREAM OS 执行中..." />
            <button
              onClick={handleCancel}
              className="text-red-400 hover:text-red-300 text-xs"
            >
              取消
            </button>
          </div>
        )}

        {/* StepConfirmation — 步骤确认对话框（从 useSessionStore.pendingStepConfirmation 读取） */}
        {pendingStepConfirmation && (
          <StepConfirmation
            data={pendingStepConfirmation}
            onChoose={handleStepChoose}
            disabled={isStreaming}
          />
        )}

        {/* 滚动锚点 */}
        <div ref={messagesEndRef} />
      </div>

      {/* 快捷命令栏 */}
      {inputMode === 'command' && (
        <div className="px-4 py-2 border-t border-slate-700/30 flex gap-2 flex-wrap">
          {quickCommands.map((cmd) => (
            <button
              key={cmd.label}
              onClick={() => setInputValue(cmd.label)}
              className="px-2.5 py-1 text-xs rounded-md bg-slate-800/50 text-slate-300 border border-slate-700/30 hover:bg-slate-700/50 transition-colors"
            >
              {cmd.label} <span className="text-slate-500">{cmd.desc}</span>
            </button>
          ))}
        </div>
      )}

      {/* 输入区 — ChatInput */}
      <div className="px-4 py-3 border-t border-slate-700/30">
        {/* L1 建议器：L2 交接时的可点击问法 */}
        {l1Suggestions.length > 0 && !isStreaming && (
          <div className="mb-2">
            <div className="text-[10px] text-slate-500 mb-1">你可以这样问</div>
            <div className="flex flex-wrap gap-2">
              {l1Suggestions.map((s, i) => (
                <button
                  key={`${s.intent}-${i}`}
                  type="button"
                  onClick={() => {
                    if (s.intent) {
                      reportSuggestFeedback({
                        action: 'click',
                        sessionId: activeSessionId || 'anon',
                        intent: s.intent,
                        entity: s.entity,
                        messageId: `${activeSessionId || 'anon'}:${l1SuggestionBatch}`,
                        rank: i + 1,
                        question: String(
                          [...currentMessages].reverse().find((m) => m.role === 'user')?.content ??
                            '',
                        ).slice(0, 200),
                      });
                    }
                    submitContent(s.query);
                  }}
                  className="px-2.5 py-1 text-xs rounded-md bg-slate-800/50 text-slate-300 border border-slate-700/30 hover:bg-slate-700/50 transition-colors"
                >
                  {s.label}
                </button>
              ))}
            </div>
          </div>
        )}
        {/* Phase 4.6：择优脑暴开关（复用现有按钮样式；开启后发送走 /api/agent/brainstorm） */}
        <div className="flex items-center gap-2 mb-2">
          <button
            type="button"
            onClick={() => setBrainstormMode((v) => !v)}
            disabled={isStreaming || brainstormBusy}
            aria-pressed={brainstormMode}
            title="开启后发送经意图路由：trade_deny/high_risk_human 直接拦截，debate 走双链脑暴"
            className={`px-2.5 py-1 text-xs rounded-md border transition-colors disabled:opacity-50 ${
              brainstormMode
                ? 'bg-indigo-600 text-white border-indigo-500'
                : 'bg-slate-800/50 text-slate-300 border-slate-700/30 hover:bg-slate-700/50'
            }`}
          >
            {brainstormBusy ? '脑暴中…' : `择优脑暴：${brainstormMode ? '开' : '关'}`}
          </button>
          <span className="text-[10px] text-slate-500">
            {brainstormMode
              ? '本次发送走意图路由（交易拦截 / 高风险人工 / 择优辩论 / 单边规划 / 直答）'
              : '关闭：常规对话'}
          </span>
        </div>
        <ChatInput
          value={inputValue}
          onChange={setInputValue}
          onSend={handleSend}
          disabled={isStreaming || brainstormBusy}
          loading={isStreaming || brainstormBusy}
          mode={inputMode}
          onModeToggle={() => setInputMode(inputMode === 'chat' ? 'command' : 'chat')}
        />
      </div>
    </div>
  );
}

export default ChatPanel;
