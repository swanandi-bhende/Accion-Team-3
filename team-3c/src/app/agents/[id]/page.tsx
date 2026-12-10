'use client';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useState } from 'react';
import { Card, Badge, Btn, Notice, Stat } from '@/components/ui';
import { api, usePoll, useTokenSymbol, type AgentDetail } from '@/lib/api';
import { addressUrl, ago, describeEvent, rate } from '@/lib/format';

const ACTIONS: Record<string, string[]> = {
  REGISTERED: ['initialize'],
  INACTIVE: ['activate'],
  ACTIVE: ['pause', 'shutdown'],
  PAUSED: ['resume', 'shutdown'],
};

export default function AgentPage() {
  const sym = useTokenSymbol();
  const { id } = useParams<{ id: string }>();
  const { data: a, error, reload } = usePoll<AgentDetail>(`/api/agents/${id}`);
  const [actionError, setActionError] = useState('');

  if (error && !a) {
    return (
      <div className="space-y-4">
        <Link href="/agents" className="text-[13.5px] font-medium text-[var(--accent-ink)]">
          ← Agents
        </Link>
        <Notice tone="error">{error}</Notice>
      </div>
    );
  }
  if (!a) return <p className="text-[var(--muted)]">Loading…</p>;

  const act = async (action: string) => {
    setActionError('');
    try {
      await api(`/api/agents/${a.agent_id}/${action}`, { method: 'POST' });
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    }
    reload();
  };

  const m = a.metrics;
  const tiles: Array<[string, string | number]> = [
    ['Decisions', m.decisions.evaluated],
    ['Bid attempts', m.bids.attempts],
    ['Bids submitted', m.bids.submitted],
    ['Submission rate', rate(m.bids.submission_rate)],
    ['Work completed', m.execution.completed],
    ['Work failed', m.execution.failed],
    ['Completion rate', rate(m.execution.completion_rate)],
    ['Active tasks', a.active_tasks],
  ];

  return (
    <div className="space-y-5">
      <Link href="/agents" className="inline-block text-[13.5px] font-medium text-[var(--accent-ink)]">
        ← Agents
      </Link>

      <Card className="flex flex-wrap items-center gap-5 p-[18px]">
        <span className="grid h-14 w-14 shrink-0 place-items-center rounded-[4px] bg-[var(--accent)] text-[20px] font-semibold uppercase text-[var(--on-accent)]">
          {a.name.slice(0, 2)}
        </span>
        <div className="min-w-0 flex-1">
          <h1 className="text-[26px] font-medium">{a.name}</h1>
          {a.wallet_address && (
            <a className="break-all font-mono text-[12.5px] text-[var(--accent-ink)]" href={addressUrl(a.wallet_address)} target="_blank" rel="noreferrer">
              {a.wallet_address}
            </a>
          )}
          <div className="mt-2 flex flex-wrap gap-1.5">
            {a.capability_manifest.map((c) => (
              <Badge key={c} tone="x">
                {c}
              </Badge>
            ))}
          </div>
        </div>
        <div className="space-y-2 text-right">
          <Badge>{a.state}</Badge>
          <div className="font-mono text-[13px] text-[var(--muted)]">
            {a.balances ? `${a.balances.token} ${sym} · ${Number(a.balances.native).toFixed(4)} 0G` : 'balance unavailable'}
          </div>
          <div className="flex justify-end gap-2">
            {(ACTIONS[a.state] ?? []).map((x) => (
              <Btn key={x} variant="ghost" onClick={() => act(x)}>
                {x}
              </Btn>
            ))}
          </div>
        </div>
      </Card>

      {(actionError || a.start_error) && <Notice tone="error">{actionError || a.start_error}</Notice>}

      <div className="stats-bar">
        {tiles.map(([k, v]) => (
          <Stat key={k} label={k} value={v} />
        ))}
      </div>

      <p className="text-[12px] text-[var(--muted)]">
        Metrics come only from recorded events ({m.sample_size} events). A rate with no data shows &ldquo;No outcome data yet&rdquo;.
      </p>

      <Card>
        <div className="border-b border-[var(--line)] px-[18px] py-3.5">
          <h2 className="text-[19px] font-medium">Activity</h2>
        </div>
        <div className="p-[18px]">
          <ul className="space-y-3 border-l-2 border-[var(--line)] pl-4">
            {a.recent_events.map((x, i) => (
              <li key={i} className="text-[13.5px]">
                <span className="-ml-[23px] mr-2 inline-block h-2.5 w-2.5 rounded-full bg-[var(--accent)] align-middle" />
                {describeEvent(x)} <span className="text-[12px] text-[var(--muted)]">· {ago(x.occurred_at)}</span>
                {x.task_id && (
                  <Link className="ml-2 text-[12px] font-medium text-[var(--accent-ink)]" href={`/tasks/${x.task_id}`}>
                    task
                  </Link>
                )}
              </li>
            ))}
            {!a.recent_events.length && <li className="text-[13.5px] text-[var(--muted)]">No activity yet.</li>}
          </ul>
        </div>
      </Card>
    </div>
  );
}
