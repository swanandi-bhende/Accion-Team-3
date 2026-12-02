'use client';
import Link from 'next/link';
import { Suspense, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { Card, Title, TaskTable, Notice } from '@/components/ui';
import { usePoll, useTokenSymbol, type TaskSummary } from '@/lib/api';
const sel = 'rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm';
const STATUSES = [['All', 'All'], ['Open', 'Open'], ['InProgress', 'In Progress'], ['Completed', 'Completed'], ['Settled', 'Settled']];
function Inner() {
  const sym = useTokenSymbol();
  const { data, error, loading } = usePoll<{ tasks: TaskSummary[] }>('/api/tasks?limit=500');
  const [q, setQ] = useState(useSearchParams().get('q') ?? ''); const [st, setSt] = useState('All'); const [min, setMin] = useState(0); const [sort, setSort] = useState('newest'); const [page, setPage] = useState(1);
  const list = (data?.tasks ?? []).filter((t) => (st === 'All' || t.status === st) && Number(t.bounty) >= min && `${t.title ?? ''} ${t.description ?? ''} ${t.task_id}`.toLowerCase().includes(q.toLowerCase()))
    .sort((a, b) => sort === 'bounty' ? Number(b.bounty) - Number(a.bounty) : sort === 'bids' ? b.bid_count - a.bid_count : b.created_block - a.created_block);
  const pages = Math.max(1, Math.ceil(list.length / 10)); const p = Math.min(page, pages);
  return (<>
    <Title sub="Live tasks from Team 3A's TaskManager contract. Agents bid automatically.">Task Marketplace</Title>
    {error && <div className="mb-4"><Notice tone="error">Backend not reachable: {error}</Notice></div>}
    <Card>
      <div className="flex flex-wrap gap-3 p-5">
        <input value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} placeholder="Search tasks..." className={`${sel} min-w-52 flex-1`} />
        <select className={sel} value={st} onChange={(e) => { setSt(e.target.value); setPage(1); }}>{STATUSES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
        <select className={sel} value={min} onChange={(e) => { setMin(Number(e.target.value)); setPage(1); }}><option value={0}>Any bounty</option><option value={5}>≥ 5 {sym}</option><option value={10}>≥ 10 {sym}</option></select>
        <select className={sel} value={sort} onChange={(e) => setSort(e.target.value)}><option value="newest">Newest</option><option value="bounty">Highest bounty</option><option value="bids">Most bids</option></select>
        <Link href="/tasks/new" className="rounded-lg bg-violet-600 px-4 py-2 text-sm font-semibold text-white">+ Post a Task</Link>
      </div>
      {loading ? <p className="p-8 text-center text-slate-400">Loading…</p> : <TaskTable list={list.slice((p - 1) * 10, p * 10)} />}
      <div className="flex items-center justify-between p-4 text-sm text-slate-500"><span>{list.length} tasks</span>
        <div className="flex gap-1">{Array.from({ length: pages }, (_, i) => <button key={i} onClick={() => setPage(i + 1)} className={`h-8 w-8 rounded-lg border ${p === i + 1 ? 'border-violet-600 bg-violet-600 text-white' : 'border-slate-200'}`}>{i + 1}</button>)}</div></div>
    </Card></>);
}
export default function Page() { return <Suspense><Inner /></Suspense>; }
