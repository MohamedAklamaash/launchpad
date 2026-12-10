from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RequestedRole(str, Enum):
    owner = "owner"
    admin = "admin"
    developer = "developer"
    viewer = "viewer"


class AuditAction(str, Enum):
    organization_created = "organization.created"
    organization_renamed = "organization.renamed"
    membership_added = "membership.added"
    membership_revived = "membership.revived"
    membership_role_changed = "membership.role_changed"
    membership_removed = "membership.removed"
    membership_ownership_demoted = "membership.ownership_demoted"
    membership_ownership_promoted = "membership.ownership_promoted"
    invitation_issued = "invitation.issued"
    invitation_accepted = "invitation.accepted"
    invitation_revoked = "invitation.revoked"


class CreateInvitationBody(BaseModel):
    email: str = Field(max_length=254, example="teammate@example.com")
    role: RequestedRole = Field(
        description="owner is always refused (409) by auth-service; nobody is invited as owner.")


class AcceptInvitationBody(BaseModel):
    token: str = Field(min_length=43, max_length=43, pattern=r"^[A-Za-z0-9_-]{43}$")


class OrganizationNameBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200, description="Sanitized by auth-service.")


class ChangeMemberRoleBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: RequestedRole = Field(
        description="owner is always refused (409) by auth-service; ownership moves only by "
                    "transfer.")


class TransferOwnershipBody(BaseModel):
    new_owner_account_id: UUID = Field(description="Account id of an active member to make owner.")
