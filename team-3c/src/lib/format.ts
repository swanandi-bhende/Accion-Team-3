import { EXPLORER_URL } from "@/config/chain";

export const short = (value?: string | null, size = 6) =>
  !value ? "—" : value.length <= size * 2 + 2 ? value : `${value.slice(0, size)}…${value.slice(-4)}`;

export const txUrl = (hash: string) => `${EXPLORER_URL}/tx/${hash}`;
export const addressUrl = (address: string) => `${EXPLORER_URL}/address/${address}`;

export function timeLeft(deadline: number): string {
  const seconds = deadline - Math.floor(Date.now() / 1000);
  if (seconds <= 0) return "Expired";
  if (seconds < 3600) return `${Math.ceil(seconds / 60)}m`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h`;
  return `${Math.floor(seconds / 86400)}d`;
}

export function ago(iso?: string): string {
  if (!iso) return "";
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return `${Math.floor(seconds)}s ago`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return `${Math.floor(seconds / 86400)} d ago`;
}

export const statusLabel: Record<string, string> = {
  Open: "Open", InProgress: "In Progress", Completed: "Completed", Settled: "Settled",
};

export const rate = (value: number | null | undefined) =>
  value === null || value === undefined ? "No outcome data yet" : `${Math.round(value * 100)}%`;

/** Plain-language line for one backend event (activity feeds). */
export function describeEvent(e: { event_type: string; agent_id?: string | null; task_id?: string | null; [k: string]: unknown }): string {
  const agent = e.agent_id ?? "an agent";
  const task = e.task_id ? short(String(e.task_id)) : "a task";
  const decision = (e.decision ?? {}) as { suitable?: boolean; rejection_reasons?: string[] };
  switch (e.event_type) {
    case "decision_evaluated":
      return decision.suitable ? `${agent} decided to bid on ${task}` : `${agent} passed on ${task} (${(decision.rejection_reasons ?? []).join(", ") || "not suitable"})`;
    case "bid_transaction": return `${agent} placed a bid on ${task}`;
    case "award_received": return `${agent} won ${task}`;
    case "execution_started": return `${agent} started work on ${task}`;
    case "execution_succeeded": return `${agent} delivered the result for ${task}`;
    case "execution_failed": return `${agent} could not complete ${task}: ${String(e.error ?? "")}`;
    case "artifact_recorded": return `${agent} anchored its result hash on chain for ${task}`;
    case "settlement_submitted": return `${agent} was paid for ${task}`;
    case "settlement_blocked": return `Settlement of ${task} is waiting: ${String(e.reason ?? "")}`;
    case "bid_slot_released": return `${agent}'s bid slot for ${task} was freed`;
    case "decision_cycle_skipped": return `${agent} skipped a cycle (temporary LLM problem), retrying`;
    case "initialization_complete": return `${agent} is ready`;
    default: return `${e.event_type.replaceAll("_", " ")}${e.agent_id ? ` · ${agent}` : ""}`;
  }
}
