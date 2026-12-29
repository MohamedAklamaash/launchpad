"use client";

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { PasswordHint } from "@/components/auth/password-hint";
import { authApi } from "@/lib/api/auth";
import { describeApiError } from "@/lib/api-error";
import { checkPassword } from "@/lib/password-policy";
import { User } from "@/types/auth";

const NO_PASSWORD =
  "This account signs in with GitHub, so it has no password to change. To use an email and password, ask an organization owner to invite you by email.";

export function ChangePassword({ user }: { user: User }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [confirm, setConfirm] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState(false);

  const mismatch = confirm !== "" && confirm !== next;
  const policyOk = checkPassword(next, { email: user.email, name: user.user_name }).every((c) => c.ok);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setDone(false);
    if (next !== confirm) {
      setError("The new password and the confirmation do not match. Type the same password in both fields.");
      return;
    }
    setSaving(true);
    try {
      await authApi.updatePassword(current, next);
      setDone(true);
      setCurrent("");
      setNext("");
      setConfirm("");
    } catch (err: unknown) {
      const info = describeApiError(err, "Could not change the password. Try again.");
      if (info.status === 401 && /current password/i.test(info.message)) {
        setError("The current password is wrong. Re-enter it, or sign out and use Forgot your password on the sign-in page.");
      } else if (info.status === 404) {
        setError(NO_PASSWORD);
      } else {
        setError(info.message);
      }
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="space-y-3" aria-labelledby="change-password-heading">
      <h2 id="change-password-heading" className="font-display text-lg font-semibold text-foreground">
        Change password
      </h2>
      <form onSubmit={submit} className="panel space-y-4 rounded-lg p-5" noValidate>
        <div className="space-y-1.5">
          <Label htmlFor="current-password">Current password</Label>
          <Input id="current-password" type="password" autoComplete="current-password" required
            value={current} onChange={(e) => setCurrent(e.target.value)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="new-password">New password</Label>
          <Input id="new-password" type="password" autoComplete="new-password" required
            value={next} onChange={(e) => setNext(e.target.value)} />
          <PasswordHint password={next} email={user.email} name={user.user_name} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="confirm-password">Confirm new password</Label>
          <Input id="confirm-password" type="password" autoComplete="new-password" required
            value={confirm} onChange={(e) => setConfirm(e.target.value)} aria-invalid={mismatch} />
          {mismatch && <p className="text-xs text-destructive">The two passwords do not match.</p>}
        </div>
        {error && (
          <p role="alert" className="rounded-md border border-destructive/30 bg-destructive/5 px-3 py-2 text-xs text-foreground">
            {error}
          </p>
        )}
        {done && (
          <p role="status" className="rounded-md border border-border bg-surface-2 px-3 py-2 text-xs text-foreground">
            Password changed. You were signed out everywhere else, and this browser stays signed in.
          </p>
        )}
        <Button type="submit" disabled={saving || !current || !policyOk || mismatch || !confirm}>
          {saving ? "Saving…" : "Change password"}
        </Button>
      </form>
    </section>
  );
}
