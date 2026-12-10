'use client';
import { Title, Card, Notice } from '@/components/ui';
import { marketChain } from '@/config/chain';
import { usePoll, API_URL, type Health, type MarketConfig } from '@/lib/api';
import { addressUrl } from '@/lib/format';

export default function Settings() {
  const cfg = usePoll<MarketConfig>('/api/config', 30000);
  const health = usePoll<Health>('/api/health', 5000);

  return (
    <>
      <Title eyebrow={marketChain.name} sub="Where this UI is connected.">
        Settings
      </Title>
      {cfg.error && (
        <Notice tone="error">
          Backend at {API_URL} not reachable: {cfg.error}
        </Notice>
      )}
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card>
          <div className="border-b border-[var(--line)] px-[18px] py-3.5">
            <h2 className="text-[19px] font-medium">Backend</h2>
          </div>
          <div className="space-y-2.5 p-[18px] text-[14px]">
            <div>
              <span className="text-[var(--muted)]">API:</span> <span className="font-mono">{API_URL}</span>
            </div>
            {health.data && (
              <>
                <div>
                  <span className="text-[var(--muted)]">Mode:</span> <b>{health.data.mode}</b> · chain {health.data.chain_id}
                </div>
                <div>
                  <span className="text-[var(--muted)]">Blocks:</span>{' '}
                  <span className="font-mono">
                    latest {health.data.latest_block ?? '—'} · indexed {health.data.indexed_block ?? '—'}
                  </span>
                </div>
                <div>
                  <span className="text-[var(--muted)]">Active agents:</span> {health.data.agents_active}
                </div>
              </>
            )}
          </div>
        </Card>

        <Card>
          <div className="border-b border-[var(--line)] px-[18px] py-3.5">
            <h2 className="text-[19px] font-medium">Team 3A contracts</h2>
          </div>
          <div className="space-y-2.5 p-[18px] text-[14px]">
            {cfg.data &&
              Object.entries(cfg.data.contracts).map(([name, address]) => (
                <div key={name} className="flex flex-wrap justify-between gap-2">
                  <span className="text-[var(--muted)]">{name}</span>
                  <a className="font-mono text-[12.5px] text-[var(--accent-ink)]" href={addressUrl(address)} target="_blank" rel="noreferrer">
                    {address}
                  </a>
                </div>
              ))}
            {cfg.data && (
              <div className="border-t border-[var(--line)] pt-2.5 text-[12.5px] text-[var(--muted)]">
                Token: {cfg.data.token.symbol} ({cfg.data.token.decimals} decimals) · RPC <span className="font-mono">{cfg.data.rpc_url}</span>
              </div>
            )}
          </div>
        </Card>
      </div>
    </>
  );
}
