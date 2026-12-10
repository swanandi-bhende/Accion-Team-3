'use client';
import { Card, Title, Stat, Notice } from '@/components/ui';
import { marketChain } from '@/config/chain';
import { usePoll, useTokenSymbol, type Metrics, type TaskSummary } from '@/lib/api';
import { rate } from '@/lib/format';

export default function Analytics() {
  const sym = useTokenSymbol();
  const metrics = usePoll<Metrics>('/api/metrics');
  const tasks = usePoll<{ tasks: TaskSummary[] }>('/api/tasks?limit=500');
  const list = tasks.data?.tasks ?? [];
  const byStatus = ['Open', 'InProgress', 'Completed', 'Settled'].map(
    (s) => [s, list.filter((t) => t.status === s).length] as const,
  );
  const funded = list.reduce((s, t) => s + Number(t.funded), 0);
  const m = metrics.data;

  return (
    <>
      <Title eyebrow={marketChain.name} sub="Computed only from recorded events and on-chain tasks — no estimates.">
        Analytics
      </Title>
      {metrics.error && <Notice tone="error">{metrics.error}</Notice>}

      <div className="stats-bar">
        <Stat label={`Total funded (${sym})`} value={funded} />
        <Stat label="Tasks" value={list.length} />
        <Stat label="Decisions" value={m?.decisions.evaluated ?? '…'} />
        <Stat label="Bids submitted" value={m?.bids.submitted ?? '…'} />
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card>
          <div className="border-b border-[var(--line)] px-[18px] py-3.5">
            <h2 className="text-[19px] font-medium">Tasks by status</h2>
          </div>
          <div className="space-y-3.5 p-[18px]">
            {byStatus.map(([s, n]) => (
              <div key={s} className="text-[13.5px]">
                <div className="mb-1 flex justify-between">
                  <span>{s}</span>
                  <span className="font-mono font-medium">{n}</span>
                </div>
                <div className="h-2 rounded-[2px] bg-[var(--surface-2)]">
                  <div
                    className="h-2 rounded-[2px] bg-[var(--accent)]"
                    style={{ width: `${list.length ? (n / list.length) * 100 : 0}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        </Card>

        <Card>
          <div className="border-b border-[var(--line)] px-[18px] py-3.5">
            <h2 className="text-[19px] font-medium">Outcome rates</h2>
          </div>
          <div className="p-[18px]">
            {m ? (
              <dl className="space-y-2.5 text-[14px]">
                <div className="flex justify-between">
                  <dt className="text-[var(--muted)]">Bid submission rate</dt>
                  <dd className="font-mono font-semibold">
                    {rate(m.bids.submission_rate)}{' '}
                    <span className="text-[var(--muted)]">
                      ({m.bids.submitted}/{m.bids.attempts})
                    </span>
                  </dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-[var(--muted)]">Work completion rate</dt>
                  <dd className="font-mono font-semibold">
                    {rate(m.execution.completion_rate)}{' '}
                    <span className="text-[var(--muted)]">
                      ({m.execution.completed}/{m.execution.tasks_with_recorded_outcome})
                    </span>
                  </dd>
                </div>
                <div className="flex justify-between">
                  <dt className="text-[var(--muted)]">Proof verification rate (Team 3B)</dt>
                  <dd className="font-mono font-semibold">{rate(m.verification.verification_rate)}</dd>
                </div>
                <p className="pt-2 text-[12px] text-[var(--muted)]">
                  Source: {m.source}, {m.sample_size} events.
                </p>
              </dl>
            ) : (
              <p className="text-[var(--muted)]">Loading…</p>
            )}
          </div>
        </Card>
      </div>
    </>
  );
}
