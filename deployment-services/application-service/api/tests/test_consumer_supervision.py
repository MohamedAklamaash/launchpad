"""Every application-service consumer thread is supervised: restarted however it ends."""


def test_application_service_supervises_every_consumer(schema_db, monkeypatch, settings):
    import sys

    from api.apps import ApiConfig

    started = []
    monkeypatch.setattr("shared.messaging.consumer_supervisor.start_supervised",
                        lambda name, run: started.append(name))
    monkeypatch.setattr(sys, "argv", ["manage.py", "run_worker"])
    monkeypatch.setenv("AMQP_CONSUMERS_ENABLED", "true")
    settings.ORGS_ENABLED = True

    ApiConfig.ready(ApiConfig.__new__(ApiConfig))

    assert set(started) == {
        "AppInfraConsumer", "AppInfraUpdatedConsumer", "AppInfraDeletedConsumer", "AppInfraUserRemovedConsumer",
        "AppAuthConsumer", "AppEnvConsumer", "AppHostReadinessConsumer", "AppInfraExitedConsumer", "AppOrgConsumer",
    }


def test_the_ops_metrics_endpoint_carries_the_consumer_gauges():
    from api.views.metrics import gauges

    assert {"amqp_consumer_connected", "amqp_consumer_report_age_seconds"} <= {g.name for g in gauges()}
