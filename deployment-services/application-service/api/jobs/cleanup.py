from api.jobs.runners.ecs import remove_cron_resources


def cleanup_job_resources(session, job_refs) -> None:
    """Remove what a cron app owns outside its task definition: the schedule, its group and its role,
    by the exact names recorded at deploy time."""
    remove_cron_resources(session, job_refs)
