from api.jobs.runners.ecs import remove_cron_resources


def cleanup_job_resources(session, job_refs) -> None:
    remove_cron_resources(session, job_refs)
