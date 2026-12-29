from api.views.aws import list_aws_regions
from api.views.capabilities import list_capabilities
from api.views.cfn_onboarding import (
    infrastructure_cfn_refresh,
    infrastructure_cfn_verify,
)
from api.views.cluster_agent import agent_poll, agent_result
from api.views.cost_hints import infrastructure_cost_hints, infrastructure_running_costs
from api.views.costs import infrastructure_costs
from api.views.custom_domain import (
    custom_domain_detail,
    custom_domain_list_create,
    custom_domain_verify,
)
from api.views.custom_domain_internal import custom_domain_disable_for_application
from api.views.database import database_detail, database_list_create
from api.views.discovery import (
    infrastructure_inventory,
    infrastructure_inventory_action,
    inventory_summary,
)
from api.views.evidence_pack import evidence_pack
from api.views.exit_export import exit_export, infrastructure_complete_exit
from api.views.health import health, liveness, readiness
from api.views.infrastructure import (
    infrastructure_consent_callback,
    infrastructure_detail,
    infrastructure_list_create,
    infrastructure_onboarding_callback,
    infrastructure_reissue_token,
    infrastructure_remove_user,
    infrastructure_reprovision,
    infrastructure_update,
)
from api.views.infrastructure_internal import (
    infrastructure_agent_relay,
    infrastructure_cluster_access,
    infrastructure_exit_status,
    infrastructure_runtime_operation,
    infrastructure_session_credentials,
)
from api.views.kill_switch import kill_switch_view
from api.views.nuke import (
    infrastructure_nuke,
    infrastructure_nuke_customer_report,
    infrastructure_nuke_plan,
    infrastructure_nuke_report_token,
)
from api.views.oidc import jwks, openid_configuration
from api.views.ops_metrics import ops_metrics_view
from api.views.provisioning_logs import provisioning_logs
from api.views.script_api_key import (
    infrastructure_policy_refresh_callback,
    script_api_key_issue,
)
from api.views.ttl import infrastructure_ttl, organization_ttl_default
from django.urls import path

urlpatterns = [
    path('infrastructures/', infrastructure_list_create, name='infrastructure-list-create'),
    path('infrastructures/running-costs/', infrastructure_running_costs, name='infrastructure-running-costs'),
    path('infrastructures/script-api-key/', script_api_key_issue, name='script-api-key-issue'),
    path('infrastructures/policy-refresh/callback/', infrastructure_policy_refresh_callback, name='infrastructure-policy-refresh-callback'),
    path('organizations/ttl-default/', organization_ttl_default, name='organization-ttl-default'),
    path('infrastructures/nuke/customer-report/', infrastructure_nuke_customer_report,
         name='infrastructure-nuke-customer-report'),
    path('infrastructures/<str:infra_id>/databases/', database_list_create, name='database-list-create'),
    path('infrastructures/<str:infra_id>/databases/<str:database_id>/', database_detail, name='database-detail'),
    path('infrastructures/<str:infra_id>/costs/', infrastructure_costs, name='infrastructure-costs'),
    path('infrastructures/<str:infra_id>/cost-hints/', infrastructure_cost_hints, name='infrastructure-cost-hints'),
    path('infrastructures/inventory-summary/', inventory_summary, name='inventory-summary'),
    path('infrastructures/<str:infra_id>/inventory/', infrastructure_inventory, name='infrastructure-inventory'),
    path('infrastructures/<str:infra_id>/inventory/actions/', infrastructure_inventory_action, name='infrastructure-inventory-action'),
    path('infrastructures/<str:infra_id>/custom-domains/', custom_domain_list_create, name='custom-domain-list-create'),
    path('infrastructures/<str:infra_id>/custom-domains/<str:domain_id>/', custom_domain_detail, name='custom-domain-detail'),
    path('infrastructures/<str:infra_id>/custom-domains/<str:domain_id>/verify/', custom_domain_verify, name='custom-domain-verify'),
    path('internal/custom-domains/disable-for-application/', custom_domain_disable_for_application, name='custom-domain-disable-for-application'),
    path('internal/infrastructures/exit-status/', infrastructure_exit_status, name='infrastructure-exit-status'),
    path('internal/infrastructures/cluster-access/', infrastructure_cluster_access, name='infrastructure-cluster-access'),
    path('internal/infrastructures/agent-relay/', infrastructure_agent_relay, name='infrastructure-agent-relay'),
    path('internal/infrastructures/runtime-operation/', infrastructure_runtime_operation, name='infrastructure-runtime-operation'),
    path('internal/infrastructures/session-credentials/', infrastructure_session_credentials, name='infrastructure-session-credentials'),
    path('infrastructures/<str:infra_id>/', infrastructure_detail, name='infrastructure-detail'),
    path('infrastructures/<str:infra_id>/update/', infrastructure_update, name='infrastructure-update'),
    path('infrastructures/<str:infra_id>/reprovision/', infrastructure_reprovision, name='infrastructure-reprovision'),
    path('infrastructures/<str:infra_id>/reissue-token/', infrastructure_reissue_token, name='infrastructure-reissue-token'),
    path('infrastructures/<str:infra_id>/logs/', provisioning_logs, name='provisioning-logs'),
    path('infrastructures/<str:infra_id>/evidence-pack/', evidence_pack, name='evidence-pack'),
    path('infrastructures/<str:infra_id>/exit-export/', exit_export, name='exit-export'),
    path('infrastructures/<str:infra_id>/exit/', infrastructure_complete_exit, name='infrastructure-complete-exit'),
    path('infrastructures/<str:infra_id>/nuke/', infrastructure_nuke, name='infrastructure-nuke'),
    path('infrastructures/<str:infra_id>/ttl/', infrastructure_ttl, name='infrastructure-ttl'),
    path('infrastructures/<str:infra_id>/nuke/plan/', infrastructure_nuke_plan, name='infrastructure-nuke-plan'),
    path('infrastructures/<str:infra_id>/nuke/report-token/', infrastructure_nuke_report_token,
         name='infrastructure-nuke-report-token'),
    path('infrastructures/<str:infra_id>/cfn-verify/', infrastructure_cfn_verify, name='infrastructure-cfn-verify'),
    path('infrastructures/<str:infra_id>/cfn-refresh/', infrastructure_cfn_refresh, name='infrastructure-cfn-refresh'),
    path('infrastructures/onboarding/callback/', infrastructure_onboarding_callback, name='infrastructure-onboarding-callback'),
    path('infrastructures/agents/k8s/poll/', agent_poll, name='k8s-agent-poll'),
    path('infrastructures/agents/k8s/result/', agent_result, name='k8s-agent-result'),
    path('infrastructures/consent/callback/', infrastructure_consent_callback, name='infrastructure-consent-callback'),
    path('infrastructures/<str:infra_id>/users/<str:user_id>/', infrastructure_remove_user, name='infrastructure-remove-user'),
    path('healthz/', health, name='health'),
    path('metrics/', ops_metrics_view, name='ops-metrics'),
    path('admin/kill-switch/', kill_switch_view, name='admin-kill-switch'),
    path('liveness/', liveness, name='liveness'),
    path('readiness/', readiness, name='readiness'),
    path('aws/regions/', list_aws_regions, name='aws-regions'),
    path('capabilities/', list_capabilities, name='capabilities'),
    path('oidc/openid-configuration/', openid_configuration, name='oidc-openid-configuration'),
    path('oidc/jwks/', jwks, name='oidc-jwks'),
]
