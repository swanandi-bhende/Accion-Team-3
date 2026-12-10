'use client';
import { formatUnits } from 'viem';
import { useBalance, useConnection, useReadContract } from 'wagmi';
import { Card, Title, Notice } from '@/components/ui';
import { marketChain, erc20Abi } from '@/config/chain';
import { usePoll, type MarketConfig } from '@/lib/api';
import { addressUrl } from '@/lib/format';

export default function Wallet() {
  const { address, isConnected } = useConnection();
  const cfg = usePoll<MarketConfig>('/api/config', 60000);
  const native = useBalance({ address, chainId: marketChain.id, query: { enabled: !!address } });
  const token = useReadContract({
    address: cfg.data?.contracts.Token,
    abi: erc20Abi,
    functionName: 'balanceOf',
    args: address ? [address] : undefined,
    query: { enabled: !!address && !!cfg.data },
  });

  return (
    <>
      <Title eyebrow={marketChain.name} sub="Your connected browser wallet (MetaMask). Balances are read directly from the chain.">
        Wallet
      </Title>
      {!isConnected || !address ? (
        <Notice tone="warn">Connect your wallet with the button at the top right.</Notice>
      ) : (
        <Card className="flex flex-wrap items-center justify-between gap-4 p-6">
          <div>
            <p className="eyebrow">Connected wallet · {marketChain.name}</p>
            <div className="mt-2 break-all font-mono text-[16px] text-[var(--ink)]">{address}</div>
            <div className="mt-3 font-mono text-[32px] font-medium tabular-nums">
              {token.data !== undefined ? formatUnits(token.data, cfg.data?.token.decimals ?? 18) : '…'}{' '}
              {cfg.data?.token.symbol ?? 'TEST'}
            </div>
            <div className="mt-1 font-mono text-[13px] text-[var(--muted)]">
              {native.data ? `${formatUnits(native.data.value, native.data.decimals)} 0G for gas` : ''}
            </div>
          </div>
          <a
            className="inline-flex items-center justify-center rounded-[2px] border border-[var(--accent)] bg-[var(--accent)] px-4 py-2.5 text-[12.5px] font-medium uppercase tracking-[0.03em] text-[var(--on-accent)] no-underline hover:border-[var(--accent-ink)] hover:bg-[var(--accent-ink)]"
            href={addressUrl(address)}
            target="_blank"
            rel="noreferrer"
          >
            View on explorer
          </a>
        </Card>
      )}
    </>
  );
}
