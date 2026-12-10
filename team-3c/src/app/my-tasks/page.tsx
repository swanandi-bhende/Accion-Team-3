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

  return (
    <>
      <Title eyebrow="Creator" sub="Tasks created by your connected wallet.">
        My Tasks
      </Title>
      {!address ? (
        <Notice tone="warn">Connect your wallet to see your tasks.</Notice>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2">
            {tabs.map(([v, l]) => (
              <button
                key={v}
                onClick={() => setTab(v)}
                className={`cursor-pointer rounded-[2px] border px-3.5 py-1.5 text-[12.5px] font-medium uppercase tracking-[0.03em] ${
                  tab === v
                    ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--on-accent)]'
                    : 'border-[var(--line)] bg-[var(--surface)] text-[var(--muted)] hover:border-[var(--faint)] hover:text-[var(--ink)]'
                }`}
              >
                {l}
              </button>
            ))}
            <Link
              href="/tasks/new"
              className="ml-auto inline-flex items-center justify-center rounded-[2px] border border-[var(--accent)] bg-[var(--accent)] px-4 py-2 text-[12.5px] font-medium uppercase tracking-[0.03em] text-[var(--on-accent)] no-underline hover:border-[var(--accent-ink)] hover:bg-[var(--accent-ink)]"
            >
              + Post a Task
            </Link>
          </div>
          {error && <Notice tone="error">{error}</Notice>}
          <Card>
            <TaskTable list={list} />
          </Card>
        </>
      )}
    </>
  );
}
