"""Team 3C's connection to Team 3A's real contracts (0G Galileo testnet).

- settings.py : network settings (RPC URL, chain ID, addresses, decimals)
- client.py   : TeamAChainClient - read state, send signed transactions,
                read events in chunks, turn reverts into readable errors
- errors.py   : typed chain errors

Team 3A owns the contracts. Team 3C only calls their public functions.
"""
