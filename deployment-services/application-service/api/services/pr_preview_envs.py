import re

DATABASE_URL_SCHEMES = (
    "postgres://", "postgresql://", "mysql://", "mariadb://", "mongodb://", "mongodb+srv://",
    "redis://", "rediss://", "amqp://", "amqps://", "sqlserver://", "mssql://", "cockroachdb://",
)
_DATABASE_KEY = re.compile(
    r"(DATABASE|(^|_)DB(_|$)|POSTGRES|PGHOST|PGPASSWORD|MYSQL|MARIADB|MONGO|REDIS|DYNAMO|(^|_)(RDS|SQL)(_|$))",
    re.IGNORECASE,
)


def looks_like_database_connection(key: str, value) -> bool:
    if _DATABASE_KEY.search(key or ""):
        return True
    return isinstance(value, str) and value.strip().lower().startswith(DATABASE_URL_SCHEMES)


def preview_envs_from_parent(parent_envs) -> tuple[dict, list[str]]:
    """The parent's variables minus anything that looks like a database connection: a preview must
    not reach production data unless the owner attaches a non-production database to previews."""
    kept, dropped = {}, []
    for key, value in (parent_envs if isinstance(parent_envs, dict) else {}).items():
        if looks_like_database_connection(key, value):
            dropped.append(key)
        else:
            kept[key] = value
    return kept, sorted(dropped)
