import uuid

ORG_NAMESPACE = uuid.UUID("4c900569-d11e-46e2-b34c-cd677a57ca73")


def personal_org_id(legacy_user_id) -> uuid.UUID:
    canonical = str(uuid.UUID(str(legacy_user_id)))
    return uuid.uuid5(ORG_NAMESPACE, canonical)
