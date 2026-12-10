"use client";

import { Trash2, Users } from "lucide-react";
import Image from "next/image";
import { ROLE_STYLES, roleLabel } from "../_lib/constants";

export function MemberRow({
  name,
  email,
  role,
  profileUrl,
  tag,
  infraRoles,
  pending,
  onRemove,
}: {
  name: string;
  email: string;
  role: string;
  profileUrl?: string;
  tag?: string;
  infraRoles?: { id: string; name: string; role: string }[];
  pending?: boolean;
  onRemove?: () => void;
}) {
  return (
    <div className="flex items-center gap-3 px-5 py-3.5">
      <span className="flex size-9 shrink-0 items-center justify-center overflow-hidden rounded-full border border-border bg-surface-2">
        {profileUrl ? (
          <Image
            src={profileUrl}
            alt=""
            width={36}
            height={36}
            className="w-9 h-9 object-cover"
          />
        ) : (
          <Users className="size-4 text-muted-foreground" />
        )}
      </span>
      <div className="min-w-0">
        <p className="text-sm font-medium text-foreground truncate">{name}</p>
        <p className="text-xs text-muted-foreground truncate">{email}</p>
      </div>
      <div className="ml-auto flex items-center gap-3 shrink-0">
        {tag && (
          <span className="hidden max-w-[140px] truncate text-xs text-muted-foreground sm:inline">
            {tag}
          </span>
        )}
        <span
          className={`flex items-center gap-1.5 text-xs font-medium ${pending ? "text-warning" : "text-success"}`}
        >
          <span
            className={`w-1.5 h-1.5 rounded-full ${pending ? "bg-warning" : "bg-success"}`}
          />
          {pending ? "Pending" : "Active"}
        </span>
        {infraRoles ? (
          <div className="flex flex-wrap justify-end gap-1.5 max-w-[200px] sm:max-w-[300px]">
            {infraRoles.map((ir) => (
              <span
                key={ir.id}
                className={`flex items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs ${ROLE_STYLES[ir.role] ?? ROLE_STYLES.guest}`}
              >
                <span className="max-w-[90px] truncate text-muted-foreground">
                  {ir.name}
                </span>
                <span className="opacity-40">·</span>
                <span className="capitalize">
                  {roleLabel(ir.role)}
                </span>
              </span>
            ))}
          </div>
        ) : (
          <span
            className={`text-xs px-2 py-0.5 rounded-md border ${ROLE_STYLES[role] ?? ROLE_STYLES.guest}`}
          >
            {roleLabel(role)}
          </span>
        )}
        {onRemove && (
          <button
            onClick={onRemove}
            aria-label={`Remove ${name} from organization`}
            className="rounded-sm text-muted-foreground transition-colors hover:text-destructive focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring/60"
          >
            <Trash2 className="size-3.5" />
          </button>
        )}
      </div>
    </div>
  );
}
