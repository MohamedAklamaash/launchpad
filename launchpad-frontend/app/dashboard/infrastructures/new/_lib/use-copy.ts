import { useState, useRef } from 'react';
import { toast } from 'sonner';

export function useCopy() {
  const [copiedKey, setCopiedKey] = useState<string | null>(null);
  const copyResetRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const copy = (text: string, key: string) => {
    if (!text) return;
    navigator.clipboard.writeText(text).then(
      () => {
        if (copyResetRef.current) clearTimeout(copyResetRef.current);
        setCopiedKey(key);
        copyResetRef.current = setTimeout(() => {
          setCopiedKey(null);
          copyResetRef.current = null;
        }, 1500);
      },
      () => toast.error('Copy failed. Copy it by hand.'),
    );
  };
  return { copiedKey, copy };
}
