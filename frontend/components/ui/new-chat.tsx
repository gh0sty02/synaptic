'use client';

import { useSidebar } from './app-sidebar';
import { ChatContainer } from './chat-container';

export function NewChat() {
  const { chatNumber } = useSidebar();
  return <ChatContainer key={chatNumber} />;
}
