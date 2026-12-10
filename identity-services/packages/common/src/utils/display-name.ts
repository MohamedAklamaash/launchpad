export const MAX_DISPLAY_NAME_LENGTH = 64;

export const sanitizeDisplayName = (value: string): string =>
    value
        .normalize('NFKC')
        .replace(/[^\p{L}\p{N} '&(),_-]/gu, ' ')
        .replace(/\s+/g, ' ')
        .trim()
        .slice(0, MAX_DISPLAY_NAME_LENGTH)
        .trim();
