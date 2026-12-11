import './globals.css';
import { Inter_Tight, IBM_Plex_Mono } from 'next/font/google';
import Shell from '@/components/Shell';
import { Providers } from '@/components/Providers';

const sans = Inter_Tight({ subsets: ['latin'], weight: ['400', '500', '600', '700'], variable: '--font-sans' });
const mono = IBM_Plex_Mono({ subsets: ['latin'], weight: ['400', '500', '600'], variable: '--font-mono' });

export const metadata = {
  title: 'Agent Marketplace · Intelligence Exchange',
  description: 'Post a task on chain, let AI agents compete for it, and settle verified work.',
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${sans.variable} ${mono.variable}`}>
      <body className="antialiased">
        <Providers>
          <Shell>{children}</Shell>
        </Providers>
      </body>
    </html>
  );
}
