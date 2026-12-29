import Image, { type StaticImageData } from 'next/image';
import { cn } from '@/lib/utils';

/**
 * A real screenshot of the dashboard (docs/UI_STANDARDS.md, "Product screenshots"): captured at 2×
 * from the fixture build, light theme, in a hairline frame. `crop` shows the top of the frame and
 * cuts it at the fold, the way a hero should. Width and height are the CSS size (half the file).
 */
export function ProductFrame({
  src,
  alt,
  width,
  height,
  caption,
  priority = false,
  crop,
  className,
}: {
  src: StaticImageData;
  alt: string;
  width: number;
  height: number;
  caption?: string;
  priority?: boolean;
  /** Visible height in px when cropping at the fold. */
  crop?: number;
  className?: string;
}) {
  return (
    <figure className={cn('min-w-0', className)}>
      <div
        className={cn('overflow-hidden rounded-lg border border-border bg-card shadow-card', crop && 'rounded-b-none border-b-0')}
        style={crop ? { maxHeight: crop } : undefined}
      >
        <Image src={src} alt={alt} width={width} height={height} priority={priority} sizes="(min-width: 1280px) 1152px, 100vw" className="block h-auto w-full" />
      </div>
      {caption && <figcaption className="mt-2.5 text-xs text-muted-foreground">{caption}</figcaption>}
    </figure>
  );
}
