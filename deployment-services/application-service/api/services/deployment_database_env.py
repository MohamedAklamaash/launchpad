import re

from api.models import Application


class DeploymentDatabaseEnvMixin:
    def _database_env_prefix(self, db_name: str) -> str:
        return re.sub(r'[^A-Z0-9]', '_', db_name.upper())

    def _build_database_injections(self, application: Application) -> tuple[dict, list]:
        from api.models.database import Database

        attached_ids = application.attached_database_ids or []
        if not attached_ids:
            return {}, []

        plain_env = {}
        secrets = []
        for db in Database.objects.filter(
            id__in=attached_ids, status='ACTIVE',
            environment__infrastructure_id=application.infrastructure_id,
        ):
            prefix = self._database_env_prefix(db.name)
            plain_env[f"{prefix}_HOST"] = db.host or ""
            plain_env[f"{prefix}_PORT"] = str(db.port or "")

            if not db.secret_arn:
                continue

            if db.engine == "redis":
                plain_env[f"{prefix}_TLS"] = "true"
                secrets.append({"name": f"{prefix}_AUTH_TOKEN", "valueFrom": f"{db.secret_arn}:auth_token::"})
            else:
                plain_env[f"{prefix}_DB"] = db.name.replace("-", "_")
                secrets.append({"name": f"{prefix}_USERNAME", "valueFrom": f"{db.secret_arn}:username::"})
                secrets.append({"name": f"{prefix}_PASSWORD", "valueFrom": f"{db.secret_arn}:password::"})

        return plain_env, secrets
