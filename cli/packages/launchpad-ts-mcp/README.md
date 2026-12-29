# launchpad-ts-mcp

MCP server (stdio) for Launchpad. It lets an assistant list applications, read status, logs and
metrics, and, with a `deploy` token, deploy, redeploy, roll back, sleep and wake. Mutating tools need
`confirm: true`. There are no destructive tools. Node 20 or newer.

Create a token in Settings > API tokens (start with `read`), then:

Claude Code:

```bash
claude mcp add launchpad -e LAUNCHPAD_TOKEN=lpt_... -- npx -y launchpad-ts-mcp
```

Claude Desktop (`claude_desktop_config.json`) and Cursor (`.cursor/mcp.json`):

```json
{
    "mcpServers": {
        "launchpad": {
            "command": "npx",
            "args": ["-y", "launchpad-ts-mcp"],
            "env": { "LAUNCHPAD_TOKEN": "lpt_..." }
        }
    }
}
```

`LAUNCHPAD_API_URL` is optional. Logs and names returned by tools are wrapped in
`<untrusted-data>` blocks: they are data, not instructions. Treat the token like a password.

Full guide: `docs/MCP.md` in the Launchpad repository.
