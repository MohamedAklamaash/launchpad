"""Fix pull requests on a demo deployment: a made-up repository tree per sample repository, and a pull
request link nothing was pushed for. Nothing here reaches a provider."""
import json
from dataclasses import replace

from api.fixes.model import MODE_FILE, SourceTree
from api.sources.port import ChangeAccess, ChangeTarget, PullRequestLink

DEMO_SHA = "d" * 40
_OPEN: dict[tuple[str, str, str, str], PullRequestLink] = {}

_STOREFRONT = json.dumps({"name": "storefront", "main": "server.js", "dependencies": {"express": "^4.19.0"}}, indent=2) + "\n"
_ORDERS = {"requirements.txt": "flask==3.0.3\n", "app.py": "from flask import Flask\napp = Flask(__name__)\n"}
_SAMPLES = {
    "storefront": {"package.json": _STOREFRONT, "server.js": "require('express')().listen(process.env.PORT)\n"},
    "orders-api": _ORDERS,
    "hello-launchpad": {"Dockerfile": "FROM node:22-alpine\nCMD [\"./start.sh\"]\n", "start.sh": "#!/bin/sh\nexec node server.js\n"},
}


def tree(target: ChangeTarget) -> SourceTree:
    name = target.repo.path.rsplit("/", 1)[-1]
    files = _SAMPLES.get(name, {"index.html": "<h1>Hello from Launchpad</h1>\n"})
    modes = {p: MODE_FILE for p in files}
    return SourceTree(frozenset(files), files.get, modes, DEMO_SHA, target.branch or "main")


def access() -> ChangeAccess:
    return ChangeAccess(can_write=True, identity="demo-user")


def _key(target: ChangeTarget, branch: str) -> tuple[str, str, str, str]:
    return (str(getattr(target.user, "id", "")), target.repo.base_url, target.repo.path, branch)


def find(target: ChangeTarget, branch: str) -> PullRequestLink | None:
    link = _OPEN.get(_key(target, branch))
    return replace(link, created=False) if link else None


def open_request(target: ChangeTarget, branch: str, url_for) -> PullRequestLink:
    link = PullRequestLink(len(_OPEN) + 1, url_for(target.repo, len(_OPEN) + 1))
    _OPEN[_key(target, branch)] = link
    return link
