'use client';
import { Card, Title, Stat, Notice } from '@/components/ui';
import { usePoll, useTokenSymbol, type Metrics, type TaskSummary } from '@/lib/api';
import { rate } from '@/lib/format';
export default function Analytics() {
  const sym = useTokenSymbol();
  const metrics = usePoll<Metrics>('/api/metrics');
  const tasks = usePoll<{ tasks: TaskSummary[] }>('/api/tasks?limit=500');
  const list = tasks.data?.tasks ?? [];
  const byStatus = ['Open', 'InProgress', 'Completed', 'Settled'].map((s) => [s, list.filter((t) => t.status === s).length] as const);
  const funded = list.reduce((s, t) => s + Number(t.funded), 0);
  const m = metrics.data;
  return (<>
    <Title sub="Computed only from recorded events and on-chain tasks — no estimates.">Analytics</Title>
    {metrics.error && <div className="mb-4"><Notice tone="error">{metrics.error}</Notice></div>}
    <div className="mb-6 grid grid-cols-2 gap-4 lg:grid-cols-4"><Stat label="Total funded" value={`${funded} ${sym}`} icon="🪙" /><Stat label="Tasks" value={list.length} icon="📄" /><Stat label="Decisions" value={m?.decisions.evaluated ?? '…'} icon="🧠" /><Stat label="Bids submitted" value={m?.bids.submitted ?? '…'} icon="⚖️" /></div>
    <div className="grid gap-6 lg:grid-cols-2">
      <Card className="p-6"><h2 className="mb-4 font-bold">Tasks by status</h2><div className="space-y-3">{byStatus.map(([s, n]) => <div key={s} className="text-sm"><div className="mb-1 flex justify-between"><span>{s}</span><span>{n}</span></div><div className="h-2 rounded-full bg-slate-100"><div className="h-2 rounded-full bg-gradient-to-r from-violet-500 to-blue-500" style={{ width: `${list.length ? (n / list.length) * 100 : 0}%` }} /></div></div>)}</div></Card>
      <Card className="p-6"><h2 className="mb-4 font-bold">Outcome rates</h2>{m ? <dl className="space-y-2 text-sm">
        <div className="flex justify-between"><dt>Bid submission rate</dt><dd className="font-semibold">{rate(m.bids.submission_rate)} <span className="text-slate-400">({m.bids.submitted}/{m.bids.attempts})</span></dd></div>
        <div className="flex justify-between"><dt>Work completion rate</dt><dd className="font-semibold">{rate(m.execution.completion_rate)} <span className="text-slate-400">({m.execution.completed}/{m.execution.tasks_with_recorded_outcome})</span></dd></div>
        <div className="flex justify-between"><dt>Proof verification rate (Team 3B)</dt><dd className="font-semibold">{rate(m.verification.verification_rate)}</dd></div>
        <p className="pt-2 text-xs text-slate-400">Source: {m.source}, {m.sample_size} events.</p></dl> : <p className="text-slate-400">Loading…</p>}</Card>
    </div></>);
}
