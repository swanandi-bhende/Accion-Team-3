import type { TxStep } from '@/lib/tx';
import { txUrl } from '@/lib/format';

export function TxSteps({ steps }: { steps: TxStep[] }) {
  if (!steps.length) return null;
  return (
    <ol className="mt-4 list-none space-y-2 border-t border-[var(--line)] pt-4 text-[13.5px]">
      {steps.map((s, i) => (
        <li key={i} className="flex flex-wrap items-center gap-2.5">
          <span
            className={`grid h-6 w-6 shrink-0 place-items-center rounded-full border-2 text-[12px] font-bold ${
              s.status === 'done'
                ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--on-accent)]'
                : s.status === 'failed'
                ? 'border-[var(--alert)] bg-[var(--alert)] text-white'
                : 'border-[var(--info)] text-[var(--info)]'
            }`}
          >
            {s.status === 'done' ? '✓' : s.status === 'failed' ? '✕' : '•'}
          </span>
          <span className="font-semibold text-[var(--ink)]">{s.label}</span>
          {s.hash && (
            <a
              className="font-mono text-[12px] text-[var(--accent-ink)] underline"
              href={txUrl(s.hash)}
              target="_blank"
              rel="noreferrer"
            >
              {s.hash.slice(0, 12)}…
            </a>
          )}
          {s.error && <span className="text-[12.5px] text-[var(--alert)]">{s.error}</span>}
        </li>
      ))}
    </ol>
  );
}
