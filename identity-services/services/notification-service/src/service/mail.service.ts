import { env } from '@/config/env';
import nodemailer from 'nodemailer';
import { logger } from '@/utils/logger';

const SMTP_TRACE = env.NODE_ENV === 'development';

const transporter = nodemailer.createTransport({
    host: env.MAIL_HOST,
    port: 465,
    secure: true,
    auth: {
        user: env.MAIL_USER,
        pass: env.MAIL_APP_PASSWORD.trim(),
    },
    logger: SMTP_TRACE,
    debug: SMTP_TRACE,
});

transporter.verify((error, _success) => {
    if (error) {
        logger.error({ error }, 'Mail server connection failed');
    } else {
        logger.info('Mail server is ready to take our messages');
    }
});

export const sendMail = async (to: string, subject: string, html: string, text: string) => {
    try {
        const info = await transporter.sendMail({
            from: `Launchpad <${env.FROM_MAIL}>`,
            to,
            subject,
            html,
            text,
        });

        logger.info({ messageId: info.messageId }, 'Email sent successfully');
    } catch (error) {
        logger.error({ error }, 'Failed to send email');
    }
};
