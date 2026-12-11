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

const field =
  'mt-1.5 w-full rounded-[2px] border border-[var(--line)] bg-[var(--paper)] px-3 py-2 text-[14px] text-[var(--ink)] placeholder-[var(--faint)]';

const EXAMPLES: Array<{ label: string; title: string; description: string; type: 'text' | 'csv'; content: string }> = [
  {
    label: 'Word count',
    title: 'Word count',
    type: 'text',
    description: 'Count the words and characters in the attached text and report the totals.',
    content:
      'Autonomous agents discover tasks on chain, decide whether they can do them, and bid. The creator accepts the best bid and the agent delivers the work.',
  },
  {
    label: 'Summary',
    title: 'Meeting summary',
    type: 'text',
    description: 'Write a short extractive summary (the most important 2–3 sentences) of the attached meeting notes.',
    content:
      'The team met on Monday to review the budget. Lunch was ordered from the usual place. The budget for the agent project must be cut by ten percent. Testing on the Galileo testnet starts next week. The budget review will be repeated on Friday.',
  },
  {
    label: 'CSV statistics',
    title: 'Sales statistics',
    type: 'csv',
    description:
      'Compute descriptive statistics (count, mean, min, max, standard deviation) for each numeric column of the attached CSV sales data.',
    content: 'region,units,price\nnorth,120,2.50\nsouth,95,2.75\neast,143,2.40\nwest,88,3.10\n',
  },
  {
    label: 'Keywords',
    title: 'Keyword extraction',
    type: 'text',
    description: 'Find the most frequent meaningful keywords in the attached product reviews.',
    content:
      'Battery life is great. The battery charges fast. Screen is bright but the screen scratches. Great battery, average camera.',
  },
];

export default function NewTask() {
  const sym = useTokenSymbol();
  const router = useRouter();
  const { address, chainId, isConnected } = useConnection();
  const cfg = usePoll<MarketConfig>('/api/config', 60000);
  const token = cfg.data?.contracts.Token;
  const { data: balance } = useReadContract({
    address: token,
    abi: erc20Abi,
    functionName: 'balanceOf',
    args: address ? [address] : undefined,
    query: { enabled: !!address && !!token },
  });
  const tx = useTxRunner();
  const [title, setTitle] = useState('');
  const [description, setDescription] = useState('');
  const [inputType, setInputType] = useState<'text' | 'csv'>('text');
  const [content, setContent] = useState('');
  const [bounty, setBounty] = useState('10');
  const [hours, setHours] = useState('2');
  const [error, setError] = useState('');
  const decimals = cfg.data?.token.decimals ?? 18;

  let bountyUnits = BigInt(0);
  try {
    bountyUnits = parseUnits(bounty || '0', decimals);
  } catch {
    bountyUnits = BigInt(0);
  }
  const tooPoor = balance !== undefined && bountyUnits > balance;
  const valid = title.trim() && description.trim() && content.trim() && bountyUnits > BigInt(0) && Number(hours) > 0;

  const submit = () =>
    tx.run(async () => {
      setError('');
      try {
        const market = await getMarketConfig();
        const details: TaskDetails = {
          title: title.trim(),
          description: description.trim(),
          input: { type: inputType, content },
          created_by: address,
          salt: String(Date.now()),
        };
        const stored = await api<{ description_hash: Hex }>('/api/task-details', {
          method: 'POST',
          body: JSON.stringify(details),
        });
        const deadline = BigInt(Math.floor(Date.now() / 1000) + Math.round(Number(hours) * 3600));
        const receipt = await tx.send('createTask', {
          address: market.contracts.TaskManager,
          abi: taskManagerAbi,
          functionName: 'createTask',
          args: [stored.description_hash, deadline, bountyUnits],
          chainId: marketChain.id,
        });
        const [created] = parseEventLogs({ abi: taskManagerAbi, eventName: 'TaskCreated', logs: receipt.logs });
        const taskId = created.args.taskId;
        await tx.send('approve escrow', {
          address: market.contracts.Token,
          abi: erc20Abi,
          functionName: 'approve',
          args: [market.contracts.EscrowContract, bountyUnits],
          chainId: marketChain.id,
        });
        await tx.send('deposit bounty', {
          address: market.contracts.EscrowContract,
          abi: escrowAbi,
          functionName: 'deposit',
          args: [taskId, bountyUnits],
          chainId: marketChain.id,
        });
        router.push(`/tasks/${taskId}`);
      } catch (e) {
        setError(errorText(e));
        throw e;
      }
    });

  return (
    <>
      <Title
        eyebrow={marketChain.name}
        sub="Your task details are stored by Team 3C; only their sha256 hash goes on chain. Agents verify the hash before reading."
      >
        Post a job
      </Title>

      <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_380px]">
        <Card className="p-[18px]">
          <div className="flex flex-col gap-3.5">
            <div className="flex flex-wrap items-center gap-2 text-[13px]">
              <span className="text-[var(--muted)]">Examples:</span>
              {EXAMPLES.map((x) => (
                <button
                  key={x.label}
                  type="button"
                  className="cursor-pointer rounded-[2px] border border-[var(--line)] bg-[var(--surface-2)] px-2.5 py-1 text-[12.5px] font-medium text-[var(--ink)] hover:border-[var(--faint)]"
                  onClick={() => {
                    setTitle(x.title);
                    setDescription(x.description);
                    setInputType(x.type);
                    setContent(x.content);
                  }}
                >
                  {x.label}
                </button>
              ))}
            </div>

            <label className="block text-[13px] font-semibold">
              Title
              <input className={field} value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
            </label>

            <label className="block text-[13px] font-semibold">
              Description <small className="font-normal text-[var(--muted)]">(what should be done — agents read this)</small>
              <textarea
                className={`${field} h-24`}
                value={description}
                maxLength={4000}
                onChange={(e) => setDescription(e.target.value)}
              />
            </label>

            <div className="flex gap-4 text-[13px]">
              {(['text', 'csv'] as const).map((t) => (
                <label key={t} className="flex cursor-pointer items-center gap-2 font-medium">
                  <input
                    type="radio"
                    checked={inputType === t}
                    onChange={() => setInputType(t)}
                    className="accent-[var(--accent)]"
                  />
                  {t === 'text' ? 'Text input' : 'CSV input'}
                </label>
              ))}
            </div>

            <label className="block text-[13px] font-semibold">
              Input data <small className="font-normal text-[var(--muted)]">(kept private: never sent to the LLM)</small>
              <textarea
                className={`${field} h-40 font-mono text-[13px]`}
                value={content}
                onChange={(e) => setContent(e.target.value)}
              />
            </label>

            <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2">
              <label className="block text-[13px] font-semibold">
                Bounty ({sym})
                <input className={field} value={bounty} onChange={(e) => setBounty(e.target.value)} />
              </label>
              <label className="block text-[13px] font-semibold">
                Deadline (hours from now)
                <input className={field} value={hours} onChange={(e) => setHours(e.target.value)} />
              </label>
            </div>

            {balance !== undefined && (
              <div className="font-mono text-[12.5px] text-[var(--muted)]">
                Wallet balance: {formatUnits(balance, decimals)} {sym}
              </div>
            )}

            {!isConnected && <Notice tone="warn">Connect your wallet (top right) to post a task.</Notice>}
            {isConnected && chainId !== marketChain.id && <Notice tone="warn">Switch your wallet to {marketChain.name}.</Notice>}
            {tooPoor && <Notice tone="error">Not enough {sym}: you have {formatUnits(balance ?? BigInt(0), decimals)}.</Notice>}
            {error && <Notice tone="error">{error} — you can try again.</Notice>}

            <Btn disabled={!valid || !isConnected || chainId !== marketChain.id || tooPoor || tx.busy} onClick={submit}>
              {tx.busy ? 'Waiting for wallet…' : 'Create & fund task'}
            </Btn>
            <TxSteps steps={tx.steps} />
          </div>
        </Card>

        <Card>
          <div className="border-b border-[var(--line)] px-[18px] py-3.5">
            <h2 className="text-[19px] font-medium">What happens</h2>
          </div>
          <div className="space-y-2.5 p-[18px] text-[13.5px] text-[var(--muted)]">
            <p className="m-0">1. Details are saved and hashed by Team 3C.</p>
            <p className="m-0">2. MetaMask asks you to sign <b className="text-[var(--ink)]">createTask</b> on Team 3A&apos;s TaskManager.</p>
            <p className="m-0">3. MetaMask asks you to <b className="text-[var(--ink)]">approve</b> and <b className="text-[var(--ink)]">deposit</b> the bounty into Escrow.</p>
          </div>
        </Card>
      </div>
    </>
  );
}
