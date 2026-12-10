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
  super_admin: "border-brand/30 bg-brand-soft text-brand",
  admin: "border-border bg-muted text-foreground",
  user: "border-success/30 bg-success/10 text-success",
  guest: "border-border bg-surface-1 text-muted-foreground",
};
export const RANK: Record<string, number> = {
  super_admin: 3,
  admin: 2,
  user: 1,
  guest: 0,
};
export const roleLabel = (r: string) => r.replace("_", " ");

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
