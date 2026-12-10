'use client';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { createContext, useContext, useState } from 'react';
import { useConnect, useConnection, useConnectors, useDisconnect, useSwitchChain } from 'wagmi';
import { marketChain } from '@/config/chain';
import { short } from '@/lib/format';
import { CloseIcon, MenuIcon, SearchIcon } from '@/components/Icons';

const Ctx = createContext({ toast: (_m: string) => {} });
export const useApp = () => useContext(Ctx);

const nav = [
  { href: '/', label: 'Home' },
  { href: '/marketplace', label: 'Jobs' },
  { href: '/my-tasks', label: 'My Tasks' },
  { href: '/agents', label: 'Agents' },
  { href: '/wallet', label: 'Wallet' },
  { href: '/analytics', label: 'Analytics' },
  { href: '/settings', label: 'Settings' },
];

function WalletButton() {
  const { address, chainId, isConnected } = useConnection();
  const connectors = useConnectors();
  const { connect, isPending } = useConnect();
  const { disconnect } = useDisconnect();
  const { switchChain } = useSwitchChain();

  if (!isConnected) {
    return (
      <button
        disabled={isPending || !connectors.length}
        onClick={() => connect({ connector: connectors[0] })}
        className="inline-flex cursor-pointer items-center justify-center rounded-[2px] border border-[var(--accent)] bg-[var(--accent)] px-3.5 py-2 text-[12.5px] font-medium uppercase tracking-[0.03em] text-[var(--on-accent)] transition hover:border-[var(--accent-ink)] hover:bg-[var(--accent-ink)] disabled:cursor-not-allowed disabled:opacity-55"
      >
        {connectors.length ? 'Connect Wallet' : 'Install MetaMask'}
      </button>
    );
  }
  if (chainId !== marketChain.id) {
    return (
      <button
        onClick={() => switchChain({ chainId: marketChain.id })}
        className="inline-flex cursor-pointer items-center justify-center rounded-[2px] border border-[var(--alert)] bg-[var(--alert-soft)] px-3.5 py-2 text-[12.5px] font-medium uppercase tracking-[0.03em] text-[var(--alert)]"
      >
        Switch to {marketChain.name}
      </button>
    );
  }
  return (
    <div className="flex items-center gap-2.5 rounded-[2px] border border-[var(--line)] bg-[var(--surface)] py-1 pl-3 pr-1 text-[13px]">
      <span className="h-2 w-2 rounded-full bg-[var(--ok)]" />
      <span className="font-mono text-[var(--ink)]">{short(address, 6)}</span>
      <button
        onClick={() => disconnect()}
        className="cursor-pointer rounded-[2px] border border-[var(--line)] bg-[var(--surface-2)] px-2 py-1 text-[11px] font-medium uppercase tracking-[0.04em] text-[var(--muted)] hover:text-[var(--ink)]"
      >
        Disconnect
      </button>
    </div>
  );
}

export default function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const router = useRouter();
  const [msg, setMsg] = useState('');
  const [q, setQ] = useState('');
  const [menuOpen, setMenuOpen] = useState(false);

  const toast = (m: string) => {
    setMsg(m);
    setTimeout(() => setMsg(''), 3000);
  };

  return (
    <Ctx.Provider value={{ toast }}>
      <div className="min-h-screen bg-[var(--paper)] text-[var(--ink)]">
        <header
          className="sticky top-0 z-30 border-b border-[var(--line)] backdrop-blur-[10px]"
          style={{ background: 'color-mix(in srgb, var(--paper) 90%, transparent)' }}
        >
          <div className="mx-auto flex max-w-[1320px] items-center gap-4 px-5 py-3">
            <Link
              href="/"
              className="flex shrink-0 items-center gap-2.5 text-[18px] font-medium leading-none tracking-[-0.02em] text-[var(--ink)] no-underline"
            >
              <span className="brand-mark" aria-hidden="true" />
              <span>Agent Marketplace</span>
            </Link>

            <nav className="ml-4 hidden items-center gap-5 text-[14px] lg:flex" aria-label="Main">
              {nav.map(({ href, label }) => {
                const active = href === '/' ? path === '/' : path.startsWith(href);
                return (
                  <Link
                    key={href}
                    href={href}
                    className={`whitespace-nowrap no-underline transition ${
                      active ? 'font-semibold text-[var(--accent)]' : 'text-[var(--ink)] hover:text-[var(--accent)]'
                    }`}
                  >
                    {label}
                  </Link>
                );
              })}
            </nav>

            <div className="ml-auto flex shrink-0 items-center gap-2.5">
              <div className="relative hidden w-44 xl:block">
                <SearchIcon className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-[var(--muted)]" />
                <input
                  value={q}
                  onChange={(e) => setQ(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && router.push(`/marketplace?q=${encodeURIComponent(q)}`)}
                  placeholder="Search tasks..."
                  className="w-full rounded-[2px] border border-[var(--line)] bg-[var(--surface)] py-1.5 pl-8 pr-2.5 text-[13px] text-[var(--ink)] placeholder-[var(--faint)]"
                />
              </div>
              <span className="pill pill-ok hidden sm:inline-flex">{marketChain.name}</span>
              <WalletButton />
              <button
                onClick={() => setMenuOpen((v) => !v)}
                className="rounded-[2px] border border-[var(--line)] bg-[var(--surface)] p-2 text-[var(--ink)] lg:hidden"
                aria-label="Toggle menu"
              >
                {menuOpen ? <CloseIcon className="h-4 w-4" /> : <MenuIcon className="h-4 w-4" />}
              </button>
            </div>
          </div>

          {menuOpen && (
            <nav className="border-t border-[var(--line)] bg-[var(--surface)] px-5 py-3 lg:hidden" aria-label="Mobile">
              <div className="flex flex-wrap gap-3 text-[14px]">
                {nav.map(({ href, label }) => {
                  const active = href === '/' ? path === '/' : path.startsWith(href);
                  return (
                    <Link
                      key={href}
                      href={href}
                      onClick={() => setMenuOpen(false)}
                      className={`rounded-[2px] px-2.5 py-1 no-underline ${
                        active ? 'bg-[var(--accent-soft)] font-semibold text-[var(--accent-ink)]' : 'text-[var(--ink)]'
                      }`}
                    >
                      {label}
                    </Link>
                  );
                })}
              </div>
            </nav>
          )}
        </header>

        <main className="mx-auto flex max-w-[1320px] flex-col gap-5 px-5 pb-16 pt-6">{children}</main>

        {msg && (
          <div className="fixed bottom-6 right-6 z-50 rounded-[4px] border border-[var(--line)] bg-[var(--ink)] px-4 py-3 text-[13.5px] font-medium text-[var(--surface)] shadow-lg">
            {msg}
          </div>
        )}
      </div>
    </Ctx.Provider>
  );
}
