import { Skeleton } from '@/components/ui/skeleton';

export function InfrastructureLoadingSkeleton() {
  return (
    <div className="space-y-6" role="status" aria-busy="true" aria-label="Loading infrastructure">
      <Skeleton className="h-4 w-16" />
      <div className="flex items-start justify-between">
        <div className="space-y-2.5">
          <Skeleton className="h-6 w-56" />
          <Skeleton className="h-4 w-72 max-w-full" />
        </div>
        <Skeleton className="h-8 w-28" />
      </div>
      <Skeleton className="h-20 w-full" />
      <Skeleton className="h-40 w-full" />
    </div>
    );
}
