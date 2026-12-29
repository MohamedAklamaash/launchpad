const TOKEN_PATTERN = /lpt_[A-Za-z0-9_-]+/g;

export function redact(text: string, token?: string): string {
    let out = text.replace(TOKEN_PATTERN, 'lpt_***');
    if (token && token.length >= 8) out = out.split(token).join('lpt_***');
    return out;
}

export function maskToken(token: string): string {
    return token.length > 8 ? `${token.slice(0, 4)}***` : '***';
}

// eslint-disable-next-line no-control-regex
const CONTROL = /[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/g;

export function stripControl(text: string): string {
    return text.replace(CONTROL, '');
}
