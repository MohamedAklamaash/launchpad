#!/usr/bin/env node
import { StdioServerTransport } from '@modelcontextprotocol/sdk/server/stdio.js';
import { DEFAULT_API_URL, LaunchpadClient, redact } from 'launchpad-api-client';
import { createServer, VERSION } from './server';

const HELP = `launchpad-ts-mcp ${VERSION}: MCP server for Launchpad (stdio)

Environment:
  LAUNCHPAD_TOKEN     required. A personal API token (Settings > API tokens). Use a read token unless you want deploys.
  LAUNCHPAD_API_URL   optional. Default ${DEFAULT_API_URL}

Tools: list_infrastructures, list_applications, get_application, get_health, get_logs, get_metrics,
       deploy_application, redeploy_application, rollback_application, sleep_application, wake_application.
Tools that change anything require confirm: true. No destructive tools exist.
`;

const args = process.argv.slice(2);
if (args.includes('--help') || args.includes('-h')) {
    process.stdout.write(HELP);
    process.exit(0);
}
if (args.includes('--version') || args.includes('-v')) {
    process.stdout.write(`${VERSION}\n`);
    process.exit(0);
}

const token = process.env.LAUNCHPAD_TOKEN;
if (!token) {
    process.stderr.write(
        'launchpad-ts-mcp: LAUNCHPAD_TOKEN is not set. Create a token in Settings > API tokens and pass it in the server environment.\n',
    );
    process.exit(1);
}

try {
    const client = new LaunchpadClient({
        apiUrl: process.env.LAUNCHPAD_API_URL || DEFAULT_API_URL,
        token,
        insecureHttp: process.env.LAUNCHPAD_INSECURE_HTTP === '1',
        userAgent: `launchpad-ts-mcp/${VERSION}`,
    });
    await createServer(client).connect(new StdioServerTransport());
} catch (err) {
    process.stderr.write(`launchpad-ts-mcp: ${redact((err as Error).message, token)}\n`);
    process.exit(1);
}
