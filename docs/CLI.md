# Launchpad CLI

`launchpad-ts` is a command line client for Launchpad. It uses a personal API token, so it works
from a laptop or CI without a browser session. Source: `cli/packages/launchpad-ts`.

## Install

```bash
npm install -g launchpad-ts     # installs the `launchpad` command
npx launchpad-ts --help         # or run without installing
```

Needs Node 20 or newer. The package has no runtime dependencies.

## Create a token

Open Settings > API tokens in the dashboard and create a token. Pick the narrowest scope that does
the job:

| Scope    | Allows                                                                    |
| -------- | ------------------------------------------------------------------------- |
| `read`   | list and inspect infrastructures and applications, logs, metrics          |
| `deploy` | everything in `read`, plus deploy, redeploy, rollback, sleep and wake     |

No scope can delete anything, change settings, read environment variable values, or manage tokens.
The server answers 403 for any route outside these.

A token acts as you, capped by your organization role. Tokens expire after 90 days by default.

## Log in

```bash
launchpad login                 # prompts for the token without echoing it
launchpad login --token lpt_... # avoid: the token lands in your shell history
LAUNCHPAD_TOKEN=lpt_... launchpad login
```

`login` checks the token against the API before saving it. The token is stored in
`$XDG_CONFIG_HOME/launchpad/config.json` (default `~/.config/launchpad/config.json`, or
`%APPDATA%\launchpad\config.json` on Windows). The directory is mode 0700 and the file 0600.

In CI, skip `login` and set `LAUNCHPAD_TOKEN`. The variable wins over the stored token.

## Commands

```text
launchpad login | logout | whoami | orgs
launchpad infra list
launchpad apps list [--infra <id>]
launchpad apps status <app>
launchpad apps fixes <app>
launchpad apps logs <app> [--lines N] [--minutes M] [--container C] [--previous] [--follow]
launchpad apps deploy <app>
launchpad apps redeploy <app>
launchpad apps rollback <app> [--to <deployment-id>] [--yes]
launchpad apps sleep <app>
launchpad apps wake <app>
```

`<app>` is a UUID or an application name. A name shared by several applications is an error that
lists the candidate ids.

- `apps list` covers every infrastructure unless `--infra` is given.
- `apps status` shows status, health, URL, the install, build and start commands when the app sets them (set in the dashboard under Advanced settings or Edit application), and the last error with its hint. Environment variables are
  never printed.
- `apps fixes` lists the pull request fixes Launchpad could propose for the application's repository (titles
  and files). It is read only: opening the pull request needs a signed-in dashboard session, and an API
  token is refused there.
- `apps logs` prints the last `--lines` (default 100, max 1000) from the last `--minutes` (default 15,
  max 60). `--follow` polls every 2 seconds using the server cursor and stops on Ctrl-C.
- `apps deploy` queues a build and deploy of the latest commit.
- `apps redeploy` retries the failed deployment when the app status is `FAILED`, otherwise queues a
  new deployment.
- `apps rollback` picks the previous successful deployment (or `--to`), prints it, and asks for
  confirmation. It reuses the image already built for that deployment and pauses auto-deploy on
  push. On a terminal it asks `y/N`. Without a terminal, or with `--json`, it needs `--yes` and
  otherwise exits 2 without doing anything.
- `apps sleep` scales to zero until `apps wake`.

Deploy-scope commands print what they are about to do before they do it.

## Machine output

`--json` prints one JSON document per command on stdout (`apps logs --follow` prints one JSON event
per line). Errors go to stderr as JSON:

```json
{ "error": { "message": "...", "code": "token_expired", "status": 401, "exit_code": 3 } }
```

## Exit codes

| Code | Meaning                                   |
| ---- | ----------------------------------------- |
| 0    | ok                                        |
| 1    | other error                               |
| 2    | usage error                               |
| 3    | not logged in, or the token was rejected  |
| 4    | forbidden: scope too low or role limit    |
| 5    | not found                                 |
| 6    | rate limited (message includes the wait)  |
| 7    | network failure or service unavailable    |

## Options and environment

| Option / variable                   | Meaning                                                              |
| ----------------------------------- | -------------------------------------------------------------------- |
| `--api-url`, `LAUNCHPAD_API_URL`    | API base URL, default `https://launchpad1.aklamaash.me`              |
| `--insecure-http`                   | allow plain http to a non-local host (the token travels unencrypted) |
| `LAUNCHPAD_TOKEN`                   | token, overrides the stored one                                      |

The token is only sent to the configured API URL, and only over https. Plain http is accepted for
`localhost` and `127.0.0.1` only. Redirects are not followed. Idempotent GETs are retried twice on
network errors; nothing else is retried.

`LAUNCHPAD_FOLLOW_INTERVAL_MS`, `LAUNCHPAD_FOLLOW_MAX_POLLS` and `LAUNCHPAD_RETRY_DELAY_MS` exist for
the test suite.

## Security notes

- Treat a token like a password. Anyone holding it can do what its scope allows until it expires or is
  revoked.
- Revoke a token in Settings > API tokens when a laptop is lost or a CI secret leaks. `launchpad
  logout` only deletes the local copy.
- Prefer a `read` token. Use a `deploy` token only where deploys are the point, and keep it out of
  shared machines.
- Output that comes from your applications (logs, error text) is printed with terminal control
  characters removed.
- An expired token returns exit 3 with a pointer to Settings > API tokens.

## Development

```bash
cd cli
pnpm install --frozen-lockfile
pnpm format && pnpm lint && pnpm typecheck && pnpm build && pnpm test
pnpm smoke          # packs both packages, installs the tarballs, runs the bins
```

Releases: push a tag `cli-vX.Y.Z` (CLI) or `mcp-vX.Y.Z` (MCP server). The tag must equal the version
in the package's `package.json`. `.github/workflows/release-cli.yml` publishes only when the
repository secret `NPM_TOKEN` exists; otherwise it runs a dry run.
