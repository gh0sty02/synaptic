import { cn } from '@/lib/utils';

export function UserBadge({
  name,
  className,
}: {
  name: string;
  className?: string;
}) {
  const initials = name
    .split(/\s+/)
    .slice(0, 2)
    .map((word) => word[0]?.toUpperCase())
    .join('');

  return (
    <span
      className={cn(
        'flex shrink-0 items-center justify-center rounded-[30%] bg-linear-to-br from-[#da7756] to-[#b85c3a] font-semibold text-white',
        className,
      )}
      aria-hidden="true"
    >
      {initials}
    </span>
  );
}
