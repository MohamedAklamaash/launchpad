const FALLBACK = 'http://localhost:3000';

function origin(): string {
  const raw = process.env.NEXT_PUBLIC_SITE_URL || process.env.NEXT_PUBLIC_API_GATEWAY_URL || FALLBACK;
  try {
    return new URL(raw).origin;
  } catch {
    return FALLBACK;
  }
}

export const SITE_URL = `${origin()}${process.env.NEXT_PUBLIC_BASE_PATH || ''}`;

export function absoluteUrl(path: string): string {
  return `${SITE_URL}${path === '/' ? '' : path}`;
}
