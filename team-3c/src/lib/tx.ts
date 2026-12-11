"use client";
// Send one contract write with MetaMask and wait for it to be mined.
import { useState } from "react";
import { useWriteContract } from "wagmi";
import { waitForTransactionReceipt } from "wagmi/actions";
import type { TransactionReceipt } from "viem";
import { config } from "@/config/wagmi";

type WriteArgs = Parameters<ReturnType<typeof useWriteContract>["writeContractAsync"]>[0];

export type TxStep = { label: string; hash?: string; status: "pending" | "done" | "failed"; error?: string };

export function useTxRunner() {
  const { writeContractAsync } = useWriteContract();
  const [steps, setSteps] = useState<TxStep[]>([]);
  const [busy, setBusy] = useState(false);

  async function send(label: string, args: WriteArgs): Promise<TransactionReceipt> {
    setSteps((s) => [...s, { label, status: "pending" }]);
    try {
      const hash = await writeContractAsync(args);
      setSteps((s) => s.map((x, i) => (i === s.length - 1 ? { ...x, hash } : x)));
      const receipt = await waitForTransactionReceipt(config, { hash });
      if (receipt.status !== "success") throw new Error("Transaction reverted on chain");
      setSteps((s) => s.map((x, i) => (i === s.length - 1 ? { ...x, status: "done" } : x)));
      return receipt;
    } catch (e) {
      const message = errorText(e);
      setSteps((s) => s.map((x, i) => (i === s.length - 1 ? { ...x, status: "failed", error: message } : x)));
      throw e;
    }
  }

  async function run<T>(work: () => Promise<T>): Promise<T | undefined> {
    setBusy(true);
    setSteps([]);
    try { return await work(); } catch { return undefined; } finally { setBusy(false); }
  }

  return { send, run, steps, busy };
}

export function errorText(e: unknown): string {
  if (e && typeof e === "object" && "shortMessage" in e && typeof e.shortMessage === "string") return e.shortMessage;
  if (e instanceof Error) return e.message.split("\n")[0];
  return String(e);
}
