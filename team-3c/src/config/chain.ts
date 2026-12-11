// Chain + contract ABIs for Team 3A's contracts (0G Galileo testnet).
// Addresses are NOT hard-coded: the UI reads them from the backend
// (GET /api/config), which reads Team 3A's pinned galileo.json. That way the
// same UI also works against a local Hardhat deployment (fallback).
import { defineChain } from "viem";

const chainId = Number(process.env.NEXT_PUBLIC_CHAIN_ID ?? 16602);
const rpcUrl = process.env.NEXT_PUBLIC_RPC_URL ?? "https://evmrpc-testnet.0g.ai";
export const EXPLORER_URL = process.env.NEXT_PUBLIC_EXPLORER_URL ?? "https://chainscan-galileo.0g.ai";

export const marketChain = defineChain({
  id: chainId,
  name: chainId === 16602 ? "0G Galileo Testnet" : `Local chain ${chainId}`,
  nativeCurrency: { name: "0G", symbol: "0G", decimals: 18 },
  rpcUrls: { default: { http: [rpcUrl] } },
  blockExplorers: { default: { name: "Chainscan", url: EXPLORER_URL } },
  testnet: true,
});

// Only the functions/events the UI uses (copied from Team 3A's exports/*.abi.json).
export const taskManagerAbi = [
  { type: "function", name: "createTask", stateMutability: "nonpayable",
    inputs: [{ name: "descriptionHash", type: "bytes32" }, { name: "deadline", type: "uint256" }, { name: "bountyAmount", type: "uint256" }],
    outputs: [{ name: "taskId", type: "bytes32" }] },
  { type: "function", name: "acceptBid", stateMutability: "nonpayable",
    inputs: [{ name: "taskId", type: "bytes32" }, { name: "bidder", type: "address" }], outputs: [] },
  { type: "function", name: "markComplete", stateMutability: "nonpayable",
    inputs: [{ name: "taskId", type: "bytes32" }], outputs: [] },
  { type: "event", name: "TaskCreated", anonymous: false,
    inputs: [{ name: "taskId", type: "bytes32", indexed: true }, { name: "creator", type: "address", indexed: true },
      { name: "descriptionHash", type: "bytes32", indexed: false }, { name: "deadline", type: "uint256", indexed: false },
      { name: "bountyAmount", type: "uint256", indexed: false }] },
] as const;

export const escrowAbi = [
  { type: "function", name: "deposit", stateMutability: "nonpayable",
    inputs: [{ name: "taskId", type: "bytes32" }, { name: "amount", type: "uint256" }], outputs: [] },
] as const;

export const erc20Abi = [
  { type: "function", name: "approve", stateMutability: "nonpayable",
    inputs: [{ name: "spender", type: "address" }, { name: "amount", type: "uint256" }], outputs: [{ name: "", type: "bool" }] },
  { type: "function", name: "balanceOf", stateMutability: "view",
    inputs: [{ name: "account", type: "address" }], outputs: [{ name: "", type: "uint256" }] },
] as const;
