import { forwardToSessions } from '@/lib/backend';

export async function POST(request: Request) {
  return forwardToSessions(request, '/claim', 'POST');
}
