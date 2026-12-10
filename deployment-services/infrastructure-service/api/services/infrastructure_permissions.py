import logging

logger = logging.getLogger(__name__)


class InfrastructurePermissions:
    @staticmethod
    def is_super_admin(infrastructure, user_id):
        return str(infrastructure.user_id) == str(user_id)
    
    @staticmethod
    def can_update_infrastructure(infrastructure, user_id):
        return InfrastructurePermissions.is_super_admin(infrastructure, user_id)
    
    @staticmethod
    def can_delete_infrastructure(infrastructure, user_id):
        return InfrastructurePermissions.is_super_admin(infrastructure, user_id)
