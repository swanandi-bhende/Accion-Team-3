# Team 3A contract files (pinned copy)

Copied unchanged from Team 3A's code, branch `team3a`, commit
`06c314b` ("Deliver Team 3a Blockchain and Smart Contracts subsystem"),
release tag `v0.1.0`, of the combined repo `swanandi-bhende/Accion-Team-3`:

| File | Source in Team 3A repo |
|---|---|
| `TaskManager.abi.json` | `team-3a/exports/TaskManager.abi.json` |
| `EscrowContract.abi.json` | `team-3a/exports/EscrowContract.abi.json` |
| `SettlementContract.abi.json` | `team-3a/exports/SettlementContract.abi.json` |
| `StakingContract.abi.json` | `team-3a/exports/StakingContract.abi.json` |
| `IdentityContract.abi.json` | `team-3a/exports/IdentityContract.abi.json` |
| `galileo.json` | `team-3a/deployments/galileo.json` (addresses, chain ID 16602, start block, token decimals) |

`ERC20.min.abi.json` is the standard ERC-20 subset (approve, allowance,
balanceOf, transfer, decimals, symbol) used for the TEST bounty token. Team 3A
does not export a token ABI; these function signatures are the ERC-20 standard
that their `TestERC20` (OpenZeppelin ERC20) implements.

Rule from Team 3A's HANDOFF.md: if anything disagrees, `galileo.json` wins.
Do NOT edit these files by hand. If Team 3A releases a new version, copy the
new files and update this README with the new commit/tag.
