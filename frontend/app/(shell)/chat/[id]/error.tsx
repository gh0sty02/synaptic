'use client';

import { Button } from '@/components/ui/button';

export default function ChatError({ reset }: { reset: () => void }) {
  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-4 px-4 pb-16 text-center">
      <p className="text-sm leading-6 text-muted-foreground">
        This chat could not be loaded.
      </p>
      <Button size="sm" onClick={reset}>
        Try again
      </Button>
    </div>
  );
}
