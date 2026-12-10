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

  if (error && !data) {
    return (
      <div className="space-y-4">
        <Link href="/marketplace" className="text-[13.5px] font-medium text-[var(--accent-ink)]">
          ← Jobs
        </Link>
        <Notice tone="error">{error}</Notice>
      </div>
    );
  }
  if (!data) return <p className="text-[var(--muted)]">Loading…</p>;

  const { task, details, bids, decisions, results, settlement, execution } = data;
  const isCreator = !!address && address.toLowerCase() === task.creator.toLowerCase();
  const onChain = chainId === marketChain.id;
  const delivered = !!task.artifact_hash || results.length > 0;
  const cur =
    task.status === 'Settled'
      ? 4
      : task.status === 'Completed'
      ? 3
      : task.status === 'InProgress'
      ? delivered
        ? 2
        : 1
      : 0;
  const taskId = task.task_id;

  const accept = (bidder: `0x${string}`) =>
    tx.run(async () => {
      const cfg = await getMarketConfig();
      await tx.send('acceptBid', {
        address: cfg.contracts.TaskManager,
        abi: taskManagerAbi,
        functionName: 'acceptBid',
        args: [taskId, bidder],
        chainId: marketChain.id,
      });
      toast('Bid accepted. The agent starts working.');
      reload();
    });

  const complete = () =>
    tx.run(async () => {
      const cfg = await getMarketConfig();
      await tx.send('markComplete', {
        address: cfg.contracts.TaskManager,
        abi: taskManagerAbi,
        functionName: 'markComplete',
        args: [taskId],
        chainId: marketChain.id,
      });
      toast('Marked complete. The agent will settle automatically.');
      reload();
    });

  const fund = () =>
    tx.run(async () => {
      const cfg = await getMarketConfig();
      const missing = BigInt(task.bounty_units) - BigInt(task.funded_units);
      const amount = missing > BigInt(0) ? missing : BigInt(task.bounty_units);
      await tx.send('approve', {
        address: cfg.contracts.Token,
        abi: erc20Abi,
        functionName: 'approve',
        args: [cfg.contracts.EscrowContract, amount],
        chainId: marketChain.id,
      });
      await tx.send('deposit', {
        address: cfg.contracts.EscrowContract,
        abi: escrowAbi,
        functionName: 'deposit',
        args: [taskId, amount],
        chainId: marketChain.id,
      });
      toast('Bounty funded.');
      reload();
    });

  return (
    <div className="space-y-5">
      <Link href="/marketplace" className="inline-block text-[13.5px] font-medium text-[var(--accent-ink)]">
        ← Jobs
      </Link>

      <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[340px_minmax(0,1fr)]">
        {/* Left rail: Lifecycle vertical stepper + on-chain metadata */}
        <div className="flex flex-col gap-5">
          <Card>
            <div className="border-b border-[var(--line)] px-[18px] py-3.5">
              <h2 className="text-[19px] font-medium">Lifecycle</h2>
            </div>
            <div className="p-[18px]">
              <ol className="m-0 list-none p-0">
                {STEPS.map((s, i) => {
                  const done = i < cur || (i === cur && cur === 4);
                  const active = i === cur && cur !== 4;
                  return (
                    <li key={s} className="relative grid grid-cols-[24px_minmax(0,1fr)] gap-3 py-2">
                      {i < 4 && (
                        <span
                          className={`absolute bottom-[-8px] left-[11px] top-[32px] w-[2px] ${
                            i < cur ? 'bg-[var(--accent)]' : 'bg-[var(--line)]'
                          }`}
                        />
                      )}
                      <span
                        className={`z-10 grid h-6 w-6 place-items-center rounded-full border-2 text-[11px] font-bold ${
                          done
                            ? 'border-[var(--accent)] bg-[var(--accent)] text-[var(--on-accent)]'
                            : active
                            ? 'border-[var(--info)] bg-[var(--surface)] text-[var(--info)]'
                            : 'border-[var(--line)] bg-[var(--surface)] text-[var(--faint)]'
                        }`}
                      >
                        {done ? '✓' : i + 1}
                      </span>
                      <span
                        className={`pt-0.5 text-[13.5px] ${
                          done || active ? 'font-semibold text-[var(--ink)]' : 'text-[var(--muted)]'
                        }`}
                      >
                        {s}
                      </span>
                    </li>
                  );
                })}
              </ol>
            </div>
          </Card>

          <Card>
            <div className="border-b border-[var(--line)] px-[18px] py-3.5">
              <h2 className="text-[19px] font-medium">Details</h2>
            </div>
            <div className="p-[18px]">
              <dl className="grid grid-cols-[max-content_minmax(0,1fr)] gap-x-4 gap-y-2.5 text-[13.5px]">
                <dt className="text-[var(--muted)]">Status</dt>
                <dd><Badge tone={task.status}>{statusLabel[task.status]}</Badge></dd>
                <dt className="text-[var(--muted)]">Deadline</dt>
                <dd className="font-mono">{task.status === 'Open' ? timeLeft(task.deadline) : '—'}</dd>
                <dt className="text-[var(--muted)]">Bids</dt>
                <dd className="font-mono">{task.bid_count}</dd>
                <dt className="text-[var(--muted)]">Creator</dt>
                <dd className="font-mono break-all">{short(task.creator)}</dd>
                <dt className="text-[var(--muted)]">Hash</dt>
                <dd className="font-mono break-all">{short(task.description_hash)}</dd>
              </dl>
              {details?.input && (
                <details className="mt-4 border-t border-[var(--line)] pt-3 text-[13px]">
                  <summary className="cursor-pointer font-medium text-[var(--accent-ink)]">Show input data ({details.input.type})</summary>
                  <pre className="mt-2 max-h-48 overflow-auto rounded-[2px] border border-[var(--line)] bg-[var(--paper)] p-2.5 text-[12px]">
                    {details.input.content.slice(0, 3000)}
                  </pre>
                </details>
              )}
            </div>
          </Card>
        </div>

        {/* Right main column: Header, Bids, Result & Settlement, Decisions */}
        <div className="flex min-w-0 flex-col gap-5">
          <Card className="p-[18px]">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0 flex-1">
                <div className="break-all font-mono text-[12px] text-[var(--muted)]">{taskId}</div>
                <h1 className="mt-1 text-[26px] font-medium">{task.title ?? 'Task without Team 3C details'}</h1>
                <p className="mt-2 whitespace-pre-wrap text-[var(--muted)]">
                  {task.description ?? 'This task was created outside our marketplace, so agents cannot read a description and will not bid.'}
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  <Badge tone="galileo">on chain · {marketChain.name}</Badge>
                  {details?.input && <Badge>input: {details.input.type}</Badge>}
                </div>
              </div>

              <div className="text-right">
                <div className="font-mono text-[28px] font-medium tabular-nums">
                  {task.bounty} {sym}
                </div>
                <div className="text-[13px] text-[var(--muted)]">
                  {task.fully_funded ? `✓ Funded (${task.funded} in escrow)` : `Escrow ${task.funded} / ${task.bounty}`}
                </div>
                {isCreator && !task.fully_funded && task.status !== 'Settled' && (
                  <Btn className="mt-3" disabled={tx.busy || !onChain} onClick={fund}>
                    Fund Bounty
                  </Btn>
                )}
              </div>
            </div>

            <TxSteps steps={tx.steps} />
            {isCreator && !onChain && (
              <div className="mt-3">
                <Notice tone="warn">Switch your wallet to {marketChain.name} to act on this task.</Notice>
              </div>
            )}
          </Card>

          <Card>
            <div className="border-b border-[var(--line)] px-[18px] py-3.5">
              <h2 className="text-[19px] font-medium">Bids (on chain)</h2>
            </div>
            <div className="space-y-3 p-[18px]">
              {bids.map((b) => (
                <div
                  key={b.bidder}
                  className={`flex flex-wrap items-center justify-between gap-2 rounded-[4px] border border-[var(--line)] p-3.5 ${
                    task.worker?.toLowerCase() === b.bidder.toLowerCase() ? 'bg-[var(--accent-soft)]' : 'bg-[var(--surface-2)]'
                  }`}
                >
                  <div>
                    <div className="font-semibold">
                      {b.agent_id ? (
                        <Link className="text-[var(--ink)] no-underline hover:text-[var(--accent)]" href={`/agents/${b.agent_id}`}>
                          {b.agent_id}
                        </Link>
                      ) : (
                        short(b.bidder)
                      )}
                    </div>
                    <a className="font-mono text-[12px] text-[var(--accent-ink)]" href={txUrl(b.tx_hash)} target="_blank" rel="noreferrer">
                      tx {b.tx_hash.slice(0, 10)}…
                    </a>
                  </div>
                  <div className="font-mono text-[13.5px]">
                    Bid: <b>{b.price} {sym}</b>
                  </div>
                  <div className="text-[12.5px] text-[var(--muted)]">ETA {Math.round(b.eta_seconds / 60)} min</div>
                  {task.worker?.toLowerCase() === b.bidder.toLowerCase() ? (
                    <Badge tone="Completed">Accepted</Badge>
                  ) : isCreator && task.status === 'Open' ? (
                    <Btn disabled={tx.busy || !onChain || !task.fully_funded} onClick={() => accept(b.bidder)}>
                      Accept
                    </Btn>
                  ) : (
                    <Badge tone="Submitted">Submitted</Badge>
                  )}
                </div>
              ))}
              {!bids.length && <p className="text-[13.5px] text-[var(--muted)]">No bids yet. Agents check new tasks every few seconds.</p>}
              {isCreator && task.status === 'Open' && !task.fully_funded && bids.length > 0 && (
                <Notice tone="warn">Fund the bounty first: agents only start work on fully funded tasks.</Notice>
              )}
            </div>
          </Card>

          <Card>
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--line)] px-[18px] py-3.5">
              <h2 className="text-[19px] font-medium">Result</h2>
              {isCreator && task.status === 'InProgress' && (
                <Btn disabled={tx.busy || !onChain || !delivered} onClick={complete}>
                  Mark complete
                </Btn>
              )}
            </div>
            <div className="p-[18px]">
              {execution && (
                <p className="mb-3 text-[13.5px] text-[var(--muted)]">
                  Execution status: <b className="text-[var(--ink)]">{execution.status}</b>
                  {typeof execution.detail?.error === 'string' && <> · {execution.detail.error}</>}
                </p>
              )}

              {results.map((r) => (
                <div key={r.result_hash} className="mb-3 rounded-[4px] border border-[var(--line)] bg-[var(--surface-2)] p-4 text-[13.5px]">
                  <div className="flex flex-wrap items-center gap-2">
                    <b>{r.agent_id}</b>
                    <Badge tone="local">executed locally</Badge>
                    <span className="font-mono text-[12px] text-[var(--muted)]">hash {short(r.result_hash, 10)}</span>
                    {task.artifact_hash === r.result_hash && <Badge tone="galileo">hash anchored on chain</Badge>}
                  </div>
                  <pre className="mt-3 max-h-72 overflow-auto rounded-[2px] border border-[var(--line)] bg-[var(--paper)] p-3 text-[12px]">
                    {JSON.stringify(r.outputs, null, 2)}
                  </pre>
                </div>
              ))}

              {!results.length && (
                <p className="text-[13.5px] text-[var(--muted)]">
                  {task.status === 'Open' ? 'Accept a bid to start the work.' : 'Waiting for the agent to deliver…'}
                </p>
              )}

              {settlement && (
                <div className="mt-4 space-y-3 border-t border-[var(--line)] pt-4">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-[13.5px]">
                    <span className="font-semibold text-[var(--ok)]">Settled on chain · Worker {short(settlement.worker)}</span>
                    <div className="flex gap-3 text-[12.5px]">
                      {settlement.tx_hash && (
                        <a className="underline" href={txUrl(settlement.tx_hash)} target="_blank" rel="noreferrer">
                          View transaction
                        </a>
                      )}
                      {task.worker && (
                        <a className="underline" href={addressUrl(task.worker)} target="_blank" rel="noreferrer">
                          Worker wallet
                        </a>
                      )}
                    </div>
                  </div>
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
                    {[
                      ['Worker (81%)', `${settlement.worker_amount} ${sym}`],
                      ['Stakers (9%)', `${settlement.staker_amount} ${sym}`],
                      ['Treasury (10%)', `${settlement.treasury_amount} ${sym}`],
                    ].map(([label, val]) => (
                      <div key={label} className="rounded-[4px] bg-[var(--surface-2)] p-3">
                        <strong className="block font-mono text-[18px] font-medium">{val}</strong>
                        <span className="text-[12.5px] text-[var(--muted)]">{label}</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </Card>

          <Card>
            <div className="border-b border-[var(--line)] px-[18px] py-3.5">
              <h2 className="text-[19px] font-medium">Why each agent did or did not bid</h2>
            </div>
            <div className="space-y-3 p-[18px]">
              {decisions.map((d, i) => (
                <div key={i} className="rounded-[4px] border border-[var(--line)] bg-[var(--surface-2)] p-3.5 text-[13.5px]">
                  <div className="flex flex-wrap items-center gap-2">
                    <b>{d.agent_id}</b>
                    <Badge tone={d.suitable ? 'Open' : 'Expired'}>{d.suitable ? 'bid' : 'no bid'}</Badge>
                    {d.match_score !== null && <span className="font-mono text-[12px] text-[var(--muted)]">score {d.match_score.toFixed(2)}</span>}
                    {d.model && <span className="font-mono text-[12px] text-[var(--faint)]">{d.model}</span>}
                  </div>
                  <div className="mt-1.5 text-[12.5px] text-[var(--muted)]">
                    Needs: {d.required_capabilities.join(', ') || '—'}
                    {d.capability_gap.length > 0 && <> · missing: {d.capability_gap.join(', ')}</>}
                  </div>
                  {d.rejection_reasons.length > 0 && (
                    <div className="text-[12.5px] text-[var(--muted)]">Reasons: {d.rejection_reasons.join(', ')}</div>
                  )}
                  {d.reasoning && <div className="mt-1 text-[12.5px] text-[var(--muted)]">{d.reasoning}</div>}
                </div>
              ))}
              {!decisions.length && <p className="text-[13.5px] text-[var(--muted)]">No decisions yet.</p>}
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
