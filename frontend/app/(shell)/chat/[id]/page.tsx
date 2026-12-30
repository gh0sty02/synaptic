import { notFound } from 'next/navigation';
import { ChatContainer } from '@/components/ui/chat-container';
import { getChatTurns } from '@/lib/server-data';

export default async function ChatPage({
  params,
}: {
  params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  const turns = await getChatTurns(id);
  if (!turns) notFound();

  return <ChatContainer key={id} chatId={id} initialTurns={turns} />;
}
