from shared.messaging.org_events import OrgEventConsumer as SharedOrgEventConsumer

from api.common.env.application import app_config
from api.repositories.organization import OrganizationRepository
from api.services.org_permissions import OrgPermissions


class OrgEventConsumer(SharedOrgEventConsumer):
    QUEUE_NAME = "payment-service.org-events"
    repository_class = OrganizationRepository
    permissions = OrgPermissions

    def __init__(self):
        super().__init__(app_config.rabbitmq_url)
