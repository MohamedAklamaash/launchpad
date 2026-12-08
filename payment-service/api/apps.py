from django.apps import AppConfig


class ApiConfig(AppConfig):
    name = 'api'

    def ready(self):
        from shared.org_flag_guard import enforce_flag_off_safety
        enforce_flag_off_safety("payment-service")
