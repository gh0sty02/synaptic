import { auth } from '@clerk/nextjs/server';
import { cookies, headers } from 'next/headers';
import { GUEST_COOKIE } from '@/lib/guest';

export const BACKEND_URL = process.env.FASTAPI_URL ?? 'http://localhost:8000';

/** What FastAPI needs to know about the browser behind the current request. */
export async function backendHeaders(): Promise<Record<string, string>> {
  const incoming = await headers();
  const outgoing: Record<string, string> = {
    // Proves to FastAPI that this is our server, so it can believe X-Client-IP.
    'X-Internal-Key': process.env.INTERNAL_API_KEY ?? '',
  };

  // Set by the proxy in front of Next.js. The guest question limit counts by it.
  const clientAddress =
    incoming.get('x-forwarded-for')?.split(',')[0].trim() ||
    incoming.get('x-real-ip');
  if (clientAddress) outgoing['X-Client-IP'] = clientAddress;

  const guestId = (await cookies()).get(GUEST_COOKIE)?.value;
  if (guestId) outgoing['X-Guest-Id'] = guestId;

  const { getToken } = await auth();
  const token = await getToken();
  if (token) outgoing.Authorization = `Bearer ${token}`;

  return outgoing;
}

export async function callBackend(
  path: string,
  method: 'GET' | 'DELETE' = 'GET',
): Promise<Response> {
  return fetch(`${BACKEND_URL}${path}`, {
    method,
    headers: await backendHeaders(),
    cache: 'no-store',
  });
}

/** Pass FastAPI's status and body back to the browser. */
export async function forward(
  path: string,
  method: 'GET' | 'DELETE' = 'GET',
): Promise<Response> {
  const upstream = await callBackend(path, method);
  if (upstream.status === 204) return new Response(null, { status: 204 });
  return new Response(await upstream.text(), {
    status: upstream.status,
    headers: { 'Content-Type': 'application/json' },
  });
}
