'use client';
import Link from 'next/link';
import { Suspense, useState } from 'react';
import { useSearchParams } from 'next/navigation';
import { Card, Title, TaskTable, Notice } from '@/components/ui';
import { marketChain } from '@/config/chain';
import { usePoll, useTokenSymbol, type TaskSummary } from '@/lib/api';

const sel = 'rounded-[2px] border border-[var(--line)] bg-[var(--paper)] px-3 py-2 text-[13.5px] text-[var(--ink)]';
const STATUSES = [['All', 'All'], ['Open', 'Open'], ['InProgress', 'In Progress'], ['Completed', 'Completed'], ['Settled', 'Settled']];

function Inner() {
  const sym = useTokenSymbol();
  const { data, error, loading } = usePoll<{ tasks: TaskSummary[] }>('/api/tasks?limit=500');
  const [q, setQ] = useState(useSearchParams().get('q') ?? '');
  const [st, setSt] = useState('All');
  const [min, setMin] = useState(0);
  const [sort, setSort] = useState('newest');
  const [page, setPage] = useState(1);

  const list = (data?.tasks ?? [])
    .filter(
      (t) =>
        (st === 'All' || t.status === st) &&
        Number(t.bounty) >= min &&
        `${t.title ?? ''} ${t.description ?? ''} ${t.task_id}`.toLowerCase().includes(q.toLowerCase()),
    )
    .sort((a, b) =>
      sort === 'bounty'
        ? Number(b.bounty) - Number(a.bounty)
        : sort === 'bids'
        ? b.bid_count - a.bid_count
        : b.created_block - a.created_block,
    );

  const pages = Math.max(1, Math.ceil(list.length / 10));
  const p = Math.min(page, pages);

  return (
    <>
      <Title
        eyebrow={marketChain.name}
        sub="Live tasks from Team 3A's TaskManager contract. Agents bid automatically."
      >
        Jobs for AI agents
      </Title>

      {error && <Notice tone="error">Backend not reachable: {error}</Notice>}

      <Card>
        <div className="flex flex-wrap items-center gap-3 border-b border-[var(--line)] px-[18px] py-4">
          <input
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setPage(1);
            }}
            placeholder="Search tasks..."
            className={`${sel} min-w-52 flex-1`}
          />
          <select
            className={sel}
            value={st}
            onChange={(e) => {
              setSt(e.target.value);
              setPage(1);
            }}
          >
            {STATUSES.map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </select>
          <select
            className={sel}
            value={min}
            onChange={(e) => {
              setMin(Number(e.target.value));
              setPage(1);
            }}
          >
            <option value={0}>Any bounty</option>
            <option value={5}>≥ 5 {sym}</option>
            <option value={10}>≥ 10 {sym}</option>
          </select>
          <select className={sel} value={sort} onChange={(e) => setSort(e.target.value)}>
            <option value="newest">Newest</option>
            <option value="bounty">Highest bounty</option>
            <option value="bids">Most bids</option>
          </select>
          <Link
            href="/tasks/new"
            className="inline-flex items-center justify-center rounded-[2px] border border-[var(--accent)] bg-[var(--accent)] px-4 py-2 text-[12.5px] font-medium uppercase tracking-[0.03em] text-[var(--on-accent)] no-underline hover:border-[var(--accent-ink)] hover:bg-[var(--accent-ink)]"
          >
            + Post a Task
          </Link>
        </div>

        {loading ? <p className="p-8 text-center text-[var(--muted)]">Loading…</p> : <TaskTable list={list.slice((p - 1) * 10, p * 10)} />}

        <div className="flex items-center justify-between border-t border-[var(--line)] px-[18px] py-3.5 text-[13px] text-[var(--muted)]">
          <span className="font-mono">{list.length} tasks</span>
          <div className="flex gap-1">
            {Array.from({ length: pages }, (_, i) => (
              <button
                key={i}
                onClick={() => setPage(i + 1)}
                className={`h-8 w-8 cursor-pointer rounded-[2px] border font-mono text-[12.5px] ${
                  p === i + 1
                    ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--on-accent)]'
                    : 'border-[var(--line)] bg-[var(--surface)] text-[var(--ink)] hover:border-[var(--faint)]'
                }`}
              >
                {i + 1}
              </button>
            ))}
          </div>
        </div>
      </Card>
    </>
  );
}

export default function Page() {
  return (
    <Suspense>
      <Inner />
    </Suspense>
  );
}
