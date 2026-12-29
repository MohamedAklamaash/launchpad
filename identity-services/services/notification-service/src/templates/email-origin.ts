const DEFAULT_PUBLIC_ORIGIN = 'https://launchpad1.aklamaash.me';
const LOGO_PATH = '/brand/launchpad-email-logo-v1.png';

const isPublicOrigin = (url: URL): boolean => {
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return false;
    const host = url.hostname.toLowerCase();
    if (host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.internal')) {
        return false;
    }
    if (host === '0.0.0.0' || host === '[::1]' || host.startsWith('127.')) return false;
    return host.includes('.');
};

export const publicOrigin = (source: string | undefined = process.env.DASHBOARD_URL): string => {
    try {
        const url = new URL(source ?? '');
        if (isPublicOrigin(url)) return url.origin;
    } catch {
        // fall through to the default
    }
    return DEFAULT_PUBLIC_ORIGIN;
};

export const emailLogoUrl = (origin: string = publicOrigin()): string => `${origin}${LOGO_PATH}`;
