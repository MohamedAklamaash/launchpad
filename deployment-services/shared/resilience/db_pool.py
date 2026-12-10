import os
from typing import Any


def get_db_pool_config(db_config: Any, conn_max_age: int | None = None) -> dict[str, Any]:
    if conn_max_age is None:
        conn_max_age = int(os.environ.get("DB_CONN_MAX_AGE", "60"))

    ssl = getattr(db_config, "ssl", False)

    return {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": db_config.name,
        "USER": db_config.user_name,
        "PASSWORD": db_config.password,
        "HOST": db_config.host,
        "PORT": db_config.port,
        "CONN_MAX_AGE": conn_max_age,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": {
            "sslmode": "require" if ssl else "disable",
            "connect_timeout": 10,
            "options": (
                "-c statement_timeout=60000 "
                "-c idle_in_transaction_session_timeout=30000"
            ),
            "keepalives": 1,
            "keepalives_idle": 60,
            "keepalives_interval": 10,
            "keepalives_count": 5,
        },
    }
