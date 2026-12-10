import logging

from api.models.application import Application

logger = logging.getLogger(__name__)


class InfrastructureValidation:
    @staticmethod
    def can_delete_infrastructure(infra_id):
        app_count = Application.objects.filter(infrastructure_id=infra_id).count()
        
        if app_count > 0:
            return False, f"Cannot delete infrastructure. {app_count} application(s) still exist. Delete all applications first."
        
        return True, None
    
    @staticmethod
    def get_infrastructure_apps_count(infra_id):
        return Application.objects.filter(infrastructure_id=infra_id).count()
