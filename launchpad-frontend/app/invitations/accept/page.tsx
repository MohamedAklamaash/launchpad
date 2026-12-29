'use client';

import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { notFound, useRouter } from 'next/navigation';
import { AlertCircle, CheckCircle2 } from 'lucide-react';
import { AuthShell, AuthSpinner } from '@/app/login/_components/auth-shell';
import { Button } from '@/components/ui/button';
import { buttonVariants } from '@/components/ui/button-variants';
import { ORGS_ENABLED } from '@/lib/orgs-enabled';
import { apiErrorMessage, goToDashboard, organizationApi, switchToOrg } from '@/lib/api/organizations';
import {
  ACCEPT_PATH,
  classifyAcceptFailure,
  emailMismatchFrom,
  type EmailMismatch,
  clearInviteToken,
  readStashedInviteToken,
  stashInviteToken,
  takeTokenFromUrl,
} from '@/lib/invite-token';
import { useAuthStore } from '@/lib/store/auth';
import { loginUrlWithNext } from '@/lib/post-login';
import { setFlash } from '@/lib/flash';
import { ROLE_LABEL } from '@/lib/org-matrix';
import type { OrgRole } from '@/types/organization';

type View =
  | { kind: 'working'; label: string }
  | { kind: 'missing' }
  | { kind: 'invalid' }
  | ({ kind: 'email-mismatch' } & EmailMismatch)
  | { kind: 'already-member'; message: string }
  | { kind: 'unlinked'; message: string }
  | { kind: 'joined-no-switch' }
  | { kind: 'retry'; message: string };

async function flashJoined(organizationId: string, role: string): Promise<void> {
  const roleLabel = ROLE_LABEL[role as OrgRole]?.toLowerCase() ?? role;
  let name: string | undefined;
  try {
    name = (await organizationApi.list()).find((o) => o.id === organizationId)?.name;
  } catch {
    name = undefined;
  }
  setFlash(name ? `You joined ${name} as ${roleLabel}.` : `You joined the organization as ${roleLabel}.`);
}

function mismatchBody(view: EmailMismatch): string {
  const sentTo = `This invitation was sent to ${view.invitedEmailHint}.`;
  if (view.signedInEmailHidden) {
    return `${sentTo} Your GitHub account has no verified email address Launchpad can see. Verify that address in your GitHub email settings, then sign out and sign in again. If it still does not match, contact support.`;
  }
  return `${sentTo} The account you are signed in with has a different verified email. Sign out and sign in with the account that owns that address, or ask the organization to invite the address you use.`;
}

function AcceptInvitation() {
  const router = useRouter();
  const started = useRef(false);
  const heldToken = useRef<string | null>(null);
  const logout = useAuthStore((state) => state.logout);
  const [view, setView] = useState<View>({ kind: 'working', label: 'Checking your invitation…' });

  const accept = async (token: string) => {
    heldToken.current = token;
    setView({ kind: 'working', label: 'Joining the organization…' });
    try {
      const joined = await organizationApi.acceptInvitation(token);
      clearInviteToken(sessionStorage);
      try {
        await switchToOrg(joined.organization_id, true);
      } catch {
        setView({ kind: 'joined-no-switch' });
        return;
      }
      await flashJoined(joined.organization_id, joined.role);
      goToDashboard();
    } catch (err) {
      const response = (err as { response?: { status?: number; data?: { message?: unknown; error?: unknown } } }).response;
      const message = apiErrorMessage(err, '');
      const failure = classifyAcceptFailure(response?.status, message, response?.data);
      if (failure === 'email-mismatch') {
        clearInviteToken(sessionStorage);
        setView({ kind: 'email-mismatch', ...emailMismatchFrom(response?.data)! });
      } else if (failure === 'invalid') {
        clearInviteToken(sessionStorage);
        setView({ kind: 'invalid' });
      } else if (failure === 'already-member') {
        clearInviteToken(sessionStorage);
        setView({ kind: 'already-member', message: message || 'You are already a member of this organization.' });
      } else if (failure === 'unlinked') {
        clearInviteToken(sessionStorage);
        setView({ kind: 'unlinked', message: message || 'Your account could not be linked. Contact support.' });
      } else {
        setView({ kind: 'retry', message: apiErrorMessage(err, 'Could not reach the server. Try again.') });
      }
    }
  };

  useEffect(() => {
    if (started.current) return;
    started.current = true;

    const fromUrl = takeTokenFromUrl(window);
    if (fromUrl) stashInviteToken(sessionStorage, fromUrl);
    const token = fromUrl ?? readStashedInviteToken(sessionStorage);

    if (!token) {
      setView({ kind: 'missing' });
      return;
    }

    if (!localStorage.getItem('access_token')) {
      router.replace(loginUrlWithNext(ACCEPT_PATH));
      return;
    }

    void accept(token);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const switchAccount = async () => {
    const token = heldToken.current;
    await logout();
    if (token) stashInviteToken(sessionStorage, token);
    router.replace(loginUrlWithNext(ACCEPT_PATH));
  };

  const retry = () => {
    const token = readStashedInviteToken(sessionStorage);
    if (token) void accept(token);
    else setView({ kind: 'missing' });
  };

  return (
    <AuthShell>
        {view.kind === 'working' && (
          <div className="space-y-4">
            <AuthSpinner />
            <p className="text-sm text-muted-foreground" role="status">{view.label}</p>
          </div>
        )}

        {view.kind === 'missing' && (
          <Notice title="No invitation found" body="Open the link from your invitation email again. It can only be used from that link.">
            <Link href="/dashboard" className={buttonVariants({ variant: 'outline' })}>Go to dashboard</Link>
          </Notice>
        )}

        {view.kind === 'invalid' && (
          <Notice
            title="This invitation can't be used"
            body="The link has expired, was revoked or already used, or it was sent to a different email address than the one you are signed in with. Ask the organization for a new invitation."
          >
            <Button variant="outline" onClick={switchAccount}>Sign out and use another account</Button>
            <Link href="/dashboard" className={buttonVariants({ variant: 'outline' })}>Go to dashboard</Link>
          </Notice>
        )}

        {view.kind === 'email-mismatch' && (
          <Notice title="This invitation was sent to a different email" body={mismatchBody(view)}>
            <Button variant="outline" onClick={switchAccount}>Sign out and use another account</Button>
            <Link href="/dashboard" className={buttonVariants({ variant: 'outline' })}>Go to dashboard</Link>
          </Notice>
        )}

        {view.kind === 'already-member' && (
          <Notice tone="success" title="Already a member" body={view.message}>
            <Link href="/dashboard" className={buttonVariants()}>Go to dashboard</Link>
          </Notice>
        )}

        {view.kind === 'unlinked' && (
          <Notice title="Your account could not be linked" body={view.message}>
            <Button variant="outline" onClick={switchAccount}>Sign out and use another account</Button>
            <Link href="/dashboard" className={buttonVariants({ variant: 'outline' })}>Go to dashboard</Link>
          </Notice>
        )}

        {view.kind === 'joined-no-switch' && (
          <Notice tone="success" title="You joined the organization" body="Switching into it didn't work. Use the organization switcher in the dashboard header.">
            <Button onClick={goToDashboard}>Go to dashboard</Button>
          </Notice>
        )}

        {view.kind === 'retry' && (
          <Notice title="Something went wrong" body={view.message}>
            <Button onClick={retry}>Try again</Button>
          </Notice>
        )}
    </AuthShell>
  );
}

function Notice({ title, body, tone = 'error', children }: { title: string; body: string; tone?: 'error' | 'success'; children: React.ReactNode }) {
  const Icon = tone === 'success' ? CheckCircle2 : AlertCircle;
  const tile = tone === 'success' ? 'bg-success-soft text-success' : 'bg-destructive-soft text-destructive';
  return (
    <div className="space-y-6" role="alert">
      <div className="space-y-2">
        <span className={`flex size-9 items-center justify-center rounded-md ${tile}`}>
          <Icon className="size-[1.125rem]" aria-hidden="true" />
        </span>
        <h1 className="pt-2 text-2xl font-semibold text-foreground">{title}</h1>
        <p className="text-sm text-muted-foreground">{body}</p>
      </div>
      {children}
    </div>
  );
}

export default function AcceptInvitationPage() {
  if (!ORGS_ENABLED) notFound();
  return <AcceptInvitation />;
}
