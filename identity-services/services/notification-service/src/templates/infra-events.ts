export type InfraEvent =
    | 'provision_success'
    | 'provision_failure'
    | 'destroy_success'
    | 'destroy_failure'
    | 'database_create_success'
    | 'database_create_failure'
    | 'database_delete_success'
    | 'database_delete_failure'
    | 'ttl_warning';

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
];

export const EVENT_LABELS: Record<
    InfraEvent,
    { eyebrow: string; title: string; color: string; label: string; intro: string }
> = {
    provision_success: {
        eyebrow: 'Environment · Provisioning',
        title: 'Your environment is live',
        color: '#34d399',
        label: 'Active',
        intro: 'is live and ready — you can start shipping applications to it.',
    },
    provision_failure: {
        eyebrow: 'Environment · Provisioning',
        title: 'Provisioning needs attention',
        color: '#f87171',
        label: 'Failed',
        intro: "couldn't finish provisioning. Here's what to do next — you can retry from the dashboard.",
    },
    destroy_success: {
        eyebrow: 'Environment · Teardown',
        title: 'Environment torn down',
        color: '#60a5fa',
        label: 'Destroyed',
        intro: 'has been torn down. All associated cloud resources were removed from your account.',
    },
    destroy_failure: {
        eyebrow: 'Environment · Teardown',
        title: 'Teardown needs attention',
        color: '#f87171',
        label: 'Failed',
        intro: "couldn't be fully torn down. Here's what to do next — you can retry from the dashboard.",
    },
    database_create_success: {
        eyebrow: 'Database · Provisioning',
        title: 'Your database is live',
        color: '#34d399',
        label: 'Active',
        intro: 'database is live — attach it to an app and redeploy to connect.',
    },
    database_create_failure: {
        eyebrow: 'Database · Provisioning',
        title: 'Database creation needs attention',
        color: '#f87171',
        label: 'Failed',
        intro: "database couldn't finish provisioning. Here's what to do next — you can retry from the dashboard.",
    },
    database_delete_success: {
        eyebrow: 'Database · Teardown',
        title: 'Database deleted',
        color: '#60a5fa',
        label: 'Deleted',
        intro: 'database has been deleted. A final snapshot was taken before the underlying resource was destroyed.',
    },
    database_delete_failure: {
        eyebrow: 'Database · Teardown',
        title: 'Database deletion needs attention',
        color: '#f87171',
        label: 'Failed',
        intro: "database couldn't be fully deleted. Here's what to do next — you can retry from the dashboard.",
    },
    ttl_warning: {
        eyebrow: 'Environment · Trial',
        title: 'Your environment will be deleted soon',
        color: '#fbbf24',
        label: 'Expiring',
        intro: 'reaches the end of the time you set and will be deleted automatically, with everything Launchpad created in your account. Extend it from the dashboard to keep it.',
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
};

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
): string => {
    const build = CLEAN_SUBJECTS[event];
    if (!build) return 'Launchpad environment update';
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
]);
