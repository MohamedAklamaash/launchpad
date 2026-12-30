# Builds without a Dockerfile (buildpacks)

Status: **off by default, Beta, AWS CodeBuild only.** Nothing here has run in a real CodeBuild
project yet. The pack/builder pins were exercised locally (below), the CodeBuild wiring is
tested against stubbed boto3 clients.

## What existed before

- Repo inspection (`api/services/github_repos.py`) lists Dockerfiles at the root and one level down
  and reads the first one's `EXPOSE`; the dashboard shows a warning when none is found.
- At build time nothing checked for a Dockerfile on AWS: the CodeBuild project's own buildspec
  (`infra/aws/modules/build/buildspec.yml`) ran `docker build --file "$LP_DOCKERFILE"` and the build
  failed inside CodeBuild. The Kubernetes (BuildKit) and brokered (Cloud Build, ACR Tasks) builders
  raise `<path> was not found in the build context` from `context_tarball` (`api/builds/brokered.py`).
- `Application.build_command`, `start_command` and `install_command` existed on the model and nothing read them; see *Install, build and start commands* below.

## How it works

`BUILDPACKS_ENABLED` (env, same value in application-service and infrastructure-service, default
off) turns the feature on. With it off every build is a Dockerfile build and the API refuses
`build_strategy: "buildpacks"`.

`Application.build_strategy`:

| value | build |
|---|---|
| `auto` (default) | the Dockerfile when the repository has one at the configured path, otherwise buildpacks. Turning the flag on therefore changes a build whose configured Dockerfile path is wrong but whose repository has a marker file: it builds with buildpacks, and the build log says so |
| `dockerfile` | always the Dockerfile |
| `buildpacks` | always buildpacks, even when a Dockerfile exists |

`api/builds/buildpacks.py` decides after the source tarball is fetched (`plan_build`). A build that
wants buildpacks first looks for a language marker file at the build context root; without one it fails
before anything is uploaded with `No supported language found ... Add a Dockerfile, or add one of: ...`,
which the failure hint (`buildpacks_no_language`) turns into plain language.

`GET /api/infrastructures/capabilities` carries `buildpacks: {enabled, languages}`; the dashboard
shows the *Build with* choice only when `enabled` is true.

### In CodeBuild

Launchpad sends the buildspec per build (`buildspecOverride`, `aws/codebuild_buildpacks.py`), so the
customer's build project and Terraform are untouched and a Dockerfile build keeps the project's
buildspec. The buildspec:

1. downloads `pack` at the pinned version (`shared/buildpacks.py`: `PACK_VERSION`, `PACK_URL`), runs
   `sha256sum -c` against the pinned `PACK_SHA256`, and only then unpacks it (no `curl | sh`);
2. pulls the Paketo builder and run image **by digest** (`BUILDER_IMAGE`, `RUN_IMAGE`), retrying with
   backoff;
3. runs `pack build "$LP_IMAGE" --builder <digest> --run-image <digest> --trust-builder
   --pull-policy if-not-present --clear-cache --env BPE_DEFAULT_PORT=$LP_PORT`, prints the detected
   languages first, then `docker push`es the same tag a Dockerfile build pushes;
4. removes `pack-cache-*` volumes afterwards.

Re-pinning: change the three values in `shared/buildpacks.py`, re-run
`PACK_BIN=... examples/buildpacks/prove.sh`, update the list of stacks in the same file.

### Source preflight and static sites

Before anything is uploaded or started, `plan_build` reads the fetched source (`api/builds/preflight.py`,
pure over file names plus `package.json` and `next.config.*`) and decides what it is. A tree it
cannot build is refused at deploy time with the exact fix, instead of failing inside a build
(the first real run, 2026-12-30, was a Node front-end with no server: `node-start` failed with
"could not find app in /workspace"). The same rules answer the new-application wizard (`preflight` in
the repository inspection, shown only when buildpacks are on and the repository has no Dockerfile).

| Source (context root) | Result |
|---|---|
| Dockerfile, strategy `auto`/`dockerfile` | Dockerfile build. A missing Dockerfile (any strategy, flag on or off) is refused up front |
| `package.json` with a `start` script (not a dev-server command) or `server`/`app`/`main`/`index` `.js/.cjs/.mjs` | Node server: the Node buildpack runs `npm start` or the file, as before |
| `package.json` with a `build` script and Vite, Create React App, Vue CLI, Astro, Gatsby, SvelteKit static adapter, Parcel, or Next with `output: 'export'`, and no server | Static site: built with `BP_NODE_RUN_SCRIPTS=build`, served by nginx |
| Angular with no server | Refused: its output folder cannot be known from the repository. Add a Dockerfile or a start script |
| other `package.json` (no start script, no server file, no known front-end) | Refused: `Add a "start" script to package.json that starts your server, or add a Dockerfile` |
| `requirements.txt` | Python: the `Procfile`, else a generated one (Flask, FastAPI, Django), else refused |
| `pyproject.toml` / `Pipfile` only, `composer.json` | Refused with the fix |
| `go.mod`, `pom.xml`, `build.gradle(.kts)`, `Gemfile` | As before |
| Next.js with `build` and `start` scripts | Built, then `npm start` |
| only `index.html` at the root | Static site served by nginx |
| anything else | `No supported language found ...` (hint `buildpacks_no_language`) |

A `start` script that only runs the dev server (`react-scripts start`, `vite`, `astro dev`, ...) does not
count as a server, so a Create React App project is served as a static build, not as its dev server.

A static build passes the pack arguments `--env BP_NODE_RUN_SCRIPTS=build --env BP_WEB_SERVER=nginx
--env BP_WEB_SERVER_ROOT=<dist|build|out|public|.> [--env BP_WEB_SERVER_ENABLE_PUSH_STATE=true for single-page
apps]` and `--buildpack paketo-buildpacks/environment-variables --buildpack paketo-buildpacks/web-servers`.
The pinned builder already contains `web-servers` 5.1.0 and `nginx` 1.5.1, so no builder change was needed.
The explicit order matters: observed with the builder's default order, the image's baked-in default port
(`BPE_DEFAULT_PORT`) is not seen by nginx and it listens on 8080 whatever the app's port is; with the
environment-variables buildpack first it listens on the configured port, and an explicit `PORT` still overrides.
The values travel in `LP_BP_ENV` / `LP_BP_ORDER` (fixed names and folder names chosen by the classifier, never
repository text) and the buildspec turns them into pack arguments.

Output folder: the framework default (`dist`, `build`, `out`, `public`) unless the project declares one that is
a plain folder name: Vite/Astro `outDir`, Vue CLI `outputDir`, SvelteKit `pages` in their config, Create React App
`BUILD_PATH` in `.env`, `.env.production` or the build script. A declared folder that is computed, absolute or
contains `..` is refused with the fix instead of serving an empty site.

Next.js: with `output: 'export'` it is a static site. Otherwise it needs `build` and `start` scripts; Launchpad then
runs `BP_NODE_RUN_SCRIPTS=build` with `NODE_ENV=production` (without it `next build` failed in the pinned builder with
"`<Html>` should not be imported outside of pages/_document") and starts it with `npm start`.

Python without a Procfile: a Flask, FastAPI or Django project gets a Procfile generated in the build input, from the
app object it finds (`app = Flask(...)`, `app = FastAPI(...)`, a `create_app()` factory, or `manage.py` plus
`<pkg>/wsgi.py`): `gunicorn module:app --bind 0.0.0.0:$PORT` or `uvicorn module:app --host 0.0.0.0 --port $PORT`.
The server (gunicorn, uvicorn) must already be in `requirements.txt`; if it is not, or no app object is found, the
deploy is refused with the line to add. A repository `Procfile` is never replaced. Poetry (`pyproject.toml`) and
Pipenv (`Pipfile`) without `requirements.txt` are refused with the `requirements.txt` fix (the builder has the
buildpacks, but that path has not been run). PHP (`composer.json`) is refused: the pinned builder has no PHP.

Versions: `engines.node`, `.nvmrc`, `.node-version`, `.python-version` and `runtime.txt` are checked against the
versions in the pinned builder (`NODE_VERSIONS`, `PYTHON_VERSIONS` in `shared/buildpacks.py`, read from the
`buildpack.toml` of node-engine 9.1.1 and cpython 1.20.2: Node 20, 22, 24, 26; Python 3.10 to 3.15). A request none of
them satisfies is refused and names the available lines. Ranges Launchpad cannot parse are let through. Re-read the two
lists when `BUILDER_IMAGE` changes.

Monorepos: the wizard looks one folder down. A repository with no marker at the root but a project in one
subfolder (`web/package.json`) is reported with that folder as `build_context`, the wizard fills the Build context field
(unless the user typed one), and the build reads that directory (`LP_CONTEXT_DIR`). A deploy with an empty build context
for such a repository is refused with `Set the build context to web`.

Limits: Preflight runs when the build starts, before the source is uploaded and before CodeBuild is called, not when the
deploy is queued. Gradle projects need nothing extra; wrapper-less builds use the builder's Gradle 8.10.

### Install, build and start commands

An application may set three optional single-line commands (`install_command`, `build_command`, `start_command`; at most
255 characters, no line breaks, quotes balanced) in Advanced settings of the new-application wizard and the edit sheet, or
through the API. They apply at the next deploy. What each means depends on how the image is built, and a command that
the build cannot honour is refused with the reason before anything is built, never ignored.

| | Dockerfile build | Buildpacks build |
|---|---|---|
| Start command | Replaces the image's `CMD` (the `ENTRYPOINT` stays). Split into an argument vector with shell quoting rules and passed as ECS `command`, Kubernetes container `args`, `docker run <image> <args>` on EC2 (each word quoted with `shlex.quote`), Cloud Run `args` and Container Apps `args`. No script Launchpad writes ever contains it unquoted | Written as the `web:` line of a `Procfile` in the build input (`LP_PROCFILE`), so the image itself starts the app; the runtime passes nothing |
| Build command | Not applicable (refused) | Node.js only: `npm run <script>`, `yarn <script>` or `pnpm run <script>`, where the script exists in `package.json`; it becomes `BP_NODE_RUN_SCRIPTS` (replacing the framework default `build`). Anything else is refused with how to turn it into a script |
| Install command | Not applicable (refused) | Node.js only, and only the command the Node buildpack already runs: `npm ci` with a `package-lock.json`, `yarn install` with a `yarn.lock`, `npm install` with neither. A different one is refused with the command that runs |

A Node.js project with neither a start script nor a server file (`server.js`, `app.js`, `main.js`, `index.js`) is not run by the
Node buildpack at all (it only runs what it can start), so with a Start command Launchpad writes a one-line placeholder
server file into the build input, named so that the command does not mention it; the Procfile starts the app. Proved with
pack: `examples/buildpacks/node-start-override`.

Other stacks (Python, Go, Java, Ruby, plain HTML) install and build on their own, so an install or build command is
refused for them: there is no Paketo setting that takes an arbitrary command.

Start command rules on buildpacks:

- A repository `Procfile` plus a Start command is refused, naming both fixes: neither silently wins.
- A Node.js repository with no start script, or a Python one whose app object Launchpad cannot find, is deployable once a Start
  command is set (the refusal says so and the failure card carries an action that opens the field). The framework-generated
  Python Procfile is replaced by the Start command.
- A front-end that would be served as a static site becomes a Node server when a Start command is set: its `build` script still
  runs (`BP_NODE_RUN_SCRIPTS=build`) and the nginx web server is dropped.
- A plain HTML site has no process, so a Start command is refused.
- A command that runs a script file (`./start.sh`, `sh start.sh`) needs the file in the build context, or the build is refused with the
  path. `./start.sh` without the executable bit builds with a warning in the build log and the wizard
  (`git update-index --chmod=+x start.sh`), because the container would fail with "permission denied". The build reads the file
  and its mode from the source tarball. The wizard's preflight runs before anyone types a command and sees only the file list, so
  these two checks happen when the build starts, not in the wizard.

Install and build commands need a builder that runs buildpacks (CodeBuild). On the Kubernetes and brokered builders they are
refused (`Install and Build commands need builds without a Dockerfile`), and the API refuses them for `build_strategy: dockerfile`
or while `BUILDPACKS_ENABLED` is off.

How the runtime knows which column of the table applies: a finished build records `build_method` in `Application.metadata`
(`buildpacks` or `dockerfile`), and `api/build_commands.py` `runtime_command` returns nothing for a buildpacks image. The runtime
follows the most recent build, so a rollback to an older image of the other method runs with the current build's behaviour:
a Dockerfile image rolled back after a buildpacks build gets no Start command override, and a buildpacks image rolled back after
a Dockerfile build gets the current Start command appended to its launcher.

The wizard's preflight reports `commands` (what runs by default), `overridable` (which of the three the detected stack
honours), `fixable_by` (`start_command` when a refusal goes away with a Start command) and `warnings`.

### Fix pull requests

Most refusals above end in "add this file" or "change this value". With `FIX_PULL_REQUESTS_ENABLED` the failure card and the
New application plan notice can open that change as a pull request in the user's own repository, after showing the exact
diff. The generators reuse these rules (`classify`, the supported version lists), so a fix is only offered when it makes the
preflight pass. Details, the generator list and the permission rules: `docs/SOURCE_PROVIDERS.md` (Fix pull requests).

### Port and start command

The image's default `PORT` is the application's configured port (`BPE_DEFAULT_PORT`, Paketo's
environment-variables buildpack). A `PORT` set on the running container (a Launchpad deploy, or an
app env var) overrides it. The start command is the buildpack's own (`npm start`, a Procfile `web:`
entry, the built Go binary, ...); a repository `Procfile` wins unless the application also sets a Start command, which is then refused (above). The proof below covers both
the baked-in default and an explicit `PORT`.

### Secrets and isolation

- No application environment variable is passed to the build. The only values are the five `LP_*`
  overrides; pack gets `BPE_DEFAULT_PORT` and nothing else, so nothing secret reaches the build log.
  There is no build-time marker on environment variables today, so nothing is forwarded until there is one.
- Each CodeBuild build starts a new Docker daemon and pack runs with `--clear-cache`; the project
  has no CodeBuild cache configured, so a build cannot read another app's layers.
- Image tags, ECR scanning on push and the lifecycle policy are the Dockerfile build's.

### Docker Hub rate limits

The builder (about 1.5 GB) and run image come from Docker Hub, which limits anonymous pulls per
IP address, and CodeBuild builds share addresses. The sample app's Dockerfile avoids this with ECR Public
base images; the Paketo builder has no ECR Public mirror that was checked. A mirror into the customer's ECR was
considered and not built: the infrastructure's one ECR repository carries a "keep the last 10 images"
lifecycle rule that would expire a mirror tag, and a separate repository needs new IAM grants and a
policy version bump. Instead the buildspec retries each pull 4 times (waits of 15, 30, 45 seconds)
and, when Docker Hub still refuses, the build fails with
`Docker Hub rate limit exceeded while pulling the buildpacks builder image ...` and the hint
`buildpacks_docker_hub_rate_limit` (deploy again in a few minutes, or add a Dockerfile that uses ECR Public images).

### Other targets

The build registry asks each backend (`BuildBackend.supports_buildpacks`). Only `codebuild` and the
demo `simulated` builder say yes (the simulated one never reads the repository, so a demo success proves nothing about detection). Choosing *Buildpacks* on Kubernetes (BYO/EKS BuildKit), Cloud Build or ACR Tasks fails with
`Buildpacks are not available on this target yet`, and an `auto` build there that finds no Dockerfile
adds the same sentence to the missing-Dockerfile error.

## Supported languages

Only stacks whose fixture (`examples/buildpacks/<name>`) was built with exactly the pinned pack,
builder and run image and then answered over HTTP are listed in `SUPPORTED_STACKS`:

| Language | Detected from (context root) | Fixture | Buildpacks that participated |
|---|---|---|---|
| Node.js | `package.json` | `examples/buildpacks/node` | node-engine, npm-install, npm-start |
| Python | `requirements.txt` | `examples/buildpacks/python` (with a `Procfile`) | cpython, pip, pip-install, python-start, procfile |
| Go | `go.mod` | `examples/buildpacks/go` | go-dist, go-mod-vendor, go-build |
| Java (Maven) | `pom.xml` | `examples/buildpacks/java` | maven, executable-jar |
| Ruby | `Gemfile` (with `Gemfile.lock`) | `examples/buildpacks/ruby` | mri, bundler, bundle-install, puma |

Paketo's builder detects more (and `builder-jammy-base` has no PHP at all); those are not claimed. Detection
reads these files at the build context root, so a monorepo sets the build context.

### Stack matrix

| Stack | Detected from | Start command | Port | Health path |
|---|---|---|---|---|
| Node server | `package.json` with `start`, or a `server`, `app`, `main` or `index` file (`.js`, `.cjs`, `.mjs`) | `npm start` or the file | `PORT` (image default is the app port) | `/` |
| Node static | see above | nginx | nginx listens on the app port (`PORT` overrides) | `/` |
| Plain HTML | `index.html` only | nginx | as above | `/` |
| Python | `requirements.txt` (+ `Procfile`, or Flask/FastAPI/Django) | the `Procfile` `web:` entry, or the generated one | `PORT` | `/` |
| Go | `go.mod` | the built binary | `PORT` | `/` |
| Java (Maven) | `pom.xml` | the executable jar | `PORT` | `/` |
| Java (Gradle) | `build.gradle` / `.kts` | the executable jar | `PORT` | `/` |
| Next.js server | `next` + `build`/`start` scripts | `npm start` | `PORT` | `/` |
| Ruby | `Gemfile` | puma | `PORT` | `/` |

Not supported: Poetry, Pipenv, PHP (not in `builder-jammy-base`), .NET.

## Proof

```bash
PACK_BIN=/path/to/pack-0.41.0 examples/buildpacks/prove.sh node python go
```

The script runs the buildspec's own pull and `pack build` commands (read from
`aws/codebuild_buildpacks.py`) for each fixture, starts the image, and checks the response on the
baked-in port and on an explicit `PORT`. Run 2026-12-29, pack 0.41.0, builder digest and run image digest as pinned in
`shared/buildpacks.py`: Python, Go, Java and Ruby on the shared test host; Node.js on a laptop, because
the test host's network resets connections to `nodejs.org`, where the Node engine buildpack downloads Node
from. All five answered on the baked-in default port and on an explicit `PORT`.

Static sites (2026-12-30, pack 0.41.0, same pins, laptop): `static-html`, `static-vite` (real Vite 5 build) and
`static-cra` (real react-scripts 5 build) built through the buildspec's own commands with the preflight's
settings, answered 200 on the baked-in port and on an explicit `PORT`, and a client-side route fell back to
`index.html` (200) for the two single-page apps and gave 404 for plain HTML. Re-run 2026-12-30 with the follow-up: `static-cra`, `static-html`, `node-index`, `python` (Procfile), `java-gradle`
(Gradle 8.10 from the builder, executable jar), `python-flask` (generated `gunicorn app:app` Procfile),
`python-fastapi` (generated `uvicorn main:app` Procfile), `next-server` (`next build` then `npm start`, with
`NODE_ENV=production`), `monorepo` (project in `web/`, built from that context), each answered 200 on the baked-in
and on an explicit `PORT`; `static-vite-outdir` (Vite `outDir: 'site'`, served from `site/`, SPA route 200) also passed. Earlier the same day: `node`, `go`, `java`, `static-vite`. Ruby was last proven 2026-12-29.
Reading only, not run: Poetry, Pipenv, PHP (refused by design), Django (the generated command is unit-tested, not built),
Python `create_app()` factories (unit-tested), `.nvmrc`/`engines` handling by the buildpack itself (Launchpad's own check
is unit-tested against the builder's version list).

Install, build and start commands (2026-12-30, pack 0.41.0, same pins; `examples/buildpacks/<name>/lp-commands.json` holds each
fixture's commands and `prove.sh` turns them into pack settings and a Procfile through the same preflight a deploy uses):
`python-gunicorn-override` (Flask in `web.py`, which the preflight cannot detect; Start command `gunicorn web:application --bind
0.0.0.0:$PORT`, shared test host), `node-start-override` (a `package.json` with no start script and no server file; Start command
`node src/web.js`, placeholder `server.js`), `node-start-wins` (a `start` script that serves the wrong text plus a Start command: the
Start command ran) and `node-build-command` (Install `npm install`, Build `npm run compile` as `BP_NODE_RUN_SCRIPTS=compile`, Start
`node dist/index.js`), the three Node fixtures on a laptop because the Node engine build failed on the test host's network. All
answered 200 on the baked-in port and on an explicit `PORT`. Without the placeholder the Node group does not detect
(`node-start` and `npm-start` fail) and the image has no `node`: that is why the placeholder exists. Not run: the Start command
on Go, Java and Ruby, a script file start (`./start.sh`), `yarn` and the install-command equivalence for `yarn.lock`, which are
unit-tested only.

Not claimed, because no fixture was built: .NET, PHP (not in `builder-jammy-base`), Poetry and
Pipenv Python projects, and anything Paketo's builder might detect by other files. A repository with one
of those but no marker above fails with the no-supported-language message and the Dockerfile suggestion.

## Not verified

- No build has run in a real CodeBuild project or any customer account.
- CodeBuild accepting `buildspecOverride` with this project shape (`NO_SOURCE`) is documented behaviour
  but unexercised here; the stubbed tests only check the call arguments.
- CodeBuild's x86_64 image and Docker version, and the Medium compute type's disk, against the builder (5 GB unpacked, 1.5 GB to pull). Every build starts a fresh daemon, so each one pulls the builder and run image first; expect a few minutes before `pack` starts.
- Builds of the Kubernetes and brokered backends: refused by design.
