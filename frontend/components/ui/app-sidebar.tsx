'use client';

import {
  createContext,
  useContext,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';
import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { Plus, Trash2, X } from 'lucide-react';
import {
  groupByAge,
  notifyChatsChanged,
  onChatsChanged,
  type ChatSummary,
} from '@/lib/chats';
import { useSessionUser } from '@/lib/session-user';
import { UserMenu } from './user-menu';
import { cn } from '@/lib/utils';

export function useSidebar() {
  return useContext(SidebarContext);
}

const SidebarContext = createContext({
  open: false,
  setOpen: (() => {}) as (open: boolean) => void,
  chatNumber: 0,
  startNewChat: () => {},
});

export const SidebarProvider = SidebarContext.Provider;

/** Null when the list could not be fetched, so the one on screen is kept. */
async function fetchChats(): Promise<ChatSummary[] | null> {
  const response = await fetch('/api/chats').catch(() => null);
  if (!response?.ok) return null;
  const body: { chats: ChatSummary[] } = await response.json();
  return body.chats;
}

/** Starts from the server's list, then asks again whenever the chats change. */
function useChats(initialChats: ChatSummary[]) {
  const userId = useSessionUser()?.id;
  const [chats, setChats] = useState(initialChats);
  const listedFor = useRef(userId);

  useEffect(() => {
    const refresh = () =>
      void fetchChats().then((list) => list && setChats(list));

    // Signing in or out in this tab makes the server's list someone else's.
    if (listedFor.current !== userId) {
      listedFor.current = userId;
      refresh();
    }
    return onChatsChanged(refresh);
  }, [userId]);

  return chats;
}

/** False on the server and during the first paint. */
function useIsMounted() {
  return useSyncExternalStore(
    () => () => {},
    () => true,
    () => false,
  );
}

function ChatLink({
  chat,
  active,
  onOpen,
  onDelete,
}: {
  chat: ChatSummary;
  active: boolean;
  onOpen: () => void;
  onDelete: () => void;
}) {
  return (
    <div className="group/chat relative">
      <Link
        href={`/chat/${encodeURIComponent(chat.id)}`}
        onClick={onOpen}
        aria-current={active ? 'page' : undefined}
        className={cn(
          'flex w-full items-center rounded-lg py-1.5 pr-8 pl-2 text-[13px] transition-colors duration-150 ease-out',
          active
            ? 'bg-accent pl-4 font-medium text-foreground'
            : 'text-muted-foreground hover:bg-accent/60 hover:text-foreground',
        )}
      >
        {active && (
          <span
            className="absolute top-1/2 left-1.5 size-1.5 -translate-y-1/2 rounded-full bg-primary"
            aria-hidden="true"
          />
        )}
        <span className="truncate">{chat.title}</span>
      </Link>
      <button
        onClick={onDelete}
        aria-label={`Delete chat: ${chat.title}`}
        className="absolute top-1/2 right-1 -translate-y-1/2 rounded-md p-1 text-muted-foreground opacity-0 transition-opacity group-hover/chat:opacity-100 hover:text-destructive focus-visible:opacity-100 max-md:opacity-100"
      >
        <Trash2 className="size-3.5" aria-hidden="true" />
      </button>
    </div>
  );
}

export function AppSidebar({ initialChats }: { initialChats: ChatSummary[] }) {
  const { open, setOpen, startNewChat } = useSidebar();
  const pathname = usePathname();
  const chats = useChats(initialChats);
  // The server does not know the viewer's time zone, so dates are grouped here.
  const groups = useIsMounted()
    ? groupByAge(chats)
    : [{ label: 'Chats', chats }].filter((group) => group.chats.length > 0);

  async function deleteChat(chat: ChatSummary) {
    if (!window.confirm(`Delete "${chat.title}"? This cannot be undone.`)) return;
    const path = encodeURIComponent(chat.id);
    const response = await fetch(`/api/sessions/${path}`, { method: 'DELETE' });
    if (!response.ok) {
      window.alert('The chat could not be deleted. Try again.');
      return;
    }
    notifyChatsChanged();
    if (pathname === `/chat/${path}`) startNewChat();
  }
  return (
    <>
      {/* Mobile backdrop */}
      <div
        onClick={() => setOpen(false)}
        className={cn(
          'fixed inset-0 z-30 bg-black/40 backdrop-blur-[2px] transition-opacity md:hidden',
          open ? 'opacity-100' : 'pointer-events-none opacity-0',
        )}
        aria-hidden="true"
      />

      <aside
        className={cn(
          'z-40 flex w-60 shrink-0 flex-col border-r border-border/60 bg-background transition-transform duration-200 max-md:fixed max-md:inset-y-0 max-md:left-0',
          open ? 'max-md:translate-x-0' : 'max-md:-translate-x-full',
        )}
        aria-label="Chat history"
      >
        <div className="flex h-12 shrink-0 items-center justify-between px-3">
          <span className="text-sm font-semibold tracking-tight text-foreground">
            Synaptic
          </span>
          <button
            onClick={() => setOpen(false)}
            className="rounded-lg p-1.5 text-muted-foreground transition-colors hover:bg-accent hover:text-foreground md:hidden"
            aria-label="Close sidebar"
          >
            <X className="size-4" aria-hidden="true" />
          </button>
        </div>

        <div className="px-2 pb-1">
          <button
            onClick={startNewChat}
            className="flex h-8 w-full items-center gap-2 rounded-lg border border-border bg-transparent px-2.5 text-[13px] font-medium text-foreground transition-colors duration-150 hover:border-ring/50 hover:bg-accent"
          >
            <Plus className="size-3.5 text-muted-foreground" aria-hidden="true" />
            New chat
          </button>
        </div>

        <nav className="flex-1 space-y-4 overflow-y-auto px-2 py-3">
          {chats.length === 0 && (
            <p className="px-2 text-[13px] text-muted-foreground/70">
              Your chats will appear here.
            </p>
          )}
          {groups.map((group) => (
            <div key={group.label}>
              <p className="mb-1 px-2 font-mono text-[11px] font-medium uppercase tracking-wider text-muted-foreground/60">
                {group.label}
              </p>
              <div className="space-y-0.5">
                {group.chats.map((chat) => (
                  <ChatLink
                    key={chat.id}
                    chat={chat}
                    active={pathname === `/chat/${encodeURIComponent(chat.id)}`}
                    onOpen={() => setOpen(false)}
                    onDelete={() => void deleteChat(chat)}
                  />
                ))}
              </div>
            </div>
          ))}
        </nav>

        <div className="shrink-0 border-t border-border/60 p-2">
          <UserMenu />
        </div>
      </aside>
    </>
  );
}
