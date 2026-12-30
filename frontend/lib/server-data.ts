import { currentUser } from '@clerk/nextjs/server';
import { callBackend } from '@/lib/backend';
import type { ChatSummary, StoredTurn } from '@/lib/chats';
import type { SessionUser } from '@/lib/session-user';

export async function getSessionUser(): Promise<SessionUser | null> {
  const user = await currentUser();
  if (!user) return null;
  const email = user.primaryEmailAddress?.emailAddress;
  return {
    id: user.id,
    name: user.fullName ?? user.username ?? email ?? 'Account',
    email,
    createdAt: user.createdAt,
  };
}

/** The sidebar's list. Empty when the backend is down, so the page still opens. */
export async function getChats(): Promise<ChatSummary[]> {
  const response = await callBackend('/chats').catch(() => null);
  if (!response?.ok) return [];
  const body: { chats: ChatSummary[] } = await response.json();
  return body.chats;
}

/** Null when this caller has no such chat. */
export async function getChatTurns(id: string): Promise<StoredTurn[] | null> {
  const response = await callBackend(`/sessions/${encodeURIComponent(id)}`);
  // 400: a first visit has no guest cookie yet, so it cannot own any chat.
  if (response.status === 404 || response.status === 400) return null;
  if (!response.ok) throw new Error(`Could not load the chat: ${response.status}`);
  const body: { turns: StoredTurn[] } = await response.json();
  return body.turns;
}
