import Link from 'next/link';
import React from 'react';
import { useTokenSymbol, type TaskSummary } from '@/lib/api';
import { statusLabel, timeLeft } from '@/lib/format';

export const Card = ({ children, className = '' }: { children: React.ReactNode; className?: string }) => (
  <div className={`panel ${className}`}>{children}</div>
);

const tones: Record<string, string> = {
  Open: 'pill-ok',
  'In Progress': 'pill-info',
  InProgress: 'pill-info',
  Completed: 'pill-accent',
  Settled: 'pill-ok',
  Expired: '',
  ACTIVE: 'pill-ok',
  PAUSED: 'pill-warn',
  INACTIVE: '',
  REGISTERED: '',
  ERROR: 'pill-bad',
  Submitted: 'pill-info',
  galileo: 'pill-ok',
  local: 'pill-warn',
  simulation: 'pill-warn',
};

export const Badge = ({ children, tone }: { children: React.ReactNode; tone?: string }) => (
  <span className={`pill ${tones[tone ?? String(children)] ?? 'pill-info'}`}>{children}</span>
);

export const Btn = ({
  children,
  onClick,
  variant = 'primary',
  className = '',
  disabled = false,
}: {
  children: React.ReactNode;
  onClick?: () => void;
  variant?: 'primary' | 'ghost';
  className?: string;
  disabled?: boolean;
}) => (
  <button
    disabled={disabled}
    onClick={onClick}
    className={`inline-flex cursor-pointer items-center justify-center gap-2 rounded-[2px] border px-3.5 py-2.5 text-[12.5px] font-medium uppercase tracking-[0.03em] transition disabled:cursor-not-allowed disabled:opacity-55 ${
      variant === 'primary'
        ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--on-accent)] hover:border-[var(--accent-ink)] hover:bg-[var(--accent-ink)]'
        : 'border-[var(--line)] bg-[var(--surface)] text-[var(--ink)] hover:border-[var(--faint)]'
    } ${className}`}
  >
    {children}
  </button>
);

export const Title = ({
  children,
  sub,
  eyebrow,
}: {
  children: React.ReactNode;
  sub?: string;
  eyebrow?: string;
}) => (
  <div className="flex flex-wrap items-end justify-between gap-4">
    <div>
      {eyebrow && <p className="eyebrow mb-2">{eyebrow}</p>}
      <h1 className="text-[clamp(26px,3vw,34px)] font-medium tracking-[-0.02em] text-[var(--ink)]">{children}</h1>
      {sub && <p className="mt-1.5 max-w-[70ch] text-[var(--muted)]">{sub}</p>}
    </div>
  </div>
);

export const Stat = ({
  label,
  value,
}: {
  label: string;
  value: string | number;
  icon?: React.ReactNode;
}) => (
  <div className="stat-cell">
    <span className="font-mono text-[24px] font-medium leading-[1.1] tabular-nums text-[var(--ink)]">{value}</span>
    <span className="text-[12.5px] text-[var(--muted)]">{label}</span>
  </div>
);

export const Notice = ({
  children,
  tone = 'info',
}: {
  children: React.ReactNode;
  tone?: 'info' | 'error' | 'warn';
}) => (
  <div
    className={`rounded-[4px] px-3.5 py-2.5 text-[13.5px] ${
      tone === 'error'
        ? 'bg-[var(--alert-soft)] text-[var(--alert)]'
        : tone === 'warn'
        ? 'bg-[var(--warn-soft)] text-[var(--warn)]'
        : 'bg-[var(--info-soft)] text-[var(--info)]'
    }`}
  >
    {children}
  </div>
);

export function TaskTable({ list }: { list: TaskSummary[] }) {
  const symbol = useTokenSymbol();
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-[14px]">
        <thead>
          <tr className="border-b border-[var(--line)] bg-[var(--surface-2)] font-mono text-[11.5px] font-medium uppercase tracking-[0.05em] text-[var(--muted)]">
            {['Task', 'Bounty', 'Deadline', 'Bids', 'Agent', 'Status'].map((h) => (
              <th key={h} className="whitespace-nowrap px-4 py-3">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {list.map((t) => (
            <tr
              key={t.task_id}
              className="border-b border-[var(--line)] transition last:border-b-0 hover:bg-[var(--surface-2)]"
            >
              <td className="px-4 py-3">
                <Link href={`/tasks/${t.task_id}`} className="block text-[var(--ink)] no-underline">
                  <span className="block font-semibold">
                    {t.title ?? 'Task without details'}{' '}
                    <span className="font-mono text-[12px] font-normal text-[var(--muted)]">
                      {t.task_id.slice(0, 10)}…
                    </span>
                  </span>
                  <span className="block max-w-md truncate text-[12.5px] text-[var(--muted)]">
                    {t.description ?? 'No Team 3C details for this task'}
                  </span>
                </Link>
              </td>
              <td className="whitespace-nowrap px-4 py-3 font-mono font-medium tabular-nums">
                {t.bounty} {symbol}
                {!t.fully_funded && <span className="ml-1.5 text-[11.5px] text-[var(--warn)]">(unfunded)</span>}
              </td>
              <td className="whitespace-nowrap px-4 py-3 text-[var(--muted)]">
                {t.status === 'Open' ? timeLeft(t.deadline) : '—'}
              </td>
              <td className="px-4 py-3 font-mono tabular-nums text-[var(--muted)]">{t.bid_count}</td>
              <td className="whitespace-nowrap px-4 py-3 font-mono text-[12.5px] text-[var(--ink)]">
                {t.worker_agent_id ?? '—'}
              </td>
              <td className="whitespace-nowrap px-4 py-3">
                <Badge tone={t.status}>{statusLabel[t.status] ?? t.status}</Badge>
              </td>
            </tr>
          ))}
          {!list.length && (
            <tr>
              <td colSpan={6} className="px-4 py-8 text-center text-[var(--muted)]">
                No tasks found
              </td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
