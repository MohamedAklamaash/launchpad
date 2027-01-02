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

    code = "action_failed"
    http_status = 502

    def __init__(self, message, *, needs=()):
        super().__init__(message)
        self.needs = tuple(needs)


class ActionInvalid(ActionError):
    code = "invalid"
    http_status = 400


class ActionRefused(ActionError):

    code = "refused"
    http_status = 409

    def __init__(self, message, *, code=None, needs=()):
        super().__init__(message, needs=needs)
        if code:
            self.code = code


class ActionGrantMissing(ActionError):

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
    consequence: str
    destructive: bool = False
    typed_confirmation: bool = False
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

    id: str
    enabled: bool = True
    reason: str | None = None

    def to_dict(self) -> dict:
        return {"id": self.id, "enabled": self.enabled, "reason": self.reason}


def validate_tag_edits(tags_set, tags_remove, *, reserved) -> tuple[dict, tuple]:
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

    provider_id: str | None = None

    def catalog(self) -> tuple:
        return ()

    def spec(self, action_id, kind) -> ActionSpec | None:
        return next((s for s in self.catalog() if s.id == action_id and kind in s.kinds), None)

    def availability(self, item) -> list:
        return []

    def needed_actions(self) -> tuple:
        return tuple(dict.fromkeys(a for s in self.catalog() for a in s.needs))

    def check_request(self, request: ActionRequest, item) -> ActionRequest:
        return request

    def perform(self, credentials: dict, request: ActionRequest) -> ActionResult:
        raise ActionNotSupported("This provider has no actions yet.")

    def demo_effect(self, item, request: ActionRequest):
        return item
