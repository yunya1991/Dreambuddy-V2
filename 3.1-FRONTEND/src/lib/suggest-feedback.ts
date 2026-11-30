/** SPEC-54e §3.7.1：chip 曝光/点击埋点（fire-and-forget，失败不影响交互） */
export interface SuggestFeedbackPayload {
  action: 'click' | 'impression';
  sessionId: string;
  intent?: string;
  entity?: string;
  /** 同一条消息（一次推荐列表）的标识，用于把曝光切分成 slate */
  messageId?: string;
  /** 坑位序号（1-based），用于 NDCG 位置折扣 */
  rank?: number;
  /** 触发本次推荐的问题文本，用于 query 级分组 */
  question?: string;
}

export function reportSuggestFeedback(payload: SuggestFeedbackPayload): void {
  try {
    if (!payload.intent) return;
    void fetch('/api/data/suggest_feedback', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      keepalive: true,
      body: JSON.stringify({
        action: payload.action,
        session_id: payload.sessionId,
        intent: payload.intent,
        entity: payload.entity || '',
        message_id: payload.messageId || '',
        rank: payload.rank || 0,
        question: payload.question || '',
        ts: Date.now(),
      }),
    });
  } catch {
    // 埋点失败静默：不影响推荐点击
  }
}
