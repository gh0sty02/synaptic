'use client';

import { startTransition, useState } from 'react';
import { useRouter } from 'next/navigation';
import type { ChatSummary } from '@/lib/chats';
import { ServerUserContext, type SessionUser } from '@/lib/session-user';
import { AppSidebar, SidebarProvider } from './app-sidebar';

export function AppShell({
  children,
  user,
  chats,
}: {
  children: React.ReactNode;
  user: SessionUser | null;
  chats: ChatSummary[];
}) {
  const [open, setOpen] = useState(false);
  // Each press gives the new-chat page a new key. The URL alone cannot tell,
  // because a chat started on "/" is renamed without leaving that page.
  const [chatNumber, setChatNumber] = useState(0);
  const router = useRouter();

  function startNewChat() {
    // Together, so the new window never sees the old chat's address.
    startTransition(() => {
      setChatNumber((count) => count + 1);
      router.push('/');
    });
    setOpen(false);
  }

  return (
    <ServerUserContext value={user}>
      <SidebarProvider value={{ open, setOpen, chatNumber, startNewChat }}>
        <div className="flex h-dvh overflow-hidden">
          <AppSidebar initialChats={chats} />
          <div className="flex min-w-0 flex-1 flex-col">{children}</div>
        </div>
      </SidebarProvider>
    </ServerUserContext>
  );
}
