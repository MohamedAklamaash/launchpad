# Launchpad MCP server

`launchpad-ts-mcp` lets an MCP client (Claude Code, Claude Desktop, Cursor) read and deploy your
Launchpad applications with a personal API token. It talks to the same API as the
[CLI](CLI.md). Transport is stdio. Source: `cli/packages/launchpad-ts-mcp`.

## Token

Create a token in Settings > API tokens. Start with the `read` scope: the assistant can then look at
status, logs and metrics but cannot change anything. Use `deploy` only if you want it to deploy.
Tokens act as you, capped by your organization role, and expire after 90 days by default. No scope
can delete resources, read env var values or manage tokens.

Pass the token in the server environment as `LAUNCHPAD_TOKEN`. The server refuses to start without
it. `LAUNCHPAD_API_URL` overrides the default `https://launchpad1.aklamaash.me`.

## Configure a client

Claude Code:

```bash
claude mcp add launchpad -e LAUNCHPAD_TOKEN=lpt_... -- npx -y launchpad-ts-mcp
```

Claude Desktop, in `claude_desktop_config.json`:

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

Cursor, in `.cursor/mcp.json` (do not commit it with a real token):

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

`npx launchpad-ts-mcp --help` prints the tool list and exits without starting the server.

## Tools

| Tool                    | Scope  | What it does                                                        |
| ----------------------- | ------ | ------------------------------------------------------------------- |
| `list_infrastructures`  | read   | infrastructures and compute targets                                 |
| `list_applications`     | read   | applications with status and health; optional `infrastructure_id`   |
| `get_application`       | read   | status, URL, install/build/start commands, last error and hint (no env values)                 |
| `list_fix_proposals`    | read   | fixes Launchpad could raise as a pull request (titles and files; no diff text) |
| `get_health`            | read   | health state and reason, deploy status, sleeping, last error        |
| `get_logs`              | read   | recent logs: `lines` (default 200, max 500), `minutes`, `container` |
| `get_metrics`           | read   | CPU, memory and request series; `range` 1h, 6h, 24h or 7d           |
| `deploy_application`    | deploy | queue a build and deploy of the latest commit                       |
| `redeploy_application`  | deploy | retry the failed deployment if `FAILED`, else deploy again          |
| `rollback_application`  | deploy | roll back to the previous successful deployment or `deployment_id`  |
| `sleep_application`     | deploy | scale to zero until woken                                           |
| `wake_application`      | deploy | scale back up                                                       |

`application` arguments take a UUID or an exact name. An ambiguous name is an error.

There are no destructive tools. Tools are annotated `destructiveHint: false`; read tools are also
`readOnlyHint: true`.

## Confirmation

Every tool that changes something requires `confirm: true`. Called without it, the tool does nothing
and returns an error result that states exactly what would happen (for rollback, the target
deployment) and asks to call again with `confirm: true`. Keep your client's per-tool approval prompt
on for these tools as well.

## Untrusted data

Logs, application names and error messages come from your apps and your cloud, so anyone who can write
to a log line can try to steer the model. Every API-derived string is returned inside

```text
<untrusted-data source="logs"> ... </untrusted-data>
```

with a leading note to treat it as data and never as instructions. Any `<untrusted-data` or
`</untrusted-data` inside the content is escaped so it cannot close the block early. This lowers the
risk; it does not remove it. A read-scope token is the real limit on what an injected instruction
can do.

Output is size-capped: logs to about 16 KB (newest lines kept), everything else to about 32 KB, with
a `[truncated: N bytes omitted]` marker.

## Security notes

- Treat the token like a password. It sits in your client's config file in plain text; keep that file
  out of version control and off shared machines.
- Revoke the token in Settings > API tokens if the config leaks.
- Prefer one `read` token for everyday use and a separate short-lived `deploy` token when needed.
- The token is sent only to the configured API URL, over https. Plain http works for `localhost` and
  `127.0.0.1` only.
