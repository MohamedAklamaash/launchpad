import { Worker, Job } from 'bullmq';
import {
    AUTHENTICATE_INVITED_USER_EVENT,
    NOTIFICATION_EVENT_QUEUE,
    FORGOT_PASSWORD_EVENT,
    SIGNUP_EXISTING_ACCOUNT_EVENT,
    SIGNUP_VERIFICATION_EVENT,
    INFRA_NOTIFICATION_EVENT,
    ORG_INVITATION_EMAIL_EVENT,
} from '@launchpad/common';
import {
    handleAuthenticateInvitedUser,
    handleForgotPassword,
    handleInfraNotification,
    handleOrgInvitation,
    handleSignupExistingAccount,
    handleSignupVerification,
} from '@/messaging/consumer/user-event.handlers';
import { redisConfig } from '@/client/redis';
import { logger } from '@/utils/logger';

export const userEventsWorker = new Worker(
    NOTIFICATION_EVENT_QUEUE,
    async (job: Job) => {
        logger.info(
            { job_id: job.id, job_name: job.name, attempt: job.attemptsMade + 1 },
            'Processing notification job',
        );

        switch (job.name) {
            case AUTHENTICATE_INVITED_USER_EVENT:
                return handleAuthenticateInvitedUser(job);
            case FORGOT_PASSWORD_EVENT:
                return handleForgotPassword(job);
            case SIGNUP_VERIFICATION_EVENT:
                return handleSignupVerification(job);
            case SIGNUP_EXISTING_ACCOUNT_EVENT:
                return handleSignupExistingAccount(job);
            case INFRA_NOTIFICATION_EVENT:
                return handleInfraNotification(job);
            case ORG_INVITATION_EMAIL_EVENT:
                return handleOrgInvitation(job);
            default:
                logger.warn(
                    { job_id: job.id, job_name: job.name },
                    'Unknown notification job type — skipping',
                );
        }
    },
    {
        connection: redisConfig,
    },
);

userEventsWorker.on('failed', (job, err) => {
    logger.error(
        {
            job_id: job?.id,
            job_name: job?.name,
            attempts_made: job?.attemptsMade,
            err,
        },
        'Notification job permanently failed',
    );
});

userEventsWorker.on('error', (err) => {
    logger.error({ err }, 'BullMQ worker connection error');
});
