"""Safe actions on resources the inventory already discovers (docs/INVENTORY_ACTIONS.md).

One ActionPort per provider turns a small, per-resource-type catalog of actions into real calls in
the customer's account. Nothing outside the port names a provider or a resource type: the service
authorizes, audits and invalidates the snapshot; the dashboard renders whatever catalog the API
returns.

Rules every port follows:
- the catalog is data (ActionSpec): what it does, which kinds it applies to, the plain-language
  consequence, whether the user must type the resource's name, and which provider actions it needs;
- before any change the port re-reads the resource live (its tags and state), never the cached
  snapshot, and refuses a resource Launchpad manages (managed tags) for every action;
- idempotent by state: an action whose result already holds answers outcome `already`;
- "not allowed" is a typed refusal with a code, never a bare provider error.
"""
from __future__ import annotations

from dataclasses import dataclass, field

OUTCOME_DONE = "done"
OUTCOME_ALREADY = "already"

REASON_MANAGED = (
    "Launchpad manages this resource, so it cannot be changed here. "
    "Change it from its application or infrastructure page."
)

MAX_TAG_EDITS = 20
MAX_TAG_KEY_LENGTH = 128
MAX_TAG_VALUE_LENGTH = 256


class ActionError(Exception):
    """Base class: `code` is the machine-readable reason the dashboard switches on."""

    code = "action_failed"
    http_status = 502

    def __init__(self, message, *, needs=()):
        super().__init__(message)
        self.needs = tuple(needs)


class ActionInvalid(ActionError):
    code = "invalid"
    http_status = 400


class ActionRefused(ActionError):
    """The resource is in a state, or owned by Launchpad, such that this action must not run."""

    code = "refused"
    http_status = 409

    def __init__(self, message, *, code=None, needs=()):
        super().__init__(message, needs=needs)
        if code:
            self.code = code


class ActionGrantMissing(ActionError):
    """The role in the customer's account was refused the call (policy out of date, or a boundary
    such as an SCP): the dashboard points at Refresh policy."""

    code = "grant_missing"
    http_status = 403


class ActionNotSupported(ActionError):
    code = "actions_unavailable"
    http_status = 409


@dataclass(frozen=True)
class ActionSpec:
    id: str
    label: str
    kinds: tuple
    title: str
    # Plain words, shown in the confirmation dialog. {name} is the resource's display name.
    consequence: str
    destructive: bool = False
    # The user must type the resource's name (or id) to enable the confirm button.
    typed_confirmation: bool = False
    # Provider actions the role needs (shown with "Allow actions: refresh policy").
    needs: tuple = ()

    def to_dict(self) -> dict:
        return {
            "id": self.id, "label": self.label, "title": self.title, "consequence": self.consequence,
            "destructive": self.destructive, "typed_confirmation": self.typed_confirmation,
            "kinds": list(self.kinds), "needs": list(self.needs),
        }


@dataclass(frozen=True)
class ActionRequest:
    action: str
    kind: str
    resource_id: str
    region: str | None = None
    confirm_name: str = ""
    tags_set: dict = field(default_factory=dict)
    tags_remove: tuple = ()


@dataclass(frozen=True)
class ActionResult:
    outcome: str
    message: str
    name: str = ""
    status: str | None = None


@dataclass(frozen=True)
class Availability:
    """One action's state on one row, for the drawer: enabled, or disabled with the reason."""

    id: str
    enabled: bool = True
    reason: str | None = None

    def to_dict(self) -> dict:
        return {"id": self.id, "enabled": self.enabled, "reason": self.reason}


def validate_tag_edits(tags_set, tags_remove, *, reserved) -> tuple[dict, tuple]:
    """Checks every provider shares: bounded counts and lengths, no reserved key (`reserved(key)`
    says whether it is provider-owned or Launchpad-owned)."""
    if not isinstance(tags_set, dict):
        raise ActionInvalid("tags must be an object of key to value")
    if not isinstance(tags_remove, (list, tuple)):
        raise ActionInvalid("remove_tags must be a list of keys")
    cleaned = {}
    for key, value in tags_set.items():
        key = str(key).strip()
        value = "" if value is None else str(value)
        if not key:
            raise ActionInvalid("A tag key cannot be empty.")
        cleaned[key] = value
    removals = tuple(dict.fromkeys(str(k).strip() for k in tags_remove if str(k).strip()))
    if not cleaned and not removals:
        raise ActionInvalid("Add, change or remove at least one tag.")
    if len(cleaned) + len(removals) > MAX_TAG_EDITS:
        raise ActionInvalid(f"Change at most {MAX_TAG_EDITS} tags at a time.")
    overlap = set(cleaned) & set(removals)
    if overlap:
        raise ActionInvalid(f"Tag {min(overlap)!r} is both set and removed.")
    for key, value in cleaned.items():
        if len(key) > MAX_TAG_KEY_LENGTH:
            raise ActionInvalid(f"Tag keys can be at most {MAX_TAG_KEY_LENGTH} characters.")
        if len(value) > MAX_TAG_VALUE_LENGTH:
            raise ActionInvalid(f"Tag values can be at most {MAX_TAG_VALUE_LENGTH} characters.")
    for key in (*cleaned, *removals):
        if reserved(key):
            raise ActionInvalid(
                f"The tag {key!r} is reserved: Launchpad and the cloud use it, so it cannot be set or removed here."
            )
    return cleaned, removals


class ActionPort:
    """What a provider implements. The service authenticates (adapter.action_credentials) and
    passes the provider-neutral credentials dict in; the port never stores or logs it."""

    provider_id: str | None = None

    def catalog(self) -> tuple:
        return ()

    def spec(self, action_id, kind) -> ActionSpec | None:
        return next((s for s in self.catalog() if s.id == action_id and kind in s.kinds), None)

    def availability(self, item) -> list:
        """The actions that exist for this row (from the cached snapshot), each enabled or
        disabled with a reason. Advisory: perform() decides from a live read."""
        return []

    def needed_actions(self) -> tuple:
        return tuple(dict.fromkeys(a for s in self.catalog() for a in s.needs))

    def check_request(self, request: ActionRequest, item) -> ActionRequest:
        """Validate the request against the cached row before any credential is opened; returns
        the (possibly normalized) request. Raises ActionInvalid / ActionRefused."""
        return request

    def perform(self, credentials: dict, request: ActionRequest) -> ActionResult:
        raise ActionNotSupported("This provider has no actions yet.")

    def demo_effect(self, item, request: ActionRequest):
        """Demo deployments: the row after the action (None when the row is gone)."""
        return item
