import logging

from shared.enums.user_role import UserRole

logger = logging.getLogger(__name__)


class InfrastructurePermissions:
    @staticmethod
    def get_user_role(infrastructure, user_id):
        if str(infrastructure.user_id) == str(user_id):
            return UserRole.SUPER_ADMIN
        from api.models.infrastructure_user_role import InfrastructureUserRole
        entry = InfrastructureUserRole.objects.filter(
            infrastructure=infrastructure, user_id=user_id
        ).first()
        if entry is not None:
            if entry.role == UserRole.SUPER_ADMIN:
                return UserRole.ADMIN
            return entry.role or UserRole.USER
        if infrastructure.invited_users.filter(id=user_id).exists():
            return UserRole.USER
        return None

    @staticmethod
    def can_create_application(infrastructure, user_id):
        return InfrastructurePermissions.get_user_role(infrastructure, user_id) in [UserRole.SUPER_ADMIN, UserRole.ADMIN]

    @staticmethod
    def can_update_application(infrastructure, user_id):
        return InfrastructurePermissions.get_user_role(infrastructure, user_id) in [UserRole.SUPER_ADMIN, UserRole.ADMIN]

    @staticmethod
    def can_attach_database(infrastructure, user_id):
        return InfrastructurePermissions.get_user_role(infrastructure, user_id) in [UserRole.SUPER_ADMIN, UserRole.ADMIN]

    @staticmethod
    def can_delete_application(infrastructure, user_id):
        return InfrastructurePermissions.get_user_role(infrastructure, user_id) in [UserRole.SUPER_ADMIN, UserRole.ADMIN]

    @staticmethod
    def can_view_application(infrastructure, user_id):
        return InfrastructurePermissions.get_user_role(infrastructure, user_id) is not None

    @staticmethod
    def can_update_infrastructure(infrastructure, user_id):
        return InfrastructurePermissions.get_user_role(infrastructure, user_id) == UserRole.SUPER_ADMIN

    @staticmethod
    def can_delete_infrastructure(infrastructure, user_id):
        return InfrastructurePermissions.get_user_role(infrastructure, user_id) == UserRole.SUPER_ADMIN

    @staticmethod
    def can_invite_users(infrastructure, user_id):
        return InfrastructurePermissions.get_user_role(infrastructure, user_id) == UserRole.SUPER_ADMIN
