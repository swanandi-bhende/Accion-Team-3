import { http, createConfig } from "wagmi";
import { injected } from "wagmi/connectors";
import { marketChain } from "./chain";

// injected() = the browser wallet extension (MetaMask).
export const config = createConfig({
  chains: [marketChain],
  connectors: [injected()],
  transports: { [marketChain.id]: http() },
  ssr: true,
});

declare module "wagmi" {
  interface Register {
    config: typeof config;
  }
}
