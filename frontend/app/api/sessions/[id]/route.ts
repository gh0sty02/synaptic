import { forward } from '@/lib/backend';

export async function DELETE(
  _request: Request,
  { params }: { params: Promise<{ id: string }> },
) {
  const { id } = await params;
  return forward(`/sessions/${encodeURIComponent(id)}`, 'DELETE');
}
