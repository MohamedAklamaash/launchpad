from django.core.exceptions import ValidationError
from rest_framework import status
from rest_framework.response import Response

from api.models.infrastructure import Infrastructure
from api.services.org_authz import Capability, get_infra_with_capability, orgs_enabled


def billing_denied(request, user, infra_id):
    not_found = Response({'error': 'Infrastructure not found'}, status=status.HTTP_404_NOT_FOUND)
    if not orgs_enabled():
        try:
            owned = Infrastructure.objects.filter(id=infra_id, user_id=user.id).exists()
        except (ValidationError, ValueError, TypeError):
            owned = False
        return None if owned else not_found
    try:
        get_infra_with_capability(request.user, infra_id, Capability.BILLING)
    except LookupError:
        return not_found
    except PermissionError:
        return Response({'error': 'Only the organization owner can manage billing'}, status=status.HTTP_403_FORBIDDEN)
    return None
