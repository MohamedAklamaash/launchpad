"use client";

import { User as UserIcon } from "lucide-react";

export function Stat({
  icon: Icon,
  label,
  value,
  tint,
}: {
  icon: typeof UserIcon;
  label: string;
  value: number | null;
  tint: string;
}) {
  return (
    <div className="bg-card p-4">
      <Icon className={`mb-2 size-4 ${tint}`} aria-hidden="true" />
      <p className="text-xs text-muted-foreground">{label}</p>
      <p className="mt-0.5 text-lg font-semibold tabular-nums text-foreground">
        {value ?? "Not available"}
      </p>
    </div>
  );
}
