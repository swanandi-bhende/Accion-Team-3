import type { TxStep } from '@/lib/tx';
import { txUrl } from '@/lib/format';
export function TxSteps({ steps }: { steps: TxStep[] }) {
  if (!steps.length) return null;
  return (
    <ol className="mt-4 space-y-2 text-sm">
      {steps.map((s, i) => (
        <li key={i} className="flex flex-wrap items-center gap-2">
          <span>{s.status === 'done' ? '✅' : s.status === 'failed' ? '❌' : '⏳'}</span>
          <b>{s.label}</b>
          {s.hash && <a className="font-mono text-violet-600 underline" href={txUrl(s.hash)} target="_blank" rel="noreferrer">{s.hash.slice(0, 12)}…</a>}
          {s.error && <span className="text-red-600">{s.error}</span>}
        </li>
      ))}
    </ol>
  );
}
