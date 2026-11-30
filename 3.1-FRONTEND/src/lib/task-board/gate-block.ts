/**
 * 对话侧门禁拦截：任务存在未确认门禁时，拒绝继续推进。
 *
 * 只看必需门：approved 放行；waiting / rejected 都算阻塞。
 * 全权模式下低/中风险门应已被自动确认，剩余阻塞门即人工门。
 */

import type { TaskBoardSnapshot, TaskGate } from "@/types/task-board";
import type { GateMode } from "./gate-policy";
import { GATE_RISK } from "./gate-priority";

export function blockingGates(snapshot: TaskBoardSnapshot): TaskGate[] {
  return snapshot.gates.filter(
    (gate) => gate.required && gate.status !== "approved",
  );
}

/**
 * 把「一次确认多道门」拆成服务端允许的请求批次。
 *
 * 服务端禁止批量批准 high/critical 门（batch_high_risk_forbidden），
 * 因此高风险门必须逐道单独确认，低/中风险门可合并为一次请求。
 */
export function planGateApprovalRequests(
  gates: Array<Pick<TaskGate, "gate_id" | "kind">>,
): string[][] {
  const batchable: string[] = [];
  const isolated: string[][] = [];
  for (const gate of gates) {
    const risk = GATE_RISK[gate.kind];
    if (risk === "high" || risk === "critical") {
      isolated.push([gate.gate_id]);
    } else {
      batchable.push(gate.gate_id);
    }
  }
  return batchable.length > 0 ? [batchable, ...isolated] : isolated;
}

export interface GatePendingPayload {
  ok: false;
  error: {
    code: "GATE_PENDING";
    message: string;
  };
  task_id: string;
  mode: GateMode;
  pending_gates: Array<{
    gate_id: string;
    kind: TaskGate["kind"];
    title: string;
    status: TaskGate["status"];
    evidence_ref: string;
    comment?: string;
  }>;
}

export function buildGatePendingPayload(
  snapshot: TaskBoardSnapshot,
  mode: GateMode,
): GatePendingPayload {
  const pending = blockingGates(snapshot);
  return {
    ok: false,
    error: {
      code: "GATE_PENDING",
      message: `任务有 ${pending.length} 道门禁待确认，确认后才能继续。`,
    },
    task_id: snapshot.task_id,
    mode,
    pending_gates: pending.map((gate) => ({
      gate_id: gate.gate_id,
      kind: gate.kind,
      title: gate.title,
      status: gate.status,
      evidence_ref: gate.evidence_ref,
      comment: gate.comment,
    })),
  };
}
