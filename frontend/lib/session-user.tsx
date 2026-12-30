'use client';

import { createContext, useContext } from 'react';
import { useUser } from '@clerk/nextjs';

export type SessionUser = {
  id: string;
  name: string;
  email?: string;
  createdAt: number;
};

export const ServerUserContext = createContext<SessionUser | null>(null);

/** The server's answer for the first paint, then Clerk's once it has loaded. */
export function useSessionUser(): SessionUser | null {
  const serverUser = useContext(ServerUserContext);
  const { isLoaded, user } = useUser();
  if (!isLoaded) return serverUser;
  if (!user) return null;
  const email = user.primaryEmailAddress?.emailAddress;
  return {
    id: user.id,
    name: user.fullName ?? user.username ?? email ?? 'Account',
    email,
    createdAt: user.createdAt?.getTime() ?? 0,
  };
}
