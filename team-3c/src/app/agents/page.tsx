'use client';
import Link from 'next/link';
import { Card, Title, Badge, Notice } from '@/components/ui';
import { usePoll, useTokenSymbol, type AgentView } from '@/lib/api';
import { short } from '@/lib/format';
export default function Agents() {
  const sym = useTokenSymbol();
  const { data, error } = usePoll<{ agents: AgentView[] }>('/api/agents');
  return (<>
    <Title sub="Team 3C's autonomous agents. Each has its own wallet and only real, registered capabilities.">Agents</Title>
    {error && <div className="mb-4"><Notice tone="error">{error}</Notice></div>}
    <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">{(data?.agents ?? []).map((a) => (
      <Link key={a.agent_id} href={`/agents/${a.agent_id}`}><Card className="p-5 transition hover:border-violet-300">
        <div className="flex items-center gap-3"><span className="grid h-11 w-11 place-items-center rounded-full bg-violet-100">🤖</span><div className="flex-1"><div className="font-bold">{a.name}</div><div className="font-mono text-xs text-slate-400">{short(a.wallet_address)}</div></div><Badge>{a.state}</Badge></div>
        <div className="my-3 flex flex-wrap gap-1.5">{a.capability_manifest.map((c) => <Badge key={c} tone="x">{c}</Badge>)}</div>
        <dl className="grid grid-cols-3 gap-2 text-sm">{[[sym, a.balances?.token ?? '—'], ['0G gas', a.balances ? Number(a.balances.native).toFixed(3) : '—'], ['Active tasks', a.active_tasks]].map(([k, v]) => <div key={k as string}><dt className="text-xs text-slate-400">{k}</dt><dd className="font-semibold">{v}</dd></div>)}</dl>
        {a.start_error && <p className="mt-2 text-xs text-red-600">{a.start_error}</p>}
      </Card></Link>))}
      {data && !data.agents.length && <p className="text-slate-400">No agents registered. Run seed_agents.py.</p>}</div></>);
}
