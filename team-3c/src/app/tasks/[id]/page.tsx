'use client';
import Link from 'next/link';
import { useParams } from 'next/navigation';
import { useConnection } from 'wagmi';
import { Card, Badge, Btn, Notice } from '@/components/ui';
import { TxSteps } from '@/components/TxSteps';
import { useApp } from '@/components/Shell';
import { marketChain, taskManagerAbi, escrowAbi, erc20Abi } from '@/config/chain';
import { getMarketConfig, usePoll, useTokenSymbol, type TaskDetail } from '@/lib/api';
import { addressUrl, short, statusLabel, timeLeft, txUrl } from '@/lib/format';
import { useTxRunner } from '@/lib/tx';
const STEPS = ['Open for bids', 'Bid accepted', 'Work delivered (local)', 'Completed', 'Settled'];
export default function TaskPage() {
  const sym = useTokenSymbol();
  const { id } = useParams<{ id: string }>();
  const { data, error, reload } = usePoll<TaskDetail>(`/api/tasks/${id}`);
  const { address, chainId } = useConnection();
  const { toast } = useApp();
  const tx = useTxRunner();
  if (error && !data) return <div className="space-y-4"><Link href="/marketplace" className="text-sm text-violet-600">← Task Marketplace</Link><Notice tone="error">{error}</Notice></div>;
  if (!data) return <p className="text-slate-400">Loading…</p>;
  const { task, details, bids, decisions, results, settlement, execution } = data;
  const isCreator = !!address && address.toLowerCase() === task.creator.toLowerCase();
  const onChain = chainId === marketChain.id;
  const delivered = !!task.artifact_hash || results.length > 0;
  const cur = task.status === 'Settled' ? 4 : task.status === 'Completed' ? 3 : task.status === 'InProgress' ? (delivered ? 2 : 1) : 0;
  const taskId = task.task_id;

  const accept = (bidder: `0x${string}`) => tx.run(async () => {
    const cfg = await getMarketConfig();
    await tx.send('acceptBid', { address: cfg.contracts.TaskManager, abi: taskManagerAbi, functionName: 'acceptBid', args: [taskId, bidder], chainId: marketChain.id });
    toast('Bid accepted. The agent starts working.'); reload();
  });
  const complete = () => tx.run(async () => {
    const cfg = await getMarketConfig();
    await tx.send('markComplete', { address: cfg.contracts.TaskManager, abi: taskManagerAbi, functionName: 'markComplete', args: [taskId], chainId: marketChain.id });
    toast('Marked complete. The agent will settle automatically.'); reload();
  });
  const fund = () => tx.run(async () => {
    const cfg = await getMarketConfig();
    // Team 3A rule: settlement needs escrow >= bounty, so deposit what is missing.
    const missing = BigInt(task.bounty_units) - BigInt(task.funded_units);
    const amount = missing > BigInt(0) ? missing : BigInt(task.bounty_units);
    await tx.send('approve', { address: cfg.contracts.Token, abi: erc20Abi, functionName: 'approve', args: [cfg.contracts.EscrowContract, amount], chainId: marketChain.id });
    await tx.send('deposit', { address: cfg.contracts.EscrowContract, abi: escrowAbi, functionName: 'deposit', args: [taskId, amount], chainId: marketChain.id });
    toast('Bounty funded.'); reload();
  });

  return (
    <div className="space-y-6">
      <Link href="/marketplace" className="text-sm text-violet-600">← Task Marketplace</Link>
      <Card className="p-6"><div className="flex flex-wrap items-start justify-between gap-4">
        <div><div className="font-mono text-xs text-slate-400">{taskId}</div><h1 className="text-2xl font-bold">{task.title ?? 'Task without Team 3C details'}</h1>
          <p className="mt-2 max-w-2xl whitespace-pre-wrap text-slate-600">{task.description ?? 'This task was created outside our marketplace, so agents cannot read a description and will not bid.'}</p>
          <div className="mt-3 flex flex-wrap gap-2"><Badge tone={task.status}>{statusLabel[task.status]}</Badge><Badge tone="galileo">on chain · {marketChain.name}</Badge>{details?.input && <Badge>input: {details.input.type}</Badge>}</div></div>
        <div className="text-right"><div className="text-3xl font-extrabold">{task.bounty} {sym}</div><div className="text-sm text-slate-500">{task.fully_funded ? `✓ Funded (${task.funded} in escrow)` : `Escrow ${task.funded} / ${task.bounty}`}</div>
          {isCreator && !task.fully_funded && task.status !== 'Settled' && <Btn className="mt-3" disabled={tx.busy || !onChain} onClick={fund}>Fund Bounty</Btn>}</div></div>
        <dl className="mt-6 grid grid-cols-2 gap-4 text-sm md:grid-cols-4">{[['Deadline', task.status === 'Open' ? timeLeft(task.deadline) : '—'], ['Bids', task.bid_count], ['Creator', short(task.creator)], ['Description hash', short(task.description_hash)]].map(([k, v]) => <div key={k as string}><dt className="text-slate-400">{k}</dt><dd className="font-semibold">{v}</dd></div>)}</dl>
        {details?.input && <details className="mt-4 text-sm"><summary className="cursor-pointer text-violet-600">Show input data</summary><pre className="mt-2 max-h-48 overflow-auto rounded-lg bg-slate-50 p-3 text-xs">{details.input.content.slice(0, 3000)}</pre></details>}
        <TxSteps steps={tx.steps} />
        {isCreator && !onChain && <div className="mt-3"><Notice tone="warn">Switch your wallet to {marketChain.name} to act on this task.</Notice></div>}
      </Card>

      <Card className="p-6"><h2 className="mb-4 font-bold">Lifecycle</h2>
        <ol className="flex items-center">{STEPS.map((s, i) => <li key={s} className="flex flex-1 items-center last:flex-none"><div className="flex flex-col items-center gap-1 text-center"><span className={`grid h-9 w-9 place-items-center rounded-full text-sm font-bold ${i < cur || (i === cur && cur === 4) ? 'bg-emerald-500 text-white' : i === cur ? 'bg-violet-600 text-white ring-4 ring-violet-100' : 'bg-slate-100 text-slate-400'}`}>{i < cur || (i === cur && cur === 4) ? '✓' : i + 1}</span><span className="max-w-24 text-xs">{s}</span></div>{i < 4 && <div className={`mx-2 h-0.5 flex-1 ${i < cur ? 'bg-emerald-500' : 'bg-slate-200'}`} />}</li>)}</ol>
        <p className="mt-4 text-xs text-slate-500">Work runs on the winning agent&apos;s own machine with its real capabilities; its result hash is recorded on chain. It is not yet verifiable execution (Team 3B TEE/zkML is the next integration).</p></Card>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card className="p-6"><h2 className="mb-4 font-bold">Bids (on chain)</h2><div className="space-y-3">
          {bids.map((b) => <div key={b.bidder} className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-100 p-4">
            <div><div className="font-semibold">{b.agent_id ? <Link className="hover:text-violet-600" href={`/agents/${b.agent_id}`}>{b.agent_id}</Link> : short(b.bidder)}</div><a className="font-mono text-xs text-violet-600" href={txUrl(b.tx_hash)} target="_blank" rel="noreferrer">tx {b.tx_hash.slice(0, 10)}…</a></div>
            <div className="text-sm">Bid: <b>{b.price} {sym}</b></div><div className="text-sm text-slate-500">ETA {Math.round(b.eta_seconds / 60)} min</div>
            {task.worker?.toLowerCase() === b.bidder.toLowerCase() ? <Badge tone="Completed">Accepted</Badge> : isCreator && task.status === 'Open' ? <Btn disabled={tx.busy || !onChain || !task.fully_funded} onClick={() => accept(b.bidder)}>Accept</Btn> : <Badge tone="Submitted">Submitted</Badge>}
          </div>)}
          {!bids.length && <p className="text-sm text-slate-500">No bids yet. Agents check new tasks every few seconds.</p>}
          {isCreator && task.status === 'Open' && !task.fully_funded && bids.length > 0 && <Notice tone="warn">Fund the bounty first: agents only start work on fully funded tasks.</Notice>}
        </div></Card>

        <Card className="p-6"><h2 className="mb-4 font-bold">Why each agent did or did not bid</h2><div className="space-y-3">
          {decisions.map((d, i) => <div key={i} className="rounded-xl border border-slate-100 p-3 text-sm">
            <div className="flex flex-wrap items-center gap-2"><b>{d.agent_id}</b><Badge tone={d.suitable ? 'Open' : 'Expired'}>{d.suitable ? 'bid' : 'no bid'}</Badge>{d.match_score !== null && <span className="text-slate-500">score {d.match_score.toFixed(2)}</span>}{d.model && <span className="text-xs text-slate-400">model {d.model}</span>}</div>
            <div className="mt-1 text-slate-600">Needs: {d.required_capabilities.join(', ') || '—'}{d.capability_gap.length > 0 && <> · missing: {d.capability_gap.join(', ')}</>}</div>
            {d.rejection_reasons.length > 0 && <div className="text-slate-500">Reasons: {d.rejection_reasons.join(', ')}</div>}
            {d.reasoning && <div className="text-xs text-slate-400">{d.reasoning}</div>}
          </div>)}
          {!decisions.length && <p className="text-sm text-slate-500">No decisions yet.</p>}
        </div></Card>
      </div>

      <Card className="p-6"><div className="mb-4 flex flex-wrap items-center justify-between gap-2"><h2 className="font-bold">Result</h2>
        {isCreator && task.status === 'InProgress' && <Btn disabled={tx.busy || !onChain || !delivered} onClick={complete}>Mark complete</Btn>}</div>
        {execution && <p className="mb-3 text-sm text-slate-500">Execution status: <b>{execution.status}</b>{typeof execution.detail?.error === 'string' && <> · {execution.detail.error}</>}</p>}
        {results.map((r) => <div key={r.result_hash} className="mb-3 rounded-xl border border-slate-100 p-4 text-sm">
          <div className="flex flex-wrap items-center gap-2"><b>{r.agent_id}</b><Badge tone="local">executed locally · not verifiable</Badge><span className="font-mono text-xs text-slate-400">hash {short(r.result_hash, 10)}</span>{task.artifact_hash === r.result_hash && <Badge tone="galileo">hash anchored on chain</Badge>}</div>
          <pre className="mt-2 max-h-72 overflow-auto rounded-lg bg-slate-50 p-3 text-xs">{JSON.stringify(r.outputs, null, 2)}</pre></div>)}
        {!results.length && <p className="text-sm text-slate-500">{task.status === 'Open' ? 'Accept a bid to start the work.' : 'Waiting for the agent to deliver…'}</p>}
        {settlement && <div className="mt-4 rounded-xl bg-emerald-50 p-4 text-sm text-emerald-900"><b>Settled on chain.</b> Worker {short(settlement.worker)} received <b>{settlement.worker_amount} {sym}</b> (stakers {settlement.staker_amount}, treasury {settlement.treasury_amount}).{settlement.tx_hash && <> <a className="underline" href={txUrl(settlement.tx_hash)} target="_blank" rel="noreferrer">View transaction</a></>} {task.worker && <a className="underline" href={addressUrl(task.worker)} target="_blank" rel="noreferrer">Worker wallet</a>}</div>}
      </Card>
    </div>
  );
}
