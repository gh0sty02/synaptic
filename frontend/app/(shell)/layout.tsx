import { AppShell } from '@/components/ui/app-shell';
import { getChats, getSessionUser } from '@/lib/server-data';

export default async function ShellLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const [user, chats] = await Promise.all([getSessionUser(), getChats()]);

  return (
    <AppShell user={user} chats={chats}>
      {children}
    </AppShell>
  );
}
