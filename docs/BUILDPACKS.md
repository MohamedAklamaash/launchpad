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
- `Application.build_command`, `start_command` and `install_command` exist on the model but nothing reads them.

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

### Port and start command

The image's default `PORT` is the application's configured port (`BPE_DEFAULT_PORT`, Paketo's
environment-variables buildpack). A `PORT` set on the running container (a Launchpad deploy, or an
app env var) overrides it. The start command is the buildpack's own (`npm start`, a Procfile `web:`
entry, the built Go binary, ...); a repository `Procfile` wins. The proof below covers both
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

Not claimed, because no fixture was built: .NET, PHP (not in `builder-jammy-base`), Gradle, Poetry and
Pipenv Python projects, and anything Paketo's builder might detect by other files. A repository with one
of those but no marker above fails with the no-supported-language message and the Dockerfile suggestion.

## Not verified

- No build has run in a real CodeBuild project or any customer account.
- CodeBuild accepting `buildspecOverride` with this project shape (`NO_SOURCE`) is documented behaviour
  but unexercised here; the stubbed tests only check the call arguments.
- CodeBuild's x86_64 image and Docker version, and the Medium compute type's disk, against the builder (5 GB unpacked, 1.5 GB to pull). Every build starts a fresh daemon, so each one pulls the builder and run image first; expect a few minutes before `pack` starts.
- Builds of the Kubernetes and brokered backends: refused by design.
