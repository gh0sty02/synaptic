'use client';

import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react';
import { useAuth } from '@clerk/nextjs';

const STORAGE_KEY = 'synaptic-session-id';

export type StoredTurn = { role: string; content: string };

type Restored = { forbidden: boolean; turns: StoredTurn[] };

async function restore(id: string, signedIn: boolean): Promise<Restored> {
  const path = `/api/sessions/${encodeURIComponent(id)}`;
  if (signedIn) {
    // Moves a chat started as a guest to the account that just signed in.
    const claim = await fetch(`${path}/claim`, { method: 'POST' });
    if (claim.status === 403) return { forbidden: true, turns: [] };
  }
  const response = await fetch(path);
  if (response.status === 403) return { forbidden: true, turns: [] };
  if (!response.ok) return { forbidden: false, turns: [] };
  const body: { turns: StoredTurn[] } = await response.json();
  return { forbidden: false, turns: body.turns };
}

/**
 * Keeps the chat's session ID in the tab, so it survives the sign-in redirect.
 * `onRestore` receives the saved turns, or an empty list when the old chat
 * belongs to someone else (for example after signing out) and must be cleared.
 */
export function useChatSession(onRestore: (turns: StoredTurn[]) => void) {
  const { isLoaded, userId } = useAuth();
  const identity = isLoaded ? (userId ?? 'guest') : null;
  const sessionId = useRef('');
  const [restoredFor, setRestoredFor] = useState<string | null>(null);

  const newSession = useCallback(() => {
    sessionId.current = crypto.randomUUID();
    sessionStorage.setItem(STORAGE_KEY, sessionId.current);
  }, []);

  const deliver = useEffectEvent(onRestore);

  useEffect(() => {
    if (identity === null) return;
    let cancelled = false;

    async function load(current: string) {
      const stored = sessionStorage.getItem(STORAGE_KEY);
      if (!stored) {
        newSession();
      } else {
        sessionId.current = stored;
        // If the backend is down, keep the ID and let the next question report it.
        const restored = await restore(stored, current !== 'guest').catch(
          () => null,
        );
        if (cancelled) return;
        if (restored?.forbidden) {
          newSession();
          deliver([]);
        } else if (restored?.turns.length) {
          deliver(restored.turns);
        }
      }
      setRestoredFor(current);
    }

    void load(identity);
    return () => {
      cancelled = true;
    };
  }, [identity, newSession]);

  return {
    sessionId,
    newSession,
    isSignedIn: Boolean(userId),
    /** False until the saved chat has been checked. Do not send before that. */
    isReady: identity !== null && restoredFor === identity,
  };
}
