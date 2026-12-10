from shared.enums.org_role import OrgRole

ORG_CREATED_ROUTING_KEY = "org.created"
ORG_MEMBERSHIP_CHANGED_ROUTING_KEY = "org.membership.changed"
ORG_MEMBERSHIP_REMOVED_ROUTING_KEY = "org.membership.removed"
ORG_INVITATION_ACCEPTED_ROUTING_KEY = "org.invitation.accepted"

ROLE_CARRYING_ROUTING_KEYS = (ORG_MEMBERSHIP_CHANGED_ROUTING_KEY, ORG_INVITATION_ACCEPTED_ROUTING_KEY)


def find_rejection(routing_key, payload):
    organization_id = payload.get("organization_id")
    version = payload.get("version")

    if not organization_id or not isinstance(version, int):
        return (
            "org event missing/invalid organization_id or version — discarding",
            {"routing_key": routing_key, "payload": payload},
        )

    account_id = payload.get("account_id")

    if routing_key == ORG_CREATED_ROUTING_KEY:
        if not payload.get("owner_account_id"):
            return (
                "org.created missing owner_account_id — discarding",
                {"organization_id": organization_id},
            )
    elif routing_key in ROLE_CARRYING_ROUTING_KEYS:
        role = payload.get("role")
        previous_owner_version = payload.get("previous_owner_version")
        if previous_owner_version is not None and not isinstance(previous_owner_version, int):
            return (
                "org membership event carries a non-integer previous_owner_version — discarding",
                {"organization_id": organization_id},
            )
        if not account_id or role not in OrgRole.values:
            return (
                "org membership event missing account_id or carries an unrecognized role — discarding",
                {"organization_id": organization_id, "role": role},
            )
    elif routing_key == ORG_MEMBERSHIP_REMOVED_ROUTING_KEY:
        if not account_id:
            return (
                "org.membership.removed missing account_id — discarding",
                {"organization_id": organization_id},
            )
    else:
        return (
            "unrecognized org.events routing key — discarding",
            {"routing_key": routing_key},
        )
    return None
