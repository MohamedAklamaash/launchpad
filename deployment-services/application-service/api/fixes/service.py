"""Listing the fixes that apply to a repository, and raising one as a pull request in it.

The proposal a user confirms is never trusted back from the client: it is regenerated from the
repository's current files at the moment of the request, so the pull request holds exactly what a fresh
preview would show. The branch is `launchpad/fix-<id>`, created new from the target branch's head and
only ever moved forward; the target branch itself is never written."""
import logging
import re
from dataclasses import dataclass, replace

from django.conf import settings
from shared.ratelimit.quota import QuotaRule, charge

from api.fixes.diff import proposal_dict
from api.fixes.model import FixProposal
from api.fixes.registry import propose_all
from api.sources.changes.common import fix_branch
from api.sources.port import (
    ChangeAccess,
    ChangeTarget,
    PullRequestLink,
    RepoRef,
    SourceLookupError,
    SourceProvider,
)

audit_logger = logging.getLogger("audit.fix_pull_requests")

_FIX_ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_FIX_ID = 48


_REFUSED_STATUS = {"source_not_connected": 409, "source_token_invalid": 409, "repo_not_found": 404}


class FixRefused(SourceLookupError):
    """The stored credential cannot raise this pull request; `access` says why and how to fix it."""

    def __init__(self, access: ChangeAccess):
        reason = access.reason or "fix_no_push_access"
        super().__init__(reason, access.message or "Launchpad cannot push to this repository.", _REFUSED_STATUS.get(reason, 403))
        self.access = access


@dataclass(frozen=True)
class FixTarget:
    provider: SourceProvider
    user: object
    repo: RepoRef
    branch: str
    build_context: str = ""
    application: object | None = None

    @property
    def change(self) -> ChangeTarget:
        return ChangeTarget(self.user, self.repo, self.branch)


_CONTEXT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]*(/[A-Za-z0-9_][A-Za-z0-9._-]*)*$")


def _clean_context(raw: str | None) -> str:
    value = (raw or "").strip().strip("/")
    if value and (not _CONTEXT.match(value) or ".." in value.split("/")):
        raise SourceLookupError("invalid_build_context", "The build context must be a plain folder path inside the repository.", 400)
    return value


def target_for_application(provider: SourceProvider, user, application) -> FixTarget:
    repo = provider.parse_repo(application.project_remote_url)
    return FixTarget(provider, user, repo, application.project_branch or "", _clean_context(application.build_context), application)


def target_for_repository(provider: SourceProvider, user, remote_url: str, branch: str, build_context: str) -> FixTarget:
    return FixTarget(provider, user, provider.parse_repo(remote_url), branch or "", _clean_context(build_context))


def _access(target: FixTarget) -> ChangeAccess:
    try:
        return target.provider.change_access(target.change)
    except SourceLookupError as e:
        return ChangeAccess(False, reason=e.code, message=str(e))


def _proposals(target: FixTarget):
    tree = target.provider.read_source_tree(target.change)
    return tree, propose_all(tree, target.build_context, target.provider.can_set_file_mode)


def _access_dict(access: ChangeAccess) -> dict:
    return {"can_write": access.can_write, "identity": access.identity, "reason": access.reason,
            "message": access.message, "reconnect": access.reconnect}


def list_proposals(target: FixTarget) -> dict:
    """{provider, repository, branch, proposals, access}; `access` is what the dialog shows beside the diff."""
    provider = target.provider
    if not provider.can_propose_changes:
        return {"provider": provider.id, "provider_label": provider.label, "proposals": [], "access": None, "supported": False}
    tree, proposals = _proposals(target)
    return {
        "supported": True, "provider": provider.id, "provider_label": provider.label, "request_noun": provider.change_request_noun, "repository": target.repo.path,
        "branch": tree.branch, "build_context": target.build_context, "proposals": [proposal_dict(p) for p in proposals],
        "access": _access_dict(_access(target)), "redeploy": redeploy_note(target.application),
    }


def redeploy_note(application) -> str:
    if application is None:
        return "after_merge_deploy"
    watching = bool(application.github_webhook_secret) and not application.auto_deploy_paused
    return "auto_deploy" if watching else "manual_redeploy"


def _find(proposals: list[FixProposal], fix_id: str) -> FixProposal:
    for proposal in proposals:
        if proposal.id == fix_id:
            return proposal
    raise SourceLookupError("fix_not_applicable", "This fix no longer applies: the repository has changed. Reload the list.", 409)


def _charge(user_id) -> None:
    rule = QuotaRule("fix_pull_request", "user", settings.FIX_PULL_REQUESTS_PER_USER_PER_HOUR, "pull requests")
    charge([rule], {"user": user_id})


def _pull_request_text(provider: SourceProvider, proposal: FixProposal, identity: str) -> tuple[str, str]:
    paths = "\n".join(f"- `{f.path}`" + (" (executable bit)" if f.content is None else "") for f in proposal.files)
    body = (
        f"{proposal.explanation}\n\nFiles in this pull request:\n{paths}\n\n"
        f"Opened by Launchpad on behalf of {identity or 'the connected account'}, at their request. "
        "Nothing else in the repository was changed. Review it like any other pull request, and close it if you do not want it."
    )
    return proposal.title, body


def open_pull_request(target: FixTarget, fix_id: str) -> tuple[PullRequestLink, FixProposal]:
    """Raises FixRefused (cannot write), SourceLookupError (fix gone, branch taken, provider refusal) or
    QuotaExceeded. An already-open pull request for this fix is returned with `created` False."""
    provider = target.provider
    if not _FIX_ID.match(fix_id) or len(fix_id) > MAX_FIX_ID:
        raise SourceLookupError("fix_not_found", "Unknown fix.", 404)
    access = _access(target)
    if not access.can_write:
        raise FixRefused(access)
    tree, proposals = _proposals(target)
    proposal = _find(proposals, fix_id)
    change, branch = replace(target.change, branch=tree.branch), fix_branch(fix_id)
    existing = provider.find_fix_pull_request(change, branch)
    if existing is not None:
        return existing, proposal
    if provider.branch_exists(change, branch):
        raise SourceLookupError(
            "fix_branch_exists", f"A branch named {branch} already exists without an open pull request. Delete it, then try again.", 409,
        )
    _charge(target.user.id)
    link = _push(provider, change, branch, tree.head_sha, proposal, access.identity)
    audit(target, fix_id, link)
    return link, proposal


def _push(provider, change, branch, head_sha, proposal, identity) -> PullRequestLink:
    title, body = _pull_request_text(provider, proposal, identity)
    provider.create_branch(change, branch, head_sha)
    try:
        provider.commit_files(change, branch, head_sha, proposal.files, f"{title}\n\nProposed by Launchpad.")
        return provider.create_pull_request(change, branch, title, body)
    except Exception:
        provider.delete_branch(change, branch)
        raise


def audit(target: FixTarget, fix_id: str, link: PullRequestLink) -> None:
    audit_logger.info(
        "fix pull request opened",
        extra={
            "user_id": str(target.user.id), "provider": target.provider.id, "repository": target.repo.path,
            "fix_id": fix_id, "pull_request_url": link.url, "pr_created": link.created,
            "application_id": str(target.application.id) if target.application is not None else None,
        },
    )
