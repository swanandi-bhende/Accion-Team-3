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
  const token = useReadContract({ address: cfg.data?.contracts.Token, abi: erc20Abi, functionName: 'balanceOf', args: address ? [address] : undefined, query: { enabled: !!address && !!cfg.data } });
  return (<>
    <Title sub="Your connected browser wallet (MetaMask). Balances are read directly from the chain.">Wallet</Title>
    {!isConnected || !address ? <Notice tone="warn">Connect your wallet with the button at the top right.</Notice> : (
      <Card className="flex flex-wrap items-center justify-between gap-4 bg-gradient-to-r from-violet-600 to-blue-500 p-6 text-white">
        <div><div className="text-sm opacity-80">Connected wallet · {marketChain.name}</div><div className="font-mono text-lg">{address}</div>
          <div className="mt-2 text-4xl font-extrabold">{token.data !== undefined ? formatUnits(token.data, cfg.data?.token.decimals ?? 18) : '…'} {cfg.data?.token.symbol ?? 'TEST'}</div>
          <div className="mt-1 text-sm opacity-90">{native.data ? `${formatUnits(native.data.value, native.data.decimals)} 0G for gas` : ''}</div></div>
        <a className="rounded-lg bg-white/20 px-4 py-2 text-sm font-semibold" href={addressUrl(address)} target="_blank" rel="noreferrer">View on explorer</a>
      </Card>)}
  </>);
}
