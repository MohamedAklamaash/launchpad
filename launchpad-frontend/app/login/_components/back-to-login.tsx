import { ArrowLeft } from 'lucide-react';

export function BackToLogin({ onClick }: { onClick: () => void }) {
  return (
    <button type="button" onClick={onClick}
      className="inline-flex w-full items-center justify-center gap-1.5 rounded-md py-1 text-xs text-muted-foreground transition-colors hover:text-foreground">
      <ArrowLeft className="size-3.5" /> Back to sign in
    </button>
  );
}
