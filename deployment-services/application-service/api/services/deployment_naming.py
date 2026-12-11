from shared.aws.app_security_group import (
    app_security_group_name,
)

from api.common.naming import app_slug as _slug
from api.models import Application, Environment


class DeploymentNamingMixin:
    def _get_app_sg_name(self, application: Application) -> str:
        return app_security_group_name(application.infrastructure_id)

    def _base_domain(self) -> str:
        from django.conf import settings
        return settings.PLATFORM_BASE_DOMAIN

    def _generate_deployment_url(self, application: Application, environment: Environment):
        if environment.app_domain:
            return f"https://{environment.app_domain}/{_slug(application.name)}"
        return f"http://{environment.alb_dns}/{_slug(application.name)}"
