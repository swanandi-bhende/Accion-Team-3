'use client';
import Link from 'next/link';
import { useState } from 'react';
import { useConnection } from 'wagmi';
import { Card, Title, TaskTable, Notice } from '@/components/ui';
import { usePoll, type TaskSummary } from '@/lib/api';
const tabs = [['All', 'All'], ['Open', 'Open'], ['InProgress', 'In Progress'], ['Completed', 'Completed'], ['Settled', 'Settled']];
export default function MyTasks() {
  const { address } = useConnection();
  const [tab, setTab] = useState('All');
  const { data, error } = usePoll<{ tasks: TaskSummary[] }>(address ? `/api/tasks?creator=${address}&limit=500` : null);
  const list = (data?.tasks ?? []).filter((t) => tab === 'All' || t.status === tab);
  return (<>
    <Title sub="Tasks created by your connected wallet.">My Tasks</Title>
    {!address ? <Notice tone="warn">Connect your wallet to see your tasks.</Notice> : (<>
      <div className="mb-4 flex flex-wrap items-center gap-2">{tabs.map(([v, l]) => <button key={v} onClick={() => setTab(v)} className={`rounded-lg border px-4 py-1.5 text-sm ${tab === v ? 'border-violet-600 bg-violet-600 text-white' : 'border-slate-200 bg-white text-slate-600'}`}>{l}</button>)}
        <Link href="/tasks/new" className="ml-auto rounded-lg bg-violet-600 px-4 py-2 text-sm font-semibold text-white">+ Post a Task</Link></div>
      {error && <Notice tone="error">{error}</Notice>}
      <Card><TaskTable list={list} /></Card></>)}
  </>);
}
