// Typed client for the Team 3C backend API (manual section 9.3, frozen contract).
"use client";
import { useCallback, useEffect, useRef, useState } from "react";

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

export type TaskStatus = "Open" | "InProgress" | "Completed" | "Settled";
export type TaskSummary = {
  task_id: `0x${string}`; title: string | null; description: string | null; has_details: boolean;
  creator: `0x${string}`; description_hash: `0x${string}`; deadline: number; bounty: string; bounty_units: string;
  funded: string; funded_units: string; fully_funded: boolean; status: TaskStatus; worker: `0x${string}` | null;
  worker_agent_id: string | null; bid_count: number; artifact_hash: string | null; created_block: number; environment: string;
};
export type TaskDetails = {
  title: string; description: string; input?: { type: "text" | "csv"; content: string };
  created_by?: string; salt?: string;
};
export type Bid = { bidder: `0x${string}`; agent_id: string | null; price: string; price_units: string; eta_seconds: number; tx_hash: string; block_number: number };
export type Decision = { agent_id: string; suitable: boolean; match_score: number | null; rejection_reasons: string[]; required_capabilities: string[]; capability_gap: string[]; reasoning: string | null; model: string | null };
export type Result = { result_hash: string; agent_id: string; capabilities: string[]; outputs: Record<string, unknown>; executed_by: string; produced_at: number };
export type Settlement = { worker: string; worker_amount: string; staker_amount: string; treasury_amount: string; tx_hash?: string };
export type MarketEvent = { event_type: string; agent_id?: string | null; task_id?: string | null; environment?: string; occurred_at?: string; tx_hash?: string; [key: string]: unknown };
export type TaskDetail = {
  task: TaskSummary; details: TaskDetails | null; bids: Bid[]; decisions: Decision[];
  execution: { status: string; detail: Record<string, unknown> } | null; results: Result[];
  settlement: Settlement | null; events: MarketEvent[];
};
export type Rate = number | null;
export type Metrics = {
  source: string; sample_size: number; events_by_type: Record<string, number>;
  decisions: { evaluated: number };
  bids: { attempts: number; submitted: number; submission_rate: Rate };
  execution: { tasks_with_recorded_outcome: number; completed: number; failed: number; completion_rate: Rate };
  verification: { proof_checks: number; successful_checks: number; verification_rate: Rate };
};
export type AgentView = {
  agent_id: string; name: string; state: string; capability_manifest: string[]; wallet_address: `0x${string}` | null;
  balances: { native: string; token: string } | null; active_tasks: number; start_error: string | null;
};
export type AgentDetail = AgentView & { metrics: Metrics; recent_events: MarketEvent[] };
export type MarketConfig = {
  mode: string; chain_id: number; rpc_url: string; explorer_url: string;
  contracts: { TaskManager: `0x${string}`; EscrowContract: `0x${string}`; SettlementContract: `0x${string}`; Token: `0x${string}` };
  token: { symbol: string; decimals: number };
};
export type Health = { status: string; mode: string; chain_id: number; latest_block: number | null; indexed_block: number | null; agents_active: number };

export class ApiError extends Error {
  constructor(public status: number, public code: string, message: string) { super(message); }
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: { "content-type": "application/json", ...(init?.headers ?? {}) },
    cache: "no-store",
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new ApiError(response.status, body.code ?? `HTTP${response.status}`, body.message ?? response.statusText);
  }
  return body as T;
}

/** Fetch `path` now and every `intervalMs` (default 5 s). Pass null to pause. */
export function usePoll<T>(path: string | null, intervalMs = 5000) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(path !== null);
  const alive = useRef(true);

  const load = useCallback(async () => {
    if (path === null) return;
    try {
      const value = await api<T>(path);
      if (alive.current) { setData(value); setError(null); }
    } catch (e) {
      if (alive.current) setError(e instanceof Error ? e.message : String(e));
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    alive.current = true;
    if (path === null) return;
    const first = setTimeout(load, 0);
    const timer = setInterval(load, intervalMs);
    return () => { alive.current = false; clearTimeout(first); clearInterval(timer); };
  }, [path, intervalMs, load]);

  return { data, error, loading, reload: load };
}

let configPromise: Promise<MarketConfig> | null = null;
export function getMarketConfig(): Promise<MarketConfig> {
  if (!configPromise) configPromise = api<MarketConfig>("/api/config").catch((e) => { configPromise = null; throw e; });
  return configPromise;
}

/** Bounty token symbol from the deployment (TEST on Galileo, MOCK on Team 3A's local deploy). */
export function useTokenSymbol(): string {
  const [symbol, setSymbol] = useState("TEST");
  useEffect(() => {
    let live = true;
    getMarketConfig().then((c) => { if (live) setSymbol(c.token.symbol); }).catch(() => {});
    return () => { live = false; };
  }, []);
  return symbol;
}
