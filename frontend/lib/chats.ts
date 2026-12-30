import type { Source } from '@/lib/citations';

export type ChatSummary = { id: string; title: string; updated_at: string };

export type StoredTurn = {
  role: string;
  content: string;
  status: string;
  sources: Source[];
};

const CHANGED = 'synaptic:chats-changed';

/** Tell the sidebar that the saved chats are different now. */
export function notifyChatsChanged() {
  window.dispatchEvent(new Event(CHANGED));
}

export function onChatsChanged(listener: () => void) {
  window.addEventListener(CHANGED, listener);
  return () => window.removeEventListener(CHANGED, listener);
}

const GROUPS = ['Today', 'Yesterday', 'Previous 7 days', 'Older'] as const;

/** Chats arrive newest first, and keep that order inside each group. */
export function groupByAge(chats: ChatSummary[], now = new Date()) {
  const midnight = new Date(now).setHours(0, 0, 0, 0);
  const day = 24 * 60 * 60 * 1000;
  const groupOf = (chat: ChatSummary) => {
    const updated = new Date(chat.updated_at).getTime();
    if (updated >= midnight) return 'Today';
    if (updated >= midnight - day) return 'Yesterday';
    if (updated >= midnight - 7 * day) return 'Previous 7 days';
    return 'Older';
  };
  return GROUPS.map((label) => ({
    label,
    chats: chats.filter((chat) => groupOf(chat) === label),
  })).filter((group) => group.chats.length > 0);
}
