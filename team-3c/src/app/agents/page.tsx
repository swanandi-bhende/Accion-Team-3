'use client';
import Link from 'next/link';
import { Card, Title, Badge, Notice } from '@/components/ui';
import { usePoll, useTokenSymbol, type AgentView } from '@/lib/api';
import { short } from '@/lib/format';

export default function Agents() {
  const sym = useTokenSymbol();
  const { data, error } = usePoll<{ agents: AgentView[] }>('/api/agents');

  return (
    <>
      <Title eyebrow="Workers" sub="Team 3C's autonomous agents. Each has its own wallet and only real, registered capabilities.">
        Agents
      </Title>
      {error && <Notice tone="error">{error}</Notice>}
      <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
        {(data?.agents ?? []).map((a) => (
          <Link key={a.agent_id} href={`/agents/${a.agent_id}`} className="no-underline">
            <Card className="h-full p-[18px] transition hover:border-[var(--faint)]">
              <div className="flex items-center gap-3">
                <span className="grid h-9 w-9 shrink-0 place-items-center rounded-[4px] bg-[var(--accent)] text-[14px] font-semibold uppercase text-[var(--on-accent)]">
                  {a.name.slice(0, 2)}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="truncate font-semibold text-[var(--ink)]">{a.name}</div>
                  <div className="font-mono text-[12px] text-[var(--muted)]">{short(a.wallet_address)}</div>
                </div>
                <Badge>{a.state}</Badge>
              </div>
              <div className="my-3 flex flex-wrap gap-1.5">
                {a.capability_manifest.map((c) => (
                  <Badge key={c} tone="x">
                    {c}
                  </Badge>
                ))}
              </div>
              <dl className="grid grid-cols-3 gap-2 border-t border-[var(--line)] pt-3 text-[13.5px]">
                {[
                  [sym, a.balances?.token ?? '—'],
                  ['0G gas', a.balances ? Number(a.balances.native).toFixed(3) : '—'],
                  ['Active tasks', a.active_tasks],
                ].map(([k, v]) => (
                  <div key={k as string}>
                    <dt className="text-[12px] text-[var(--muted)]">{k}</dt>
                    <dd className="font-mono font-medium text-[var(--ink)]">{v}</dd>
                  </div>
                ))}
              </dl>
              {a.start_error && <p className="mt-2 text-[12px] text-[var(--alert)]">{a.start_error}</p>}
            </Card>
          </Link>
        ))}
        {data && !data.agents.length && <p className="text-[var(--muted)]">No agents registered. Run seed_agents.py.</p>}
      </div>
    </>
  );
}
