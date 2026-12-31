import type { BrandMark } from '@/lib/providers/marks';
import { cn } from '@/lib/utils';

export function BrandMarkIcon({
  mark,
  size = 20,
  label,
  className,
}: {
  mark: BrandMark;
  size?: number;
  label?: string;
  className?: string;
}) {
  const labelled = Boolean(label);
  return (
    <svg
      width={size}
      height={size}
      viewBox={mark.viewBox}
      preserveAspectRatio="xMidYMid meet"
      role={labelled ? 'img' : undefined}
      aria-label={labelled ? label : undefined}
      aria-hidden={labelled ? undefined : true}
      focusable="false"
      className={cn('shrink-0', mark.ink, className)}
    >
      {mark.gradients && (
        <defs>
          {mark.gradients.map((g) => (
            <linearGradient
              key={g.id}
              id={g.id}
              gradientUnits="userSpaceOnUse"
              x1={g.x1}
              y1={g.y1}
              x2={g.x2}
              y2={g.y2}
              gradientTransform={g.transform}
            >
              {g.stops.map((s, i) => (
                <stop key={i} offset={s.offset} stopColor={s.color} stopOpacity={s.opacity} />
              ))}
            </linearGradient>
          ))}
        </defs>
      )}
      {mark.paths.map((p, i) => (
        <path key={i} d={p.d} fill={p.fill} fillRule={p.fillRule} />
      ))}
    </svg>
  );
}
