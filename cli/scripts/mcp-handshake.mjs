import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { Client } from '@modelcontextprotocol/sdk/client/index.js';
import { StdioClientTransport } from '@modelcontextprotocol/sdk/client/stdio.js';

const bin = process.argv[2];
assert.ok(bin, 'usage: node handshake.mjs <path to launchpad-ts-mcp>');

const token = `lpt_${'a'.repeat(43)}`;
const seen = [];
const api = createServer((req, res) => {
    seen.push({ url: req.url, auth: req.headers.authorization });
    res.writeHead(200, { 'content-type': 'application/json' });
    res.end(JSON.stringify([{ id: 'i1', name: 'smoke-infra', cloud_provider: 'aws' }]));
});
await new Promise((resolve) => api.listen(0, '127.0.0.1', resolve));

const transport = new StdioClientTransport({
    command: bin,
    args: [],
    env: {
        PATH: process.env.PATH ?? '',
        LAUNCHPAD_TOKEN: token,
        LAUNCHPAD_API_URL: `http://127.0.0.1:${api.address().port}`,
    },
});
const client = new Client({ name: 'smoke', version: '0' });
try {
    await client.connect(transport);
    const { tools } = await client.listTools();
    assert.equal(tools.length, 11, `expected 11 tools, got ${tools.length}`);
    assert.ok(tools.some((t) => t.name === 'deploy_application'));
    const res = await client.callTool({ name: 'list_infrastructures', arguments: {} });
    assert.match(res.content[0].text, /smoke-infra/);
    assert.equal(seen[0].auth, `Bearer ${token}`);
    console.log(`mcp handshake ok: ${tools.length} tools`);
} finally {
    await client.close();
    api.close();
}
