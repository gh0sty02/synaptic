import { forwardToSession } from '@/lib/backend';

export async function POST(
  request: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;
  return forwardToSession(request, id, { method: 'POST', suffix: '/claim' });
}
