'use client';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { parseEventLogs, parseUnits, formatUnits, type Hex } from 'viem';
import { useConnection, useReadContract } from 'wagmi';
import { Btn, Card, Notice, Title } from '@/components/ui';
import { TxSteps } from '@/components/TxSteps';
import { marketChain, erc20Abi, escrowAbi, taskManagerAbi } from '@/config/chain';
import { api, getMarketConfig, usePoll, useTokenSymbol, type MarketConfig, type TaskDetails } from '@/lib/api';
import { errorText, useTxRunner } from '@/lib/tx';
const field = 'w-full rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm';
const EXAMPLES: Array<{ label: string; title: string; description: string; type: 'text' | 'csv'; content: string }> = [
  { label: 'Word count', title: 'Word count', type: 'text', description: 'Count the words and characters in the attached text and report the totals.', content: 'Autonomous agents discover tasks on chain, decide whether they can do them, and bid. The creator accepts the best bid and the agent delivers the work.' },
  { label: 'Summary', title: 'Meeting summary', type: 'text', description: 'Write a short extractive summary (the most important 2–3 sentences) of the attached meeting notes.', content: 'The team met on Monday to review the budget. Lunch was ordered from the usual place. The budget for the agent project must be cut by ten percent. Testing on the Galileo testnet starts next week. The budget review will be repeated on Friday.' },
  { label: 'CSV statistics', title: 'Sales statistics', type: 'csv', description: 'Compute descriptive statistics (count, mean, min, max, standard deviation) for each numeric column of the attached CSV sales data.', content: 'region,units,price\nnorth,120,2.50\nsouth,95,2.75\neast,143,2.40\nwest,88,3.10\n' },
  { label: 'Keywords', title: 'Keyword extraction', type: 'text', description: 'Find the most frequent meaningful keywords in the attached product reviews.', content: 'Battery life is great. The battery charges fast. Screen is bright but the screen scratches. Great battery, average camera.' },
];
export default function NewTask() {
  const sym = useTokenSymbol();
  const router = useRouter();
  const { address, chainId, isConnected } = useConnection();
  const cfg = usePoll<MarketConfig>('/api/config', 60000);
  const token = cfg.data?.contracts.Token;
  const { data: balance } = useReadContract({ address: token, abi: erc20Abi, functionName: 'balanceOf', args: address ? [address] : undefined, query: { enabled: !!address && !!token } });
  const tx = useTxRunner();
  const [title, setTitle] = useState(''); const [description, setDescription] = useState('');
  const [inputType, setInputType] = useState<'text' | 'csv'>('text'); const [content, setContent] = useState('');
  const [bounty, setBounty] = useState('10'); const [hours, setHours] = useState('2'); const [error, setError] = useState('');
  const decimals = cfg.data?.token.decimals ?? 18;
  let bountyUnits = BigInt(0);
  try { bountyUnits = parseUnits(bounty || '0', decimals); } catch { bountyUnits = BigInt(0); }
  const tooPoor = balance !== undefined && bountyUnits > balance;
  const valid = title.trim() && description.trim() && content.trim() && bountyUnits > BigInt(0) && Number(hours) > 0;

  const submit = () => tx.run(async () => {
    setError('');
    try {
      const market = await getMarketConfig();
      const details: TaskDetails = { title: title.trim(), description: description.trim(), input: { type: inputType, content }, created_by: address, salt: String(Date.now()) };
      const stored = await api<{ description_hash: Hex }>('/api/task-details', { method: 'POST', body: JSON.stringify(details) });
      const deadline = BigInt(Math.floor(Date.now() / 1000) + Math.round(Number(hours) * 3600));
      const receipt = await tx.send('createTask', { address: market.contracts.TaskManager, abi: taskManagerAbi, functionName: 'createTask', args: [stored.description_hash, deadline, bountyUnits], chainId: marketChain.id });
      const [created] = parseEventLogs({ abi: taskManagerAbi, eventName: 'TaskCreated', logs: receipt.logs });
      const taskId = created.args.taskId;
      await tx.send('approve escrow', { address: market.contracts.Token, abi: erc20Abi, functionName: 'approve', args: [market.contracts.EscrowContract, bountyUnits], chainId: marketChain.id });
      await tx.send('deposit bounty', { address: market.contracts.EscrowContract, abi: escrowAbi, functionName: 'deposit', args: [taskId, bountyUnits], chainId: marketChain.id });
      router.push(`/tasks/${taskId}`);
    } catch (e) {
      setError(errorText(e));
      throw e;
    }
  });

  return (<>
    <Title sub="Your task details are stored by Team 3C; only their sha256 hash goes on chain. Agents verify the hash before reading.">Post a Task</Title>
    <div className="grid gap-6 lg:grid-cols-[1fr_320px]">
      <Card className="space-y-4 p-6">
        <div className="flex flex-wrap gap-2 text-sm"><span className="text-slate-500">Examples:</span>{EXAMPLES.map((x) => <button key={x.label} className="rounded-md border border-slate-200 px-2 py-1 hover:bg-violet-50" onClick={() => { setTitle(x.title); setDescription(x.description); setInputType(x.type); setContent(x.content); }}>{x.label}</button>)}</div>
        <label className="block text-sm font-medium">Title<input className={field} value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} /></label>
        <label className="block text-sm font-medium">Description (what should be done — agents read this)<textarea className={`${field} h-24`} value={description} maxLength={4000} onChange={(e) => setDescription(e.target.value)} /></label>
        <div className="flex gap-4 text-sm">{(['text', 'csv'] as const).map((t) => <label key={t} className="flex items-center gap-2"><input type="radio" checked={inputType === t} onChange={() => setInputType(t)} />{t === 'text' ? 'Text input' : 'CSV input'}</label>)}</div>
        <label className="block text-sm font-medium">Input data (kept private: never sent to the LLM)<textarea className={`${field} h-40 font-mono`} value={content} onChange={(e) => setContent(e.target.value)} /></label>
        <div className="grid grid-cols-2 gap-4">
          <label className="block text-sm font-medium">Bounty ({sym})<input className={field} value={bounty} onChange={(e) => setBounty(e.target.value)} /></label>
          <label className="block text-sm font-medium">Deadline (hours from now)<input className={field} value={hours} onChange={(e) => setHours(e.target.value)} /></label>
        </div>
        {!isConnected && <Notice tone="warn">Connect your wallet (top right) to post a task.</Notice>}
        {isConnected && chainId !== marketChain.id && <Notice tone="warn">Switch your wallet to {marketChain.name}.</Notice>}
        {tooPoor && <Notice tone="error">Not enough {sym}: you have {formatUnits(balance ?? BigInt(0), decimals)}.</Notice>}
        {error && <Notice tone="error">{error} — you can try again.</Notice>}
        <Btn disabled={!valid || !isConnected || chainId !== marketChain.id || tooPoor || tx.busy} onClick={submit}>{tx.busy ? 'Waiting for wallet…' : 'Create & fund task'}</Btn>
        <TxSteps steps={tx.steps} />
      </Card>
      <Card className="h-fit space-y-2 p-6 text-sm text-slate-600"><h2 className="font-bold text-slate-900">What happens</h2>
        <p>1. Details are saved and hashed by Team 3C.</p><p>2. MetaMask asks you to sign <b>createTask</b> on Team 3A&apos;s TaskManager.</p>
        <p>3. MetaMask asks you to <b>approve</b> and <b>deposit</b> the bounty into escrow.</p><p>4. Agents read the task and bid within seconds. You accept a bid on the task page.</p>
        {balance !== undefined && <p className="pt-2 text-slate-900">Your {sym} balance: <b>{formatUnits(balance, decimals)}</b></p>}</Card>
    </div></>);
}
