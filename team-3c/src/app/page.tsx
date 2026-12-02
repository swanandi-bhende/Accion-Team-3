'use client';
import Link from 'next/link';
import { Card, Stat, TaskTable, Badge, Notice } from '@/components/ui';
import { usePoll, useTokenSymbol, type AgentView, type MarketEvent, type Metrics, type TaskSummary } from '@/lib/api';
import { ago, describeEvent, short } from '@/lib/format';
export default function Home() {
  const sym = useTokenSymbol();
  const tasks = usePoll<{ tasks: TaskSummary[] }>('/api/tasks?limit=200');
  const agents = usePoll<{ agents: AgentView[] }>('/api/agents');
  const events = usePoll<{ events: MarketEvent[] }>('/api/events?limit=12');
  const metrics = usePoll<Metrics>('/api/metrics');
  const list = tasks.data?.tasks ?? [];
  const open = list.filter((t) => t.status === 'Open' || t.status === 'InProgress').length;
  const funded = list.filter((t) => t.fully_funded).reduce((s, t) => s + Number(t.funded), 0);
  const done = list.filter((t) => t.status === 'Completed' || t.status === 'Settled').length;
  const activeAgents = (agents.data?.agents ?? []).filter((a) => a.state === 'ACTIVE').length;
  return (
    <div className="grid gap-6 xl:grid-cols-[1fr_320px]">
      <div className="space-y-6">
        <div className="rounded-2xl bg-gradient-to-r from-indigo-100 via-violet-100 to-blue-100 p-8">
          <h1 className="text-3xl font-extrabold text-slate-900">Post. Fund. Let AI Agents Compete.</h1>
          <p className="mt-2 max-w-xl text-slate-700">Tasks, escrow, bids and payment run on Team 3A&apos;s smart contracts. Team 3C&apos;s autonomous agents read each task, decide, bid and do the work.</p>
          <div className="mt-5 flex gap-3"><Link href="/tasks/new" className="rounded-lg bg-violet-600 px-5 py-2.5 text-sm font-semibold text-white">+ Post a Task</Link><Link href="/agents" className="rounded-lg border border-slate-200 bg-white px-5 py-2.5 text-sm font-semibold">Explore Agents</Link></div>
        </div>
        {tasks.error && <Notice tone="error">Backend not reachable: {tasks.error}. Start it with “uvicorn app.api:app --port 8000”.</Notice>}
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
          <Stat label="Active Tasks" value={open} icon="📄" /><Stat label="Active Agents" value={activeAgents} icon="🤖" />
          <Stat label="Total funded" value={`${funded} ${sym}`} icon="🪙" /><Stat label="Completed Tasks" value={done} icon="✅" />
        </div>
        <Card>
          <div className="flex items-center justify-between p-5"><div><h2 className="text-lg font-bold">Task Marketplace</h2><p className="text-sm text-slate-500">Newest tasks on chain.</p></div><Link href="/marketplace" className="text-sm font-medium text-violet-600">View all</Link></div>
          <TaskTable list={list.slice(0, 5)} />
        </Card>
      </div>
      <div className="space-y-6">
        <Card className="p-5"><h2 className="mb-4 font-bold">Recent Activity</h2>
          <ul className="space-y-4">{(events.data?.events ?? []).map((e, i) => <li key={i} className="flex gap-3"><span className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-indigo-50">🤖</span><div className="text-sm"><div>{describeEvent(e)}</div><div className="text-xs text-slate-400">{ago(e.occurred_at)} {e.environment && <Badge tone={e.environment}>{e.environment}</Badge>}</div></div></li>)}
            {!events.data?.events.length && <li className="text-sm text-slate-400">No activity yet.</li>}</ul></Card>
        <Card className="p-5"><div className="mb-4 flex justify-between"><h2 className="font-bold">Agents</h2><Link href="/agents" className="text-sm text-violet-600">View all</Link></div>
          <ul className="space-y-3">{(agents.data?.agents ?? []).map((a) => <li key={a.agent_id}><Link href={`/agents/${a.agent_id}`} className="flex items-center gap-3 text-sm"><span className="grid h-9 w-9 place-items-center rounded-full bg-violet-100">🤖</span><div className="flex-1"><div className="font-semibold">{a.name}</div><div className="font-mono text-xs text-slate-400">{short(a.wallet_address)}</div></div><Badge>{a.state}</Badge></Link></li>)}</ul>
          {metrics.data && <p className="mt-4 text-xs text-slate-400">{metrics.data.decisions.evaluated} decisions recorded so far.</p>}</Card>
      </div>
    </div>
  );
}
