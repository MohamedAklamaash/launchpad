import { escapeHtml } from './html';
import { emailLogoUrl, publicOrigin } from './email-origin';

export type Tone = 'neutral' | 'success' | 'danger' | 'warning' | 'info';
export type Segment = string | { b: string };
export type Paragraph = Segment[] | string;

export interface Cta {
    label: string;
    url: string;
}

export interface Fact {
    label: string;
    value: string;
    badge?: Tone;
}

export interface EmailDoc {
    preheader: string;
    heading: string;
    greeting?: string;
    intro: Paragraph[];
    tone?: Tone;
    code?: { label: string; value: string };
    facts?: Fact[];
    callout?: { title: string; body: string; tone?: Tone };
    cta?: Cta;
    notes?: Paragraph[];
    reason: string;
}

export interface RenderedEmail {
    html: string;
    text: string;
}

const COLORS = {
    page: ['#f4f3f1', '#0e0d0b'],
    card: ['#ffffff', '#231f1a'],
    line: ['#e2dfda', '#35312b'],
    panel: ['#f8f7f5', '#14120f'],
    text: ['#191511', '#f0eeeb'],
    muted: ['#59544d', '#b8b2a9'],
    link: ['#0b57c2', '#8dbcff'],
    btnBg: ['#0b57c2', '#8dbcff'],
    btnText: ['#ffffff', '#0e0d0b'],
} as const;

const TONES: Record<Tone, readonly [string, string]> = {
    neutral: ['#191511', '#f0eeeb'],
    success: ['#0a6b46', '#5fd39b'],
    danger: ['#b42318', '#ff8f84'],
    warning: ['#8a4b08', '#f5b84a'],
    info: ['#0b57c2', '#8dbcff'],
};

const FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif";
const MONO = "'SF Mono',SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace";
const LOGO_ALT = 'Launchpad';

const light = (key: keyof typeof COLORS): string => COLORS[key][0];

const darkCss = (): string => {
    const rule = (cls: string, prop: string, key: keyof typeof COLORS) =>
        `.${cls}{${prop}:${COLORS[key][1]} !important;}`;
    const tones = (Object.keys(TONES) as Tone[])
        .map(
            (t) =>
                `.em-t-${t}{color:${TONES[t][1]} !important;}.em-tb-${t}{border-color:${TONES[t][1]} !important;}`,
        )
        .join('');
    return [
        rule('em-page', 'background-color', 'page'),
        rule('em-card', 'background-color', 'card'),
        rule('em-panel', 'background-color', 'panel'),
        rule('em-line', 'border-color', 'line'),
        rule('em-text', 'color', 'text'),
        rule('em-muted', 'color', 'muted'),
        rule('em-link', 'color', 'link'),
        rule('em-btn-bg', 'background-color', 'btnBg'),
        rule('em-btn-text', 'color', 'btnText'),
        tones,
    ].join('');
};

export const isHttpUrl = (value: string): boolean => {
    try {
        const url = new URL(value);
        return url.protocol === 'https:' || url.protocol === 'http:';
    } catch {
        return false;
    }
};

const segHtml = (segments: Paragraph): string =>
    (typeof segments === 'string' ? [segments] : segments)
        .map((s) =>
            typeof s === 'string'
                ? escapeHtml(s)
                : `<strong class="em-text" style="font-weight:600;color:${light('text')};">${escapeHtml(s.b)}</strong>`,
        )
        .join('');

const segText = (segments: Paragraph): string =>
    (typeof segments === 'string' ? [segments] : segments)
        .map((s) => (typeof s === 'string' ? s : s.b))
        .join('');

const paragraphHtml = (p: Paragraph, kind: 'body' | 'note'): string =>
    kind === 'body'
        ? `<p class="em-text" style="margin:0 0 16px;font-size:16px;line-height:1.6;color:${light('text')};">${segHtml(p)}</p>`
        : `<p class="em-muted" style="margin:0 0 12px;font-size:14px;line-height:1.6;color:${light('muted')};">${segHtml(p)}</p>`;

const buttonHtml = (cta: Cta): string => {
    const href = escapeHtml(cta.url);
    const label = escapeHtml(cta.label);
    return `<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:24px 0 8px;"><tr><td>
<!--[if mso]><v:roundrect xmlns:v="urn:schemas-microsoft-com:vml" xmlns:w="urn:schemas-microsoft-com:office:word" href="${href}" style="height:48px;v-text-anchor:middle;width:240px;" arcsize="12%" stroke="f" fillcolor="${light('btnBg')}"><w:anchorlock/><center style="color:${light('btnText')};font-family:Arial,sans-serif;font-size:16px;font-weight:bold;">${label}</center></v:roundrect><![endif]-->
<!--[if !mso]><!--><a class="em-btn-bg em-btn-text" href="${href}" target="_blank" style="display:inline-block;min-width:200px;padding:14px 28px;border-radius:6px;background-color:${light('btnBg')};color:${light('btnText')};font-family:${FONT};font-size:16px;font-weight:600;line-height:20px;text-align:center;text-decoration:none;">${label}</a><!--<![endif]-->
</td></tr></table>
<p class="em-muted" style="margin:12px 0 0;font-size:14px;line-height:1.6;color:${light('muted')};">If the button does not work, copy this link into your browser:<br><a class="em-link" href="${href}" target="_blank" style="color:${light('link')};word-break:break-all;">${href}</a></p>`;
};

const codeHtml = (code: NonNullable<EmailDoc['code']>): string =>
    `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:8px 0 20px;"><tr><td class="em-panel em-line" align="center" bgcolor="${light('panel')}" style="padding:24px 16px;background-color:${light('panel')};border:1px solid ${light('line')};border-radius:8px;">
<div class="em-muted" style="font-size:14px;line-height:20px;color:${light('muted')};margin:0 0 8px;">${escapeHtml(code.label)}</div>
<div class="em-text" style="font-family:${MONO};font-size:32px;line-height:40px;font-weight:700;letter-spacing:8px;color:${light('text')};">${escapeHtml(code.value)}</div>
</td></tr></table>`;

const factsHtml = (facts: Fact[]): string => {
    const rows = facts
        .map((f, i) => {
            const pad = i === 0 ? '0' : '12px';
            const value = f.badge
                ? `<span class="em-t-${f.badge} em-tb-${f.badge}" style="display:inline-block;padding:2px 12px;border:1px solid ${TONES[f.badge][0]};border-radius:999px;color:${TONES[f.badge][0]};font-size:14px;line-height:22px;font-weight:600;">${escapeHtml(f.value)}</span>`
                : escapeHtml(f.value);
            return `<tr><td class="em-muted" valign="top" style="padding:${pad} 12px 0 0;font-size:14px;line-height:22px;color:${light('muted')};white-space:nowrap;">${escapeHtml(f.label)}</td><td class="em-text" align="right" valign="top" style="padding:${pad} 0 0;font-size:16px;line-height:22px;font-weight:600;color:${light('text')};word-break:break-word;">${value}</td></tr>`;
        })
        .join('');
    return `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:8px 0 20px;"><tr><td class="em-panel em-line" bgcolor="${light('panel')}" style="padding:18px 20px;background-color:${light('panel')};border:1px solid ${light('line')};border-radius:8px;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">${rows}</table></td></tr></table>`;
};

const calloutHtml = (c: NonNullable<EmailDoc['callout']>): string => {
    const tone = c.tone ?? 'neutral';
    return `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="margin:8px 0 20px;"><tr><td class="em-panel em-tb-${tone}" bgcolor="${light('panel')}" style="padding:16px 20px;background-color:${light('panel')};border-left:4px solid ${TONES[tone][0]};">
<div class="em-text" style="font-size:16px;line-height:24px;font-weight:600;color:${light('text')};margin:0 0 4px;">${escapeHtml(c.title)}</div>
<div class="em-muted" style="font-size:15px;line-height:24px;color:${light('muted')};">${escapeHtml(c.body)}</div>
</td></tr></table>`;
};

export const renderEmail = (doc: EmailDoc): RenderedEmail => {
    const cta = doc.cta && isHttpUrl(doc.cta.url) ? doc.cta : undefined;
    const tone = doc.tone ?? 'neutral';
    const origin = publicOrigin();
    const logo = escapeHtml(emailLogoUrl(origin));
    const heading = escapeHtml(doc.heading);
    const year = new Date().getUTCFullYear();

    const body = [
        doc.greeting
            ? `<p class="em-text" style="margin:0 0 16px;font-size:16px;line-height:1.6;color:${light('text')};">${escapeHtml(doc.greeting)}</p>`
            : '',
        ...doc.intro.map((p) => paragraphHtml(p, 'body')),
        doc.code ? codeHtml(doc.code) : '',
        doc.facts?.length ? factsHtml(doc.facts) : '',
        doc.callout ? calloutHtml(doc.callout) : '',
        cta ? buttonHtml(cta) : '',
        doc.notes?.length
            ? `<div style="margin:${cta ? '24px' : '8px'} 0 0;">${doc.notes.map((p) => paragraphHtml(p, 'note')).join('')}</div>`
            : '',
    ].join('\n');

    const html = `<!DOCTYPE html>
<html lang="en" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<meta http-equiv="X-UA-Compatible" content="IE=edge">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<meta name="format-detection" content="telephone=no, date=no, address=no, email=no">
<title>${heading}</title>
<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch></o:OfficeDocumentSettings></xml></noscript><![endif]-->
<style>
:root{color-scheme:light dark;supported-color-schemes:light dark;}
body{margin:0;padding:0;-webkit-text-size-adjust:100%;-ms-text-size-adjust:100%;}
table{border-collapse:collapse;}
img{border:0;outline:none;text-decoration:none;-ms-interpolation-mode:bicubic;}
@media only screen and (max-width:620px){.em-pad{padding-left:20px !important;padding-right:20px !important;}.em-outer{padding:16px 8px !important;}}
@media (prefers-color-scheme:dark){${darkCss()}}
</style>
</head>
<body class="em-page" bgcolor="${light('page')}" style="margin:0;padding:0;background-color:${light('page')};">
<div style="display:none;font-size:1px;line-height:1px;max-height:0;max-width:0;opacity:0;overflow:hidden;mso-hide:all;">${escapeHtml(doc.preheader)}${'&#8204;&nbsp;'.repeat(40)}</div>
<table role="presentation" class="em-page" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="${light('page')}" style="background-color:${light('page')};">
<tr><td class="em-outer" align="center" style="padding:32px 16px;">
<!--[if mso]><table role="presentation" width="600" align="center" cellpadding="0" cellspacing="0" border="0"><tr><td><![endif]-->
<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px;">
<tr><td bgcolor="#191511" style="background-color:#191511;border-radius:8px 8px 0 0;padding:16px 32px;" class="em-pad">
<a href="${escapeHtml(origin)}" target="_blank" style="text-decoration:none;"><img src="${logo}" width="160" height="40" alt="${LOGO_ALT}" style="display:block;width:160px;height:40px;border:0;color:#f0eeeb;font-family:${FONT};font-size:20px;font-weight:600;"></a>
</td></tr>
<tr><td class="em-card em-line em-pad" bgcolor="${light('card')}" style="padding:36px 32px 32px;background-color:${light('card')};border:1px solid ${light('line')};border-top:0;border-radius:0 0 8px 8px;font-family:${FONT};">
<h1 class="em-t-${tone}" style="margin:0 0 20px;font-size:24px;line-height:32px;font-weight:700;color:${TONES[tone][0]};">${heading}</h1>
${body}
</td></tr>
<tr><td class="em-pad" style="padding:20px 32px 0;font-family:${FONT};">
<p class="em-muted" style="margin:0 0 8px;font-size:13px;line-height:20px;color:${light('muted')};">${escapeHtml(doc.reason)}</p>
<p class="em-muted" style="margin:0;font-size:13px;line-height:20px;color:${light('muted')};">Launchpad, deploy to your own cloud account. &copy; ${year}</p>
</td></tr>
</table>
<!--[if mso]></td></tr></table><![endif]-->
</td></tr>
</table>
</body>
</html>`;

    const lines: string[] = [doc.heading, ''];
    if (doc.greeting) lines.push(doc.greeting, '');
    for (const p of doc.intro) lines.push(segText(p), '');
    if (doc.code) lines.push(`${doc.code.label}: ${doc.code.value}`, '');
    if (doc.facts?.length) {
        for (const f of doc.facts) lines.push(`${f.label}: ${f.value}`);
        lines.push('');
    }
    if (doc.callout) lines.push(`${doc.callout.title}: ${doc.callout.body}`, '');
    if (cta) lines.push(`${cta.label}: ${cta.url}`, '');
    for (const p of doc.notes ?? []) lines.push(segText(p), '');
    lines.push('--', doc.reason, `Launchpad, deploy to your own cloud account. (c) ${year}`);

    return { html, text: `${lines.join('\n')}\n` };
};
