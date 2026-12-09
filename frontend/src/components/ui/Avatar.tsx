export function Avatar({ name, size = 'md' }: { name: string; size?: 'sm' | 'md' | 'lg' }) {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  const initials =
    parts.length >= 2
      ? `${parts[0][0]}${parts[1][0]}`.toUpperCase()
      : (parts[0]?.slice(0, 2) || 'VK').toUpperCase();

  const sizeClass =
    size === 'sm'
      ? 'h-8 w-8 text-xs'
      : size === 'lg'
        ? 'h-12 w-12 text-base'
        : 'h-10 w-10 text-sm';

  return (
    <div
      className={`flex shrink-0 items-center justify-center rounded-full bg-[#D1FAE5] font-semibold text-[#064E3B] ${sizeClass}`}
      aria-hidden="true"
    >
      {initials}
    </div>
  );
}
