import Link from 'next/link';
import { auth } from '@clerk/nextjs/server';
import { Button } from '@/components/ui/button';

export default async function ChatNotFound() {
  const { userId } = await auth();

  return (
    <div className="flex flex-1 flex-col items-center justify-center gap-4 px-4 pb-16 text-center">
      <h1 className="text-xl font-semibold tracking-tight text-foreground">
        Chat not found
      </h1>
      <p className="max-w-sm text-sm leading-6 text-muted-foreground">
        It may have been deleted, or it belongs to someone else.
        {!userId && ' If it is yours, sign in to open it.'}
      </p>
      <div className="flex gap-2">
        <Button asChild variant="secondary" size="sm">
          <Link href="/">New chat</Link>
        </Button>
        {!userId && (
          <Button asChild size="sm">
            <Link href="/auth">Sign in</Link>
          </Button>
        )}
      </div>
    </div>
  );
}
