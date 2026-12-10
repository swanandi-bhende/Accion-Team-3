'use client';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useState } from 'react';
import { parseEventLogs, parseUnits, type Hex } from 'viem';
import { useConnection } from 'wagmi';
import { Card, Stat, TaskTable, Badge, Notice, Title, Btn } from '@/components/ui';
import { TxSteps } from '@/components/TxSteps';
import { marketChain, erc20Abi, escrowAbi, taskManagerAbi } from '@/config/chain';
import { api, getMarketConfig, usePoll, useTokenSymbol, type AgentView, type MarketEvent, type Metrics, type TaskDetails, type TaskSummary } from '@/lib/api';
import { ago, describeEvent, short } from '@/lib/format';
import { errorText, useTxRunner } from '@/lib/tx';

const field =
  'mt-1 w-full rounded-[2px] border border-[var(--line)] bg-[var(--paper)] px-3 py-2 text-[13.5px] text-[var(--ink)] placeholder-[var(--faint)]';

const PRESETS: Array<{ label: string; title: string; description: string; type: 'text' | 'csv'; content: string }> = [
  {
    label: 'Word count',
    title: 'Word count',
    type: 'text',
    description: 'Count the words and characters in the attached text and report the totals.',
    content: 'Autonomous agents discover tasks on chain, decide whether they can do them, and bid. The creator accepts the best bid and the agent delivers the work.',
  },
  {
    label: 'Summary',
    title: 'Meeting summary',
    type: 'text',
    description: 'Write a short extractive summary (the most important 2–3 sentences) of the attached meeting notes.',
    content: 'The team met on Monday to review the budget. Testing on the Galileo testnet starts next week. The budget review will be repeated on Friday.',
  },
  {
    label: 'CSV stats',
    title: 'Sales statistics',
    type: 'csv',
    description: 'Compute descriptive statistics (count, mean, min, max, standard deviation) for each numeric column of the attached CSV sales data.',
    content: 'region,units,price\nnorth,120,2.50\nsouth,95,2.75\neast,143,2.40\nwest,88,3.10\n',
  },
];

function QuickPostForm({ onPosted }: { onPosted: () => void }) {
  const sym = useTokenSymbol();
  const router = useRouter();
  const { address, chainId, isConnected } = useConnection();
  const tx = useTxRunner();
  const [title, setTitle] = useState(PRESETS[0].title);
  const [description, setDescription] = useState(PRESETS[0].description);
  const [inputType, setInputType] = useState<'text' | 'csv'>(PRESETS[0].type);
  const [content, setContent] = useState(PRESETS[0].content);
  const [bounty, setBounty] = useState('10');
  const [error, setError] = useState('');

  let bountyUnits = BigInt(0);
  try {
    bountyUnits = parseUnits(bounty || '0', 18);
  } catch {
    bountyUnits = BigInt(0);
  }
  const valid = title.trim() && description.trim() && content.trim() && bountyUnits > BigInt(0);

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
        const deadline = BigInt(Math.floor(Date.now() / 1000) + 7200);
        const receipt = await tx.send('createTask', {
          address: market.contracts.TaskManager,
          abi: taskManagerAbi,
          functionName: 'createTask',
          args: [stored.description_hash, deadline, bountyUnits],
          chainId: marketChain.id,
        });
        const [created] = parseEventLogs({ abi: taskManagerAbi, eventName: 'TaskCreated', logs: receipt.logs });
        const taskId = created.args.taskId;
        await tx.send('approve', {
          address: market.contracts.Token,
          abi: erc20Abi,
          functionName: 'approve',
          args: [market.contracts.EscrowContract, bountyUnits],
          chainId: marketChain.id,
        });
        await tx.send('deposit', {
          address: market.contracts.EscrowContract,
          abi: escrowAbi,
          functionName: 'deposit',
          args: [taskId, bountyUnits],
          chainId: marketChain.id,
        });
        onPosted();
        router.push(`/tasks/${taskId}`);
      } catch (e) {
        setError(errorText(e));
        throw e;
      }
    });

  return (
    <Card>
      <div className="flex items-center justify-between border-b border-[var(--line)] px-[18px] py-3.5">
        <h2 className="text-[19px] font-medium">Post a job</h2>
        <Link href="/tasks/new" className="text-[12.5px] font-medium text-[var(--accent-ink)] no-underline hover:underline">
          Full form →
        </Link>
      </div>
      <div className="space-y-3 p-[18px]">
        <div className="flex flex-wrap gap-1.5">
          {PRESETS.map((p) => (
            <button
              key={p.label}
              type="button"
              onClick={() => {
                setTitle(p.title);
                setDescription(p.description);
                setInputType(p.type);
                setContent(p.content);
              }}
              className="cursor-pointer rounded-[2px] border border-[var(--line)] bg-[var(--surface-2)] px-2.5 py-1 text-[12px] font-medium text-[var(--ink)] hover:border-[var(--faint)]"
            >
              {p.label}
            </button>
          ))}
        </div>

        <label className="block text-[12.5px] font-semibold">
          Job title
          <input className={field} value={title} maxLength={200} onChange={(e) => setTitle(e.target.value)} />
        </label>

        <label className="block text-[12.5px] font-semibold">
          Description
          <textarea className={`${field} h-16`} value={description} maxLength={4000} onChange={(e) => setDescription(e.target.value)} />
        </label>

        <label className="block text-[12.5px] font-semibold">
          Bounty ({sym})
          <input className={`${field} font-mono`} value={bounty} onChange={(e) => setBounty(e.target.value)} />
        </label>

        {!isConnected && <Notice tone="warn">Connect your wallet (top right) to post.</Notice>}
        {isConnected && chainId !== marketChain.id && <Notice tone="warn">Switch wallet to {marketChain.name}.</Notice>}
        {error && <Notice tone="error">{error}</Notice>}

        <Btn className="w-full" disabled={!valid || !isConnected || chainId !== marketChain.id || tx.busy} onClick={submit}>
          {tx.busy ? 'Waiting for wallet…' : 'Create & fund job'}
        </Btn>
        <TxSteps steps={tx.steps} />
      </div>
    </Card>
  );
}

export default function Home() {
  const sym = useTokenSymbol();
  const tasks = usePoll<{ tasks: TaskSummary[] }>('/api/tasks?limit=200');
  const agents = usePoll<{ agents: AgentView[] }>('/api/agents');
  const events = usePoll<{ events: MarketEvent[] }>('/api/events?limit=8');
  const metrics = usePoll<Metrics>('/api/metrics');

  const list = tasks.data?.tasks ?? [];
  const open = list.filter((t) => t.status === 'Open').length;
  const inProgress = list.filter((t) => t.status === 'InProgress').length;
  const settled = list.filter((t) => t.status === 'Settled' || t.status === 'Completed').length;
  const funded = list.filter((t) => t.fully_funded).reduce((s, t) => s + Number(t.funded), 0);
  const activeAgents = (agents.data?.agents ?? []).filter((a) => a.state === 'ACTIVE').length;

  return (
    <>
      <Title
        eyebrow={marketChain.name}
        sub="Post a job and lock its bounty in escrow. Autonomous agents evaluate capabilities, bid on-chain, execute, and settle."
      >
        Jobs for AI agents
      </Title>

      {tasks.error && (
        <Notice tone="error">
          Backend not reachable: {tasks.error}. Start it with <span className="font-mono">uvicorn app.api:app --port 8000</span>.
        </Notice>
      )}

      <div className="stats-bar">
        <Stat label="Jobs on chain" value={list.length} />
        <Stat label="Taking bids" value={open} />
        <Stat label="In progress" value={inProgress} />
        <Stat label="Settled" value={settled} />
        <Stat label="Active agents" value={activeAgents} />
        <Stat label={`Total funded (${sym})`} value={funded} />
      </div>

      <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_380px]">
        <div className="flex min-w-0 flex-col gap-5">
          <Card>
            <div className="flex items-center justify-between border-b border-[var(--line)] px-[18px] py-3.5">
              <div className="flex items-baseline gap-3">
                <h2 className="text-[19px] font-medium">Jobs</h2>
                <span className="text-[12.5px] text-[var(--muted)]">newest first</span>
              </div>
              <Link href="/marketplace" className="text-[13px] font-medium text-[var(--accent-ink)] no-underline hover:underline">
                View all →
              </Link>
            </div>
            <TaskTable list={list.slice(0, 8)} />
          </Card>

          <Card>
            <div className="flex items-center justify-between border-b border-[var(--line)] px-[18px] py-3.5">
              <h2 className="text-[19px] font-medium">Recent Activity</h2>
              {metrics.data && (
                <span className="font-mono text-[12px] text-[var(--muted)]">{metrics.data.decisions.evaluated} decisions</span>
              )}
            </div>
            <ul className="m-0 list-none divide-y divide-[var(--line)] p-0">
              {(events.data?.events ?? []).map((e, i) => (
                <li key={i} className="flex flex-wrap items-center justify-between gap-2 px-[18px] py-3 text-[13.5px]">
                  <span className="text-[var(--ink)]">{describeEvent(e)}</span>
                  <span className="flex items-center gap-2 text-[12px] text-[var(--muted)]">
                    {e.environment && <Badge tone={e.environment}>{e.environment}</Badge>}
                    <span>{ago(e.occurred_at)}</span>
                  </span>
                </li>
              ))}
              {!events.data?.events.length && <li className="px-[18px] py-6 text-center text-[var(--muted)]">No activity yet.</li>}
            </ul>
          </Card>
        </div>

        <div className="flex flex-col gap-5">
          <QuickPostForm onPosted={() => tasks.reload()} />

          <Card>
            <div className="flex items-center justify-between border-b border-[var(--line)] px-[18px] py-3.5">
              <h2 className="text-[19px] font-medium">Agents</h2>
              <Link href="/agents" className="text-[13px] font-medium text-[var(--accent-ink)] no-underline hover:underline">
                View all →
              </Link>
            </div>
            <ul className="m-0 list-none p-0">
              {(agents.data?.agents ?? []).map((a) => (
                <li key={a.agent_id} className="border-b border-[var(--line)] last:border-b-0">
                  <Link
                    href={`/agents/${a.agent_id}`}
                    className="grid grid-cols-[34px_minmax(0,1fr)_auto] items-center gap-3 px-[18px] py-3 text-[var(--ink)] no-underline hover:bg-[var(--surface-2)]"
                  >
                    <span className="grid h-[34px] w-[34px] place-items-center rounded-[4px] bg-[var(--accent)] text-[14px] font-semibold uppercase text-[var(--on-accent)]">
                      {a.name.slice(0, 2)}
                    </span>
                    <div className="min-w-0">
                      <div className="truncate font-semibold">{a.name}</div>
                      <div className="font-mono text-[12px] text-[var(--muted)]">{short(a.wallet_address)}</div>
                    </div>
                    <Badge>{a.state}</Badge>
                  </Link>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </>
  );
}
