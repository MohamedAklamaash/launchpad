import { renderEmail } from './layout';
import { escapeHtml } from './html';
import { DATABASE_EVENTS, EVENT_LABELS, FAILURE_EVENTS, type InfraEvent } from './infra-events';
import { summarizeInfraError } from './infra-error-summary';

const AWS_CONSOLE_URL = /^https:\/\/([a-z0-9-]+\.)?console\.aws\.amazon\.com\/[^\s"'<>]*$/;

export const safeConsoleUrl = (url?: string): string | undefined =>
    url && AWS_CONSOLE_URL.test(url) ? url : undefined;

export const getInfraEmailTemplate = (
    event: InfraEvent,
    infraName: string,
    userName: string,
    error?: string,
    dashboardUrl?: string,
    databaseName?: string,
    manualStepUrl?: string,
) => {
    const { eyebrow, title, color, label } = EVENT_LABELS[event];
    const consoleUrl = event === 'destroy_success' ? safeConsoleUrl(manualStepUrl) : undefined;
    const intro = consoleUrl
        ? 'has been torn down. One step is left for you: delete the CloudFormation stack that holds the Launchpad access role.'
        : EVENT_LABELS[event].intro;
    const name = escapeHtml(infraName || 'your environment');
    const safeUserName = escapeHtml(userName || 'there');
    const isDatabaseEvent = DATABASE_EVENTS.has(event);
    const isFailure = FAILURE_EVENTS.has(event);

    const dbNameRow = isDatabaseEvent
        ? `<tr>
            <td style="padding-top:14px;font-family:'SF Mono',SFMono-Regular,Menlo,Consolas,monospace;font-size:11px;letter-spacing:1px;color:#8a8a94;text-transform:uppercase;">Database</td>
            <td align="right" style="padding-top:14px;font-size:14px;font-weight:600;color:#f4f4f5;">${escapeHtml(databaseName || 'unnamed')}</td>
          </tr>`
        : '';

    const detailsCard = `<div style="margin:26px 0 0;padding:20px 22px;background:#0e0e10;border:1px solid #26262b;border-radius:12px;">
        <table role="presentation" width="100%" cellpadding="0" cellspacing="0">
          <tr>
            <td style="font-family:'SF Mono',SFMono-Regular,Menlo,Consolas,monospace;font-size:11px;letter-spacing:1px;color:#8a8a94;text-transform:uppercase;">Environment</td>
            <td align="right" style="font-size:14px;font-weight:600;color:#f4f4f5;">${name}</td>
          </tr>
          ${dbNameRow}
          <tr>
            <td style="padding-top:14px;font-family:'SF Mono',SFMono-Regular,Menlo,Consolas,monospace;font-size:11px;letter-spacing:1px;color:#8a8a94;text-transform:uppercase;">Status</td>
            <td align="right" style="padding-top:14px;">
              <span style="display:inline-block;padding:4px 13px;border-radius:999px;border:1px solid ${color};color:${color};font-size:12px;font-weight:600;">
                <span style="color:${color};font-size:9px;vertical-align:middle;">&#9679;</span>&nbsp;${label}
              </span>
            </td>
          </tr>
        </table>
      </div>`;

    const guidance = summarizeInfraError(error);
    const guidanceCard =
        isFailure && guidance
            ? `<div style="margin:16px 0 0;padding:18px 20px;background:#0e0e10;border:1px solid #26262b;border-left:3px solid ${color};border-radius:10px;">
             <div style="font-family:'SF Mono',SFMono-Regular,Menlo,Consolas,monospace;font-size:11px;letter-spacing:1px;color:#8a8a94;text-transform:uppercase;margin:0 0 8px;">What to do next</div>
             <p style="margin:0;font-size:14px;line-height:1.6;color:#d4d4d8;">${guidance}</p>
           </div>`
            : '';

    const manualStepCard = consoleUrl
        ? `<div style="margin:16px 0 0;padding:18px 20px;background:#0e0e10;border:1px solid #26262b;border-left:3px solid ${color};border-radius:10px;">
             <div style="font-family:'SF Mono',SFMono-Regular,Menlo,Consolas,monospace;font-size:11px;letter-spacing:1px;color:#8a8a94;text-transform:uppercase;margin:0 0 8px;">One step left</div>
             <p style="margin:0;font-size:14px;line-height:1.6;color:#d4d4d8;">This was the last environment using this AWS account, so Launchpad can no longer remove its own access role. Delete the stack in the AWS console to finish cleanup.</p>
           </div>`
        : '';

    const cta = consoleUrl
        ? { label: 'Open CloudFormation stack', url: escapeHtml(consoleUrl) }
        : dashboardUrl
          ? { label: isFailure ? 'Open dashboard' : 'Go to dashboard', url: dashboardUrl }
          : undefined;

    const introText = isDatabaseEvent
        ? `Hi ${safeUserName}, your database <strong style="color:#f4f4f5;">${escapeHtml(databaseName || 'unnamed')}</strong> in environment <strong style="color:#f4f4f5;">${name}</strong> ${intro}`
        : `Hi ${safeUserName}, your environment <strong style="color:#f4f4f5;">${name}</strong> ${intro}`;

    return renderEmail({
        preheader: title,
        eyebrow,
        heading: title,
        headingColor: color,
        intro: introText,
        contentHtml: `${detailsCard}${guidanceCard}${manualStepCard}`,
        cta,
    });
};
