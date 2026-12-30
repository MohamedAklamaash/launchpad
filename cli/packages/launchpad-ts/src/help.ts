export const HELP = `launchpad: manage Launchpad applications with a personal API token

Usage: launchpad <command> [options]

Commands:
  login                         Validate a token and store it (prompts, or --token / LAUNCHPAD_TOKEN)
  logout                        Delete the stored token
  whoami                        Show the user, token scope and expiry
  orgs                          Show the organization the token acts in
  infra list                    List infrastructures
  apps list [--infra <id>]      List applications (all infrastructures by default)
  apps status <app>             Show status, health, URL and the last error
  apps logs <app>               Print recent logs [--lines N] [--minutes M] [--container C] [--follow]
  apps fixes <app>              List the pull request fixes Launchpad could propose (read only; open them in the dashboard)
  apps deploy <app>             Queue a deployment (needs the deploy scope)
  apps redeploy <app>           Retry a FAILED deployment, otherwise deploy again (deploy scope)
  apps rollback <app>           Roll back to the previous successful deployment, or --to <deployment-id>.
                                Needs --yes (or a y at the prompt on a terminal) (deploy scope)
  apps sleep <app>              Scale to zero (deploy scope)
  apps wake <app>               Scale back up (deploy scope)

<app> is a UUID or an application name. An ambiguous name lists the candidates.

Global options:
  --json                Machine output on stdout; errors as JSON on stderr
  --api-url <url>       API base URL (env LAUNCHPAD_API_URL, default https://launchpad1.aklamaash.me)
  --insecure-http       Allow http to a non-local host. The token is then sent unencrypted.
  -h, --help            Show this help
  -v, --version         Show the version

Environment: LAUNCHPAD_TOKEN overrides the stored token. Config file:
  $XDG_CONFIG_HOME/launchpad/config.json (default ~/.config/launchpad, %APPDATA%\\launchpad on Windows)

Exit codes: 0 ok, 1 error, 2 usage, 3 auth, 4 forbidden or scope, 5 not found, 6 rate limited, 7 network or unavailable
`;
