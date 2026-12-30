import { forwardToSessions } from '@/lib/backend';

export async function GET(
  request: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;
  return forwardToSessions(request, `/${encodeURIComponent(id)}`, 'GET');
}
