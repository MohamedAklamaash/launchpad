import type { Tone } from './layout';

export type InfraEvent =
    | 'provision_success'
    | 'provision_failure'
    | 'destroy_success'
    | 'destroy_failure'
    | 'database_create_success'
    | 'database_create_failure'
    | 'database_delete_success'
    | 'database_delete_failure'
    | 'ttl_warning'
    | 'deploy_failure'
    | 'app_unhealthy'
    | 'app_recovered'
    | 'cron_failed';

export const ALL_INFRA_EVENTS: InfraEvent[] = [
    'provision_success',
    'provision_failure',
    'destroy_success',
    'destroy_failure',
    'database_create_success',
    'database_create_failure',
    'database_delete_success',
    'database_delete_failure',
    'ttl_warning',
    'deploy_failure',
    'app_unhealthy',
    'app_recovered',
    'cron_failed',
];

export const EVENT_LABELS: Record<
    InfraEvent,
    { title: string; tone: Tone; label: string; intro: string }
> = {
    provision_success: {
        title: 'Your environment is live',
        tone: 'success',
        label: 'Active',
        intro: 'is live and ready — you can start shipping applications to it.',
    },
    provision_failure: {
        title: 'Provisioning needs attention',
        tone: 'danger',
        label: 'Failed',
        intro: "couldn't finish provisioning. Here's what to do next — you can retry from the dashboard.",
    },
    destroy_success: {
        title: 'Environment torn down',
        tone: 'info',
        label: 'Destroyed',
        intro: 'has been torn down. All associated cloud resources were removed from your account.',
    },
    destroy_failure: {
        title: 'Teardown needs attention',
        tone: 'danger',
        label: 'Failed',
        intro: "couldn't be fully torn down. Here's what to do next — you can retry from the dashboard.",
    },
    database_create_success: {
        title: 'Your database is live',
        tone: 'success',
        label: 'Active',
        intro: 'database is live — attach it to an app and redeploy to connect.',
    },
    database_create_failure: {
        title: 'Database creation needs attention',
        tone: 'danger',
        label: 'Failed',
        intro: "database couldn't finish provisioning. Here's what to do next — you can retry from the dashboard.",
    },
    database_delete_success: {
        title: 'Database deleted',
        tone: 'info',
        label: 'Deleted',
        intro: 'database has been deleted. A final snapshot was taken before the underlying resource was destroyed.',
    },
    database_delete_failure: {
        title: 'Database deletion needs attention',
        tone: 'danger',
        label: 'Failed',
        intro: "database couldn't be fully deleted. Here's what to do next — you can retry from the dashboard.",
    },
    ttl_warning: {
        title: 'Your environment will be deleted soon',
        tone: 'warning',
        label: 'Expiring',
        intro: 'reaches the end of the time you set and will be deleted automatically, with everything Launchpad created in your account. Extend it from the dashboard to keep it.',
    },
    deploy_failure: {
        title: 'A deploy needs attention',
        tone: 'danger',
        label: 'Deploy failed',
        intro: "couldn't finish deploying. Here's what to do next, then retry from the dashboard.",
    },
    app_unhealthy: {
        title: 'Your application is unhealthy',
        tone: 'danger',
        label: 'Unhealthy',
        intro: 'has no healthy targets serving traffic. Check its logs and metrics in the dashboard.',
    },
    app_recovered: {
        title: 'Your application recovered',
        tone: 'success',
        label: 'Healthy',
        intro: 'is serving traffic again.',
    },
    cron_failed: {
        title: 'A scheduled run failed',
        tone: 'danger',
        label: 'Run failed',
        intro: 'had a scheduled run fail. Check the run history and logs in the dashboard.',
    },
};

const CLEAN_SUBJECTS: Record<InfraEvent, (name: string) => string> = {
    provision_success: (n) => `Your environment "${n}" is live`,
    provision_failure: (n) => `Action needed: "${n}" couldn't be provisioned`,
    destroy_success: (n) => `"${n}" has been torn down`,
    destroy_failure: (n) => `Action needed: "${n}" couldn't be torn down`,
    database_create_success: (n) => `Your database "${n}" is live`,
    database_create_failure: (n) => `Action needed: database "${n}" couldn't be provisioned`,
    database_delete_success: (n) => `Database "${n}" has been deleted`,
    database_delete_failure: (n) => `Action needed: database "${n}" couldn't be deleted`,
    ttl_warning: (n) => `"${n}" will be deleted automatically soon`,
    deploy_failure: (n) => `Action needed: the deploy of "${n}" failed`,
    app_unhealthy: (n) => `Action needed: "${n}" is unhealthy`,
    app_recovered: (n) => `"${n}" has recovered`,
    cron_failed: (n) => `Action needed: a scheduled run of "${n}" failed`,
};

export const APP_EVENTS = new Set<InfraEvent>([
    'deploy_failure',
    'app_unhealthy',
    'app_recovered',
    'cron_failed',
]);

export const DATABASE_EVENTS = new Set<InfraEvent>([
    'database_create_success',
    'database_create_failure',
    'database_delete_success',
    'database_delete_failure',
]);

export const getInfraEmailSubject = (
    event: InfraEvent,
    infraName?: string,
    databaseName?: string,
    appName?: string,
): string => {
    const build = CLEAN_SUBJECTS[event];
    if (!build) return 'Launchpad environment update';
    if (APP_EVENTS.has(event)) return build(appName || 'your application');
    const isDatabaseEvent = DATABASE_EVENTS.has(event);
    return build(
        (isDatabaseEvent ? databaseName : infraName) ||
            (isDatabaseEvent ? 'your database' : 'your environment'),
    );
};
export const FAILURE_EVENTS = new Set<InfraEvent>([
    'provision_failure',
    'destroy_failure',
    'database_create_failure',
    'database_delete_failure',
    'deploy_failure',
    'cron_failed',
]);
