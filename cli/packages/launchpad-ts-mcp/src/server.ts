import { McpServer } from '@modelcontextprotocol/sdk/server/mcp.js';
import type { LaunchpadClient } from 'launchpad-api-client';
import pkg from '../package.json' with { type: 'json' };
import { registerTools } from './tools';

export const VERSION: string = pkg.version;

export function createServer(client: LaunchpadClient): McpServer {
    const server = new McpServer({ name: 'launchpad-ts-mcp', version: VERSION });
    registerTools(server, client);
    return server;
}
