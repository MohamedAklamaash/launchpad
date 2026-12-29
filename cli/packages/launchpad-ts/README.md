# launchpad-ts

Command line client for Launchpad. Uses a personal API token (Settings > API tokens). No runtime
dependencies, Node 20 or newer.

```bash
npm install -g launchpad-ts
launchpad login
launchpad apps list
launchpad apps logs my-app --follow
launchpad apps deploy my-app       # needs a token with the deploy scope
```

Commands: `login`, `logout`, `whoami`, `orgs`, `infra list`, `apps list|status|logs|deploy|redeploy|rollback|sleep|wake`.
Add `--json` for machine output. `launchpad --help` lists everything, including exit codes.

The token is stored at `~/.config/launchpad/config.json` (mode 0600), or read from `LAUNCHPAD_TOKEN`.
Treat it like a password and revoke it in Settings > API tokens if it leaks. No command deletes anything.

Full guide: `docs/CLI.md` in the Launchpad repository.
