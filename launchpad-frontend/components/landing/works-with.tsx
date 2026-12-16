import { BrandMarkIcon } from '@/components/brand-mark';
import { PreviewChip } from '@/components/provider-mark';
import { INTEGRATION_MARKS, MARKS, PROVIDER_ADAPTERS } from '@/lib/providers';
import { cn } from '@/lib/utils';

/** One row of official marks at one optical size: clouds from the registry, then engines and tools. */
export function WorksWith({ className }: { className?: string }) {
  const engines = ['postgresql', 'mysql', 'redis', 'mongodb'] as const;
  return (
    <ul aria-label="Works with" className={cn('flex flex-wrap items-center gap-x-7 gap-y-3', className)}>
      {PROVIDER_ADAPTERS.map((a) => (
        <li key={a.id} className="flex items-center gap-2 text-sm text-foreground">
          <BrandMarkIcon mark={a.mark} size={22} />
          {a.label}
          {a.previewByDefault && <PreviewChip />}
        </li>
      ))}
      {INTEGRATION_MARKS.filter((m) => m.id !== 'kubernetes').map((m) => (
        <li key={m.id} className="flex items-center gap-2 text-sm text-foreground">
          <BrandMarkIcon mark={MARKS[m.id]} size={22} />
          {m.label}
        </li>
      ))}
      {engines.map((e) => (
        <li key={e} className="flex items-center gap-2 text-sm text-foreground">
          <BrandMarkIcon mark={MARKS[e]} size={22} />
          {MARKS[e].title}
        </li>
      ))}
    </ul>
  );
}
