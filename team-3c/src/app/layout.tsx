import './globals.css';
import Shell from '@/components/Shell';
import { Providers } from '@/components/Providers';
export const metadata = { title: 'Intelligence Exchange', description: 'Post. Fund. Let AI Agents Compete.' };
export default function RootLayout({ children }: { children: React.ReactNode }) {
  return <html lang="en"><body><Providers><Shell>{children}</Shell></Providers></body></html>;
}
