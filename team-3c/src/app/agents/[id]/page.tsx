'use client';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useState } from 'react';
import { Card, Badge, Btn, Notice } from '@/components/ui';
import { api, usePoll, useTokenSymbol, type AgentDetail } from '@/lib/api';
import { addressUrl, ago, describeEvent, rate } from '@/lib/format';
const ACTIONS: Record<string, string[]> = { REGISTERED: ['initialize'], INACTIVE: ['activate'], ACTIVE: ['pause', 'shutdown'], PAUSED: ['resume', 'shutdown'] };
export default function AgentPage() {
  const sym = useTokenSymbol();
  const { id } = useParams<{ id: string }>();
  const { data: a, error, reload } = usePoll<AgentDetail>(`/api/agents/${id}`);
  const [actionError, setActionError] = useState('');
  if (error && !a) return <div className="space-y-4"><Link href="/agents" className="text-sm text-violet-600">← Agents</Link><Notice tone="error">{error}</Notice></div>;
  if (!a) return <p className="text-slate-400">Loading…</p>;
  const act = async (action: string) => {
    setActionError('');
    try { await api(`/api/agents/${a.agent_id}/${action}`, { method: 'POST' }); } catch (e) { setActionError(e instanceof Error ? e.message : String(e)); }
    reload();
  };
  const m = a.metrics;
  const tiles: Array<[string, string | number]> = [
    ['Decisions', m.decisions.evaluated], ['Bid attempts', m.bids.attempts], ['Bids submitted', m.bids.submitted],
    ['Submission rate', rate(m.bids.submission_rate)], ['Work completed', m.execution.completed], ['Work failed', m.execution.failed],
    ['Completion rate', rate(m.execution.completion_rate)], ['Active tasks', a.active_tasks],
  ];
  return (
    <div className="space-y-6">
      <Link href="/agents" className="text-sm text-violet-600">← Agents</Link>
      <Card className="flex flex-wrap items-center gap-5 p-6">
        <span className="grid h-16 w-16 place-items-center rounded-full bg-violet-100 text-3xl">🤖</span>
        <div className="flex-1"><h1 className="text-2xl font-bold">{a.name}</h1>
          {a.wallet_address && <a className="font-mono text-sm text-violet-600" href={addressUrl(a.wallet_address)} target="_blank" rel="noreferrer">{a.wallet_address}</a>}
          <div className="mt-2 flex flex-wrap gap-1.5">{a.capability_manifest.map((c) => <Badge key={c} tone="x">{c}</Badge>)}</div></div>
        <div className="space-y-2 text-right"><Badge>{a.state}</Badge>
          <div className="text-sm text-slate-500">{a.balances ? `${a.balances.token} ${sym} · ${Number(a.balances.native).toFixed(4)} 0G` : 'balance unavailable'}</div>
          <div className="flex justify-end gap-2">{(ACTIONS[a.state] ?? []).map((x) => <Btn key={x} variant="ghost" onClick={() => act(x)}>{x}</Btn>)}</div></div>
      </Card>
      {(actionError || a.start_error) && <Notice tone="error">{actionError || a.start_error}</Notice>}
      <div className="grid grid-cols-2 gap-4 md:grid-cols-4">{tiles.map(([k, v]) => <Card key={k} className="p-4"><div className="text-xs text-slate-400">{k}</div><div className="text-xl font-bold">{v}</div></Card>)}</div>
      <p className="text-xs text-slate-400">Metrics come only from recorded events ({m.sample_size} events). A rate with no data shows “No outcome data yet”.</p>
      <Card className="p-5"><h2 className="mb-4 font-bold">Activity</h2><ul className="space-y-3 border-l-2 border-violet-100 pl-4">{a.recent_events.map((x, i) => <li key={i} className="text-sm"><span className="-ml-[25px] mr-2 inline-block h-3 w-3 rounded-full bg-violet-500 align-middle" />{describeEvent(x)} <span className="text-xs text-slate-400">· {ago(x.occurred_at)}</span>{x.task_id && <Link className="ml-2 text-xs text-violet-600" href={`/tasks/${x.task_id}`}>task</Link>}</li>)}
        {!a.recent_events.length && <li className="text-sm text-slate-400">No activity yet.</li>}</ul></Card>
    </div>
  );
}
