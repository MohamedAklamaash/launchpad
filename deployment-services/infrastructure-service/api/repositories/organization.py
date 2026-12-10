from api.models.membership import Membership
from api.models.organization import Organization
from django.utils import timezone
from shared.enums.org_role import OrgRole


class PendingOrganization(Exception):
    def __init__(self, organization_id):
        self.organization_id = organization_id
        super().__init__(f"organization not yet materialized: {organization_id}")


class OrganizationRepository:
    def apply_org_created(self, organization_id, owner_account_id, version: int):
        before = self._owner_of(organization_id)
        self._upsert_organization(organization_id, owner_account_id, version)
        applied = self._upsert_membership(organization_id, owner_account_id, OrgRole.OWNER, version)
        demoted = self._demote_displaced_owners(organization_id, owner_account_id) if applied else []
        self._sync_owner_account(organization_id)
        self._flag_infrastructures_if_owner_moved(organization_id, before)
        return demoted

    def upsert_membership(
        self, organization_id, account_id, role: str, version: int,
        previous_owner_account_id=None, previous_owner_version=None,
    ):
        if not Organization.objects.filter(id=organization_id).exists():
            raise PendingOrganization(organization_id)
        before = self._owner_of(organization_id)
        applied = self._upsert_membership(organization_id, account_id, role, version)
        demoted = []
        if applied and role == OrgRole.OWNER:
            demoted = self._demote_displaced_owners(
                organization_id, account_id, previous_owner_account_id, previous_owner_version,
            )
        self._sync_owner_account(organization_id)
        self._flag_infrastructures_if_owner_moved(organization_id, before)
        return demoted

    def remove_membership(self, organization_id, account_id, version: int):
        if not Organization.objects.filter(id=organization_id).exists():
            raise PendingOrganization(organization_id)
        Membership.objects.filter(
            organization_id=organization_id, account_id=account_id, version__lt=version,
        ).update(removed_at=timezone.now(), version=version)
        self._sync_owner_account(organization_id)

    @staticmethod
    def _owner_of(organization_id):
        return Organization.objects.filter(id=organization_id).values_list(
            "owner_account_id", flat=True,
        ).first()

    def _flag_infrastructures_if_owner_moved(self, organization_id, before):
        after = self._owner_of(organization_id)
        if before is None or before == after:
            return
        from api.models.infrastructure import Infrastructure

        Infrastructure.objects.filter(organization_id=organization_id).update(
            created_by_non_owner_under_orgs=True,
        )

    @staticmethod
    def _demote_displaced_owners(
        organization_id, new_owner_account_id, previous_owner_account_id=None,
        previous_owner_version=None,
    ):
        demoted = []
        if (
            previous_owner_account_id
            and previous_owner_version is not None
            and str(previous_owner_account_id) != str(new_owner_account_id)
        ):
            changed = Membership.objects.filter(
                organization_id=organization_id, account_id=previous_owner_account_id,
                version__lt=previous_owner_version,
            ).update(role=OrgRole.ADMIN, version=previous_owner_version)
            if changed:
                demoted.append(str(previous_owner_account_id))
        others = list(
            Membership.objects.active()
            .filter(organization_id=organization_id, role=OrgRole.OWNER)
            .exclude(account_id=new_owner_account_id)
            .values_list("account_id", flat=True)
        )
        if others:
            Membership.objects.active().filter(
                organization_id=organization_id, account_id__in=others,
            ).update(role=OrgRole.ADMIN)
            demoted.extend(str(a) for a in others)
        return demoted

    @staticmethod
    def _sync_owner_account(organization_id):
        owners = list(
            Membership.objects.active()
            .filter(organization_id=organization_id, role=OrgRole.OWNER)
            .values_list("account_id", flat=True)[:2]
        )
        if len(owners) == 1:
            Organization.objects.filter(pk=organization_id).exclude(
                owner_account_id=owners[0],
            ).update(owner_account_id=owners[0])

    @staticmethod
    def _upsert_organization(organization_id, owner_account_id, version: int):
        org, created = Organization.objects.get_or_create(
            id=organization_id,
            defaults={"owner_account_id": owner_account_id, "version": version},
        )
        if not created:
            Organization.objects.filter(pk=org.pk, version__lt=version).update(
                owner_account_id=owner_account_id, version=version,
            )

    @staticmethod
    def _upsert_membership(organization_id, account_id, role: str, version: int):
        membership, created = Membership.objects.get_or_create(
            organization_id=organization_id, account_id=account_id,
            defaults={"role": role, "version": version},
        )
        if created:
            return True
        return Membership.objects.filter(pk=membership.pk, version__lt=version).update(
            role=role, version=version, removed_at=None,
        ) > 0
