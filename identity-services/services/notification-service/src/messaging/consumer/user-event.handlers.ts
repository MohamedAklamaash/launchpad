import { Job, UnrecoverableError } from 'bullmq';
import type { OrgInvitationEmailJob } from '@launchpad/common';
import { getAuthEmail } from '@/templates/auth-email.template';
import {
    getForgotPasswordEmail,
    getGithubOnlyPasswordEmail,
} from '@/templates/forgot-password.template';
import { publicOrigin } from '@/templates/email-origin';
import { getInfraEmail } from '@/templates/infra-email.template';
import { getInfraEmailSubject } from '@/templates/infra-events';
import {
    buildInvitationAcceptUrl,
    getInvitationSubject,
    getInvitationEmail,
} from '@/templates/invitation.template';
import { sendMail } from '@/service/mail.service';
import { notificationService } from '@/service/notification.service';
import { env } from '@/config/env';
import { logger } from '@/utils/logger';

export const handleAuthenticateInvitedUser = async (job: Job): Promise<void> => {
    const { user_id, email, otp, infra_id, source, user_name } = job.data;

    if (!email || !otp) {
        throw new UnrecoverableError(
            `Job ${job.id} (${job.name}): missing required fields email or otp`,
        );
    }

    const authUrl = `${env.GATEWAY_SERVICE_URL}/auth/authenticate-with-otp?email=${encodeURIComponent(email)}&otp=${encodeURIComponent(otp)}`;
    const message = getAuthEmail(authUrl, user_name);

    logger.info({ job_id: job.id, email, user_id }, 'Sending auth email');
    await sendMail(email, 'Authenticate to Launchpad', message.html, message.text);

    logger.info({ job_id: job.id, user_id }, 'DB write: saving notification record');
    await notificationService.save({
        user_id,
        email,
        user_name,
        infra_id,
        source,
    });
    logger.info({ job_id: job.id, user_id }, 'DB write: notification saved');
};

const handleGithubOnlyPassword = async (job: Job): Promise<void> => {
    const { email, user_name } = job.data;
    const message = getGithubOnlyPasswordEmail(
        user_name,
        new URL('/login', publicOrigin(env.DASHBOARD_URL)).toString(),
    );
    logger.info({ job_id: job.id, email }, 'Sending GitHub-only password reset notice');
    await sendMail(
        email,
        'Your Launchpad account signs in with GitHub',
        message.html,
        message.text,
    );
};

export const handleForgotPassword = async (job: Job): Promise<void> => {
    if (job.data.github_only) return handleGithubOnlyPassword(job);
    const { email, otp, user_name } = job.data;

    if (!email || !otp) {
        throw new UnrecoverableError(
            `Job ${job.id} (${job.name}): missing required fields email or otp`,
        );
    }

    const message = getForgotPasswordEmail(otp, user_name);
    logger.info({ job_id: job.id, email }, 'Sending forgot-password email');
    await sendMail(email, 'Reset Your Launchpad Password', message.html, message.text);
};

export const handleInfraNotification = async (job: Job): Promise<void> => {
    const {
        user_id,
        user_name,
        email,
        infra_id,
        infra_name,
        event,
        error,
        database_name,
        manual_step_url,
        app_name,
    } = job.data;

    if (!email || !event) {
        throw new UnrecoverableError(
            `Job ${job.id} (${job.name}): missing required fields email or event`,
        );
    }

    const rendered = getInfraEmail(
        event,
        infra_name,
        user_name,
        error,
        env.DASHBOARD_URL,
        database_name,
        manual_step_url,
        app_name,
    );
    const subject = getInfraEmailSubject(event, infra_name, database_name, app_name);

    logger.info({ job_id: job.id, email, event }, 'Sending infra notification email');
    await sendMail(email, subject, rendered.html, rendered.text);

    await notificationService.save({
        user_id,
        email,
        user_name,
        infra_id,
        source: event,
    });
};

export const handleOrgInvitation = async (job: Job): Promise<void> => {
    const invitation = job.data as Partial<OrgInvitationEmailJob>;
    const acceptUrl =
        invitation.token && env.DASHBOARD_URL
            ? buildInvitationAcceptUrl(env.DASHBOARD_URL, invitation.token)
            : undefined;
    const expiresAt = new Date(invitation.expires_at ?? '');

    if (!invitation.email || !acceptUrl || Number.isNaN(expiresAt.getTime())) {
        throw new UnrecoverableError(
            `Job ${job.id} (${job.name}): missing recipient, token, expiry or a usable DASHBOARD_URL`,
        );
    }

    const rendered = getInvitationEmail({
        organizationName: invitation.organization_name ?? '',
        inviterName: invitation.inviter_name ?? '',
        role: invitation.role ?? '',
        expiresAt,
        acceptUrl,
    });
    logger.info({ job_id: job.id }, 'Sending organization invitation email');
    await sendMail(
        invitation.email,
        getInvitationSubject(invitation.organization_name ?? ''),
        rendered.html,
        rendered.text,
    );
};
