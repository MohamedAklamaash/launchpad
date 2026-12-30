import { GitBranch } from 'lucide-react';
import { BrandMarkIcon } from '@/components/brand-mark';
import { SOURCE_MARKS } from '@/lib/source-marks';

/**
 * The official mark for a source or sign-in provider id. Hidden from the accessibility tree unless
 * `label` is given, because the provider's name is printed beside it almost everywhere. An id with
 * no mark in the registry gets a neutral branch icon, so a new provider needs data, not a component.
 */
export function SourceMark({ id, size = 16, label, className }: { id: string; size?: number; label?: string; className?: string }) {
  const mark = SOURCE_MARKS[id];
  if (!mark) {
    return <GitBranch width={size} height={size} aria-hidden={label ? undefined : true} aria-label={label} role={label ? 'img' : undefined} className={className ?? 'shrink-0 text-muted-foreground'} />;
  }
  return <BrandMarkIcon mark={mark} size={size} label={label} className={className} />;
}
