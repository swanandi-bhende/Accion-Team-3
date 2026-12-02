'use client';
import { Title, Card, Notice } from '@/components/ui';
import { usePoll, type Health, type MarketConfig } from '@/lib/api';
import { API_URL } from '@/lib/api';
import { addressUrl } from '@/lib/format';
export default function Settings() {
  const cfg = usePoll<MarketConfig>('/api/config', 30000);
  const health = usePoll<Health>('/api/health', 5000);
  return (<>
    <Title sub="Where this UI is connected.">Settings</Title>
    {cfg.error && <div className="mb-4"><Notice tone="error">Backend at {API_URL} not reachable: {cfg.error}</Notice></div>}
    <div className="grid gap-6 lg:grid-cols-2">
      <Card className="space-y-2 p-6 text-sm"><h2 className="font-bold">Backend</h2><div>API: <span className="font-mono">{API_URL}</span></div>
        {health.data && <><div>Mode: <b>{health.data.mode}</b> · chain {health.data.chain_id}</div><div>Latest block {health.data.latest_block ?? '—'} · indexed {health.data.indexed_block ?? '—'}</div><div>Active agents: {health.data.agents_active}</div></>}</Card>
      <Card className="space-y-2 p-6 text-sm"><h2 className="font-bold">Team 3A contracts</h2>
        {cfg.data && Object.entries(cfg.data.contracts).map(([name, address]) => <div key={name} className="flex justify-between gap-2"><span>{name}</span><a className="font-mono text-violet-600" href={addressUrl(address)} target="_blank" rel="noreferrer">{address}</a></div>)}
        {cfg.data && <div>Token: {cfg.data.token.symbol} ({cfg.data.token.decimals} decimals) · RPC {cfg.data.rpc_url}</div>}</Card>
    </div></>);
}
