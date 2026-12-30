import { auth } from '@clerk/nextjs/server';
import { cookies } from 'next/headers';
import { GUEST_COOKIE } from '@/lib/guest';

export const BACKEND_URL = process.env.FASTAPI_URL ?? 'http://localhost:8000';

/** What FastAPI needs to know about the browser that made this request. */
export async function backendHeaders(
  request: Request,
): Promise<Record<string, string>> {
  const headers: Record<string, string> = {
    // Proves to FastAPI that this is our server, so it can believe X-Client-IP.
    'X-Internal-Key': process.env.INTERNAL_API_KEY ?? '',
  };

  // Set by the proxy in front of Next.js. The guest question limit counts by it.
  const clientAddress =
    request.headers.get('x-forwarded-for')?.split(',')[0].trim() ||
    request.headers.get('x-real-ip');
  if (clientAddress) headers['X-Client-IP'] = clientAddress;

  const guestId = (await cookies()).get(GUEST_COOKIE)?.value;
  if (guestId) headers['X-Guest-Id'] = guestId;

  const { getToken } = await auth();
  const token = await getToken();
  if (token) headers.Authorization = `Bearer ${token}`;

  return headers;
}

/** Call a session endpoint and pass FastAPI's status and body back to the browser. */
export async function forwardToSessions(
  request: Request,
  path: string,
  method: 'GET' | 'POST',
): Promise<Response> {
  const upstream = await fetch(`${BACKEND_URL}/sessions${path}`, {
    method,
    headers: await backendHeaders(request),
    cache: 'no-store',
  });
  if (upstream.status === 204) return new Response(null, { status: 204 });
  return new Response(await upstream.text(), {
    status: upstream.status,
    headers: { 'Content-Type': 'application/json' },
  });
}
