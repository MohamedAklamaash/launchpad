from django.urls import path

from api.views.app_metrics import application_metrics
from api.views.application import (
    ApplicationDeploymentsView,
    ApplicationDeployView,
    ApplicationDetailDeleteView,
    ApplicationListCreateView,
    ApplicationResumeAutoDeployView,
    ApplicationRetryDeployView,
    ApplicationRollbackPreviewView,
    ApplicationRollbackView,
    ApplicationSleepView,
    ApplicationUpdateView,
    ApplicationWakeView,
    application_github_webhook,
    application_rotate_webhook_secret,
    application_source_webhook,
)
from api.views.applications_internal import applications_for_mirror
from api.views.build_context import build_context_download
from api.views.build_logs import (
    build_logs,
    build_logs_stream,
    current_build_logs,
    current_build_logs_stream,
)
from api.views.custom_domains_internal import (
    application_summary_for_custom_domains,
    custom_domain_attach,
    custom_domain_detach,
)
from api.views.exit_inventory import export_inventory
from api.views.fix_proposals import (
    application_fix_proposals,
    application_fix_pull_request,
    repository_fix_proposals,
    repository_fix_pull_request,
)
from api.views.github_repos import github_repositories, github_repository_info
from api.views.health import health_check, liveness_check, readiness_check
from api.views.infrastructure_validation import infrastructure_validation
from api.views.job_runs import application_cron_preview, application_runs
from api.views.metrics import metrics_view
from api.views.nuke_internal import nuke_applications, teardown_inventory
from api.views.pr_previews import pr_preview_delete, pr_preview_list
from api.views.runtime_logs import runtime_logs, runtime_logs_stream
from api.views.source_providers import (
    all_source_repositories,
    source_connection,
    source_connections,
    source_repositories,
    source_repository_info,
)

urlpatterns = [
    path('applications/', ApplicationListCreateView.as_view(), name='application-list-create'),
    path('applications/cron-preview/', application_cron_preview, name='application-cron-preview'),
    path('applications/<uuid:app_id>/runs/', application_runs, name='application-runs'),
    path('applications/github/repos/', github_repositories, name='github-repositories'),
    path('applications/github/repo-info/', github_repository_info, name='github-repository-info'),
    path('applications/sources/connections/', source_connections, name='source-connections'),
    path('applications/sources/repos/', all_source_repositories, name='source-repositories-all'),
    path('applications/sources/<str:provider>/repos/', source_repositories, name='source-repositories'),
    path('applications/sources/<str:provider>/repo-info/', source_repository_info, name='source-repository-info'),
    path('applications/sources/<str:provider>/connection/', source_connection, name='source-connection'),
    path('applications/sources/<str:provider>/fix-proposals/', repository_fix_proposals, name='repository-fix-proposals'),
    path('applications/sources/<str:provider>/fix-proposals/<str:fix_id>/pull-request/', repository_fix_pull_request,
         name='repository-fix-pull-request'),
    path('applications/<uuid:app_id>/fix-proposals/', application_fix_proposals, name='application-fix-proposals'),
    path('applications/<uuid:app_id>/fix-proposals/<str:fix_id>/pull-request/', application_fix_pull_request,
         name='application-fix-pull-request'),
    path('applications/<uuid:pk>/', ApplicationDetailDeleteView.as_view(), name='application-detail-delete'),
    path('applications/<uuid:pk>/update/', ApplicationUpdateView.as_view(), name='application-update'),
    path('applications/<uuid:pk>/deploy/', ApplicationDeployView.as_view(), name='application-deploy'),
    path('applications/<uuid:pk>/retry/', ApplicationRetryDeployView.as_view(), name='application-retry-deploy'),
    path('applications/<uuid:pk>/sleep/', ApplicationSleepView.as_view(), name='application-sleep'),
    path('applications/<uuid:pk>/wake/', ApplicationWakeView.as_view(), name='application-wake'),
    path('applications/<uuid:pk>/deployments/', ApplicationDeploymentsView.as_view(), name='application-deployments'),
    path('applications/<uuid:pk>/deployments/<uuid:deployment_id>/preview/', ApplicationRollbackPreviewView.as_view(), name='application-rollback-preview'),
    path('applications/<uuid:pk>/deployments/<uuid:deployment_id>/rollback/', ApplicationRollbackView.as_view(), name='application-rollback'),
    path('applications/<uuid:pk>/resume-auto-deploy/', ApplicationResumeAutoDeployView.as_view(), name='application-resume-auto-deploy'),
    path('applications/<uuid:app_id>/previews/', pr_preview_list, name='pr-preview-list'),
    path('applications/<uuid:app_id>/previews/<uuid:preview_id>/', pr_preview_delete, name='pr-preview-delete'),
    path('applications/<uuid:app_id>/webhook-secret/', application_rotate_webhook_secret, name='application-webhook-secret'),
    path('webhooks/github/<uuid:app_id>/', application_github_webhook, name='application-github-webhook'),
    path('webhooks/<str:provider>/<uuid:app_id>/', application_source_webhook, name='application-source-webhook'),
    path('builds/context/<str:token>/', build_context_download, name='build-context-download'),
    path('infrastructures/<uuid:infra_id>/validation/', infrastructure_validation, name='infrastructure-validation'),
    path('infrastructures/<uuid:infra_id>/export-inventory/', export_inventory, name='infrastructure-export-inventory'),
    path('internal/custom-domains/attach/', custom_domain_attach, name='custom-domain-attach'),
    path('internal/custom-domains/detach/', custom_domain_detach, name='custom-domain-detach'),
    path('internal/applications/nuke/', nuke_applications, name='nuke-applications'),
    path('internal/applications/teardown-inventory/', teardown_inventory, name='teardown-inventory'),
    path('internal/applications/mirror/', applications_for_mirror, name='applications-for-mirror'),
    path('internal/applications/<uuid:app_id>/summary/', application_summary_for_custom_domains,
         name='application-summary-for-custom-domains'),
    path('healthz/', health_check, name='health'),
    path('liveness/', liveness_check, name='liveness'),
    path('readiness/', readiness_check, name='readiness'),
    path('metrics/', metrics_view, name='metrics'),
    path('applications/<uuid:app_id>/logs/', runtime_logs, name='application-runtime-logs'),
    path('applications/<uuid:app_id>/metrics/', application_metrics, name='application-metrics'),
    path('applications/<uuid:app_id>/deployments/<uuid:deployment_id>/build-logs/', build_logs, name='application-build-logs'),
    path('applications/<uuid:app_id>/build-logs/current/', current_build_logs, name='application-build-logs-current'),
    path('applications/<uuid:app_id>/logs/stream/', runtime_logs_stream, name='application-runtime-logs-stream'),
    path(
        'applications/<uuid:app_id>/deployments/<uuid:deployment_id>/build-logs/stream/',
        build_logs_stream, name='application-build-logs-stream',
    ),
    path(
        'applications/<uuid:app_id>/build-logs/current/stream/',
        current_build_logs_stream, name='application-build-logs-current-stream',
    ),
]
