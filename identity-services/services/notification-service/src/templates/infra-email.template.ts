import { renderEmail, type Fact, type RenderedEmail } from './layout';
import {
    APP_EVENTS,
    DATABASE_EVENTS,
    EVENT_LABELS,
    FAILURE_EVENTS,
    type InfraEvent,
} from './infra-events';
import { summarizeInfraError } from './infra-error-summary';

const AWS_CONSOLE_URL = /^https:\/\/([a-z0-9-]+\.)?console\.aws\.amazon\.com\/[^\s"'<>]*$/;

export interface AlertFix {
    reason: string;
    steps: string[];
}

const fixBody = ({ reason, steps }: AlertFix): string =>
    `${reason} ${steps.map((step, i) => `${i + 1}. ${step}`).join(' ')}`;

export const safeConsoleUrl = (url?: string): string | undefined =>
    url && AWS_CONSOLE_URL.test(url) ? url : undefined;

export const getInfraEmail = (
    event: InfraEvent,
    infraName: string,
    userName: string,
    error?: string,
    dashboardUrl?: string,
    databaseName?: string,
    manualStepUrl?: string,
    appName?: string,
    fix?: AlertFix,
): RenderedEmail => {
    const { title, tone, label, intro } = EVENT_LABELS[event];
    const consoleUrl = event === 'destroy_success' ? safeConsoleUrl(manualStepUrl) : undefined;
    const outcome = consoleUrl
        ? 'has been torn down. One step is left for you: delete the CloudFormation stack that holds the Launchpad access role.'
        : intro;
    const name = infraName || 'your environment';
    const isDatabaseEvent = DATABASE_EVENTS.has(event);
    const isAppEvent = APP_EVENTS.has(event);
    const app = appName || 'your application';
    const isFailure = FAILURE_EVENTS.has(event);
    const dbName = databaseName || 'unnamed';

    const facts: Fact[] = [
        ...(isAppEvent ? [{ label: 'Application', value: app }] : []),
        { label: 'Environment', value: name },
        ...(isDatabaseEvent ? [{ label: 'Database', value: dbName }] : []),
        { label: 'Status', value: label, badge: tone },
    ];

    const guidance = isFailure ? summarizeInfraError(error) : undefined;
    const hasFix = isFailure && fix && fix.steps.length > 0;
    const callout = hasFix
        ? { title: 'How to fix', body: fixBody(fix), tone }
        : guidance
          ? { title: 'What to do next', body: guidance, tone }
          : consoleUrl
            ? {
                  title: 'One step left',
                  body: 'This was the last environment using this AWS account, so Launchpad can no longer remove its own access role. Delete the stack in the AWS console to finish cleanup.',
                  tone,
              }
            : undefined;

    const cta = consoleUrl
        ? { label: 'Open CloudFormation stack', url: consoleUrl }
        : dashboardUrl
          ? { label: isFailure ? 'Open dashboard' : 'Go to dashboard', url: dashboardUrl }
          : undefined;

    return renderEmail({
        preheader: title,
        heading: title,
        tone,
        greeting: `Hi ${userName || 'there'},`,
        intro: [
            isAppEvent
                ? ['Your application ', { b: app }, ' in environment ', { b: name }, ` ${outcome}`]
                : isDatabaseEvent
                  ? [
                        'Your database ',
                        { b: dbName },
                        ' in environment ',
                        { b: name },
                        ` ${outcome}`,
                    ]
                  : ['Your environment ', { b: name }, ` ${outcome}`],
        ],
        facts,
        callout,
        cta,
        reason: isAppEvent
            ? 'You received this email because you are an owner or admin of this application. You can turn these alerts off in the application settings.'
            : 'You received this email because of activity on a Launchpad environment you own.',
    });
};

export const getInfraEmailTemplate = (
    event: InfraEvent,
    infraName: string,
    userName: string,
    error?: string,
    dashboardUrl?: string,
    databaseName?: string,
    manualStepUrl?: string,
    appName?: string,
) =>
    getInfraEmail(
        event,
        infraName,
        userName,
        error,
        dashboardUrl,
        databaseName,
        manualStepUrl,
        appName,
    ).html;
