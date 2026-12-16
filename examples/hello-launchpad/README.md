# hello-launchpad

The smallest app that goes through every Launchpad stage: a one-file Python web
server with the standard library only, no dependencies and no database. It is the app
for the first real run (`docs/REAL_RUN.md`).

It already fits what Launchpad's ECS deploy expects:

| Launchpad expects | This app |
|---|---|
| A `Dockerfile` at the repository root (the default build context and path) | `Dockerfile` |
| A server on the application's port, 8080 by default (the nginx sidecar also probes 8000, 3000, 5000, 4000) | listens on `$PORT`, default `8080` |
| Binds `0.0.0.0`, not `127.0.0.1` | yes |
| `GET /` answers 200–499 (ALB health check) | 200 |
| Works under a `/<app-name>/` path prefix (path routing strips it, but links must be relative) | relative links only |
| No Docker Hub pulls (anonymous pulls are rate-limited in shared build IPs) | base image from ECR Public |

## Put it in your GitHub account

Launchpad builds from a GitHub repository your GitHub sign-in can read, so
copy this folder into a new repository:

```bash
cp -r examples/hello-launchpad /tmp/hello-launchpad && cd /tmp/hello-launchpad
git init -b main && git add . && git commit -m "hello-launchpad"
gh repo create hello-launchpad --private --source . --push   # or create it on github.com and push
```

## Deploy it

In the dashboard: **New application**, pick the repository, branch `main`, port `8080`,
the smallest CPU and memory, no database. Optionally add an environment variable
`APP_MESSAGE=Hello from my own AWS account` to show configuration reaching the container.

## Show a redeploy and a rollback

0. Once, turn on auto-deploy: on the application page, **Auto-deploy on push → Generate
   webhook secret**. In GitHub, open the repository's **Settings → Webhooks → Add webhook**,
   paste the Webhook URL and the secret, set the content type to `application/json`, and
   keep "Just the push event".
1. Edit `VERSION = "v1"` to `"v2"` in `app.py`, commit and push. The webhook starts a new
   build and deploy; the page shows `v2`.
2. Roll back to the previous deployment from the application's deployment history. The page
   shows `v1` again without a rebuild.

## Run it locally

```bash
python3 app.py                       # http://localhost:8080
docker build -t hello-launchpad . && docker run --rm -p 8080:8080 hello-launchpad
```
