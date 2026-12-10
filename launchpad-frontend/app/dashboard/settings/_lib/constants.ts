export type InviteRole = "admin" | "user" | "guest";
export const ROLE_HINTS: { value: InviteRole; label: string; hint: string }[] = [
  { value: "admin", label: "Admin", hint: "Deploy & manage apps" },
  { value: "user", label: "User", hint: "View only" },
  { value: "guest", label: "Guest", hint: "Limited access" },
];
export const emptyInvite = {
  infra_id: "",
  email: "",
  user_name: "",
  password: "",
  role: "user" as InviteRole,
};

export const ROLE_STYLES: Record<string, string> = {
  super_admin: "border-foreground bg-foreground text-background",
  admin: "border-hairline-strong bg-surface-3 text-foreground",
  user: "border-border bg-surface-1 text-foreground",
  guest: "border-border bg-transparent text-muted-foreground",
};
export const RANK: Record<string, number> = {
  super_admin: 3,
  admin: 2,
  user: 1,
  guest: 0,
};
export const roleLabel = (r: string) => r.replace("_", " ");
export const CHIP = "inline-flex items-center rounded-sm border px-1.5 py-0.5 text-2xs font-medium capitalize";

export type TabKey = "profile" | "organization" | "billing";

export interface Member {
  id: string;
  email: string;
  user_name: string;
  role: string;
  infraRoles: { id: string; name: string; role: string }[];
  infraIds: string[];
  pending: boolean;
}
