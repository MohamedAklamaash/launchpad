"""Every public route must be either authz-tested or explicitly allowlisted.

Walks the gateway's `/api` router and each Django service's URL confs (parsed with `ast`,
so no Django import, database, Redis, RabbitMQ or AWS is needed) and checks them against
the two tables below. A route added anywhere without a table entry fails CI, so a new
endpoint cannot ship without either a named authorization test or a stated reason it
needs none.

Kinds:
  authz     tenant resource: refs name the role-matrix test(s) that cover it
  self      authenticated, scoped to the caller only (no tenant resource)
  token     authenticated by a credential in the body or a header, not a JWT
  hmac      authenticated by a request signature
  internal  S2S only (X-INTERNAL-TOKEN); never routed by the gateway
  public    no credential by design (login, OAuth, redirects)
  ops       health, metrics, docs, admin; never routed by the gateway
  gap       known untested route; listed so the gap stays visible
"""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
DS = "deployment-services"
INFRA_TESTS = f"{DS}/infrastructure-service/api/tests"
APP_TESTS = f"{DS}/application-service/api/tests"
AUTH_TESTS = "identity-services/services/auth-service/src"

REF_KINDS = {"authz", "self", "token", "hmac", "internal"}
KINDS = REF_KINDS | {"public", "ops", "gap"}


def r(kind, *refs, why=""):
    return {"kind": kind, "refs": refs, "why": why}


def infra(name):
    return f"{INFRA_TESTS}/test_org_authz_matrix.py::{name}"


def app(name):
    return f"{APP_TESTS}/test_org_authz_matrix.py::{name}"


SERVICE_URLCONFS = {
    "infrastructure-service": (f"{DS}/infrastructure-service/core/urls.py", f"{DS}/infrastructure-service/api/routes.py"),
    "application-service": (f"{DS}/application-service/core/urls.py", f"{DS}/application-service/api/urls.py"),
    "payment-service": ("payment-service/core/urls.py", "payment-service/api/urls.py"),
}

CORE = {
    "admin/": r("ops", why="Django admin; no gateway route reaches it"),
    "api/v1/schema/": r("ops", why="OpenAPI schema; no gateway route reaches it"),
    "api/v1/docs/": r("ops", why="Swagger UI; no gateway route reaches it"),
    "health": r("ops", why="container healthcheck"),
}

DJANGO = {
    "infrastructure-service": {
        **CORE,
        "api/v1/infrastructures/": r("authz", infra("test_list_returns_only_token_org_infras"),
                                     infra("test_create_infrastructure_matrix_and_stamps_token_org")),
        "api/v1/infrastructures/script-api-key/": r(
            "self", f"{INFRA_TESTS}/test_policy_refresh_callback.py::test_issue_returns_plaintext_once_and_stores_only_hash"),
        "api/v1/infrastructures/policy-refresh/callback/": r(
            "token", f"{INFRA_TESTS}/test_policy_refresh_callback.py::test_callback_returns_401_without_api_key"),
        "api/v1/infrastructures/<str:infra_id>/databases/": r(
            "authz", infra("test_database_create_matrix"), infra("test_database_list_is_a_view_level_read")),
        "api/v1/infrastructures/<str:infra_id>/databases/<str:database_id>/": r(
            "authz", infra("test_database_delete_matrix"), infra("test_database_row_with_disagreeing_org_is_hidden")),
        "api/v1/infrastructures/<str:infra_id>/costs/": r("authz", infra("test_costs_matrix")),
        "api/v1/infrastructures/<str:infra_id>/inventory/": r(
            "authz", f"{INFRA_TESTS}/test_discovery_api.py::test_every_org_role_can_read_the_inventory"),
        "api/v1/infrastructures/<str:infra_id>/inventory/actions/": r(
            "authz", f"{INFRA_TESTS}/test_inventory_actions.py::test_only_owner_and_admin_can_act"),
        "api/v1/infrastructures/inventory-summary/": r(
            "authz", f"{INFRA_TESTS}/test_discovery_api.py::test_every_org_role_can_read_the_summary"),
        "api/v1/infrastructures/<str:infra_id>/custom-domains/": r(
            "authz", infra("test_custom_domain_list_is_a_view_level_read")),
        "api/v1/infrastructures/<str:infra_id>/custom-domains/<str:domain_id>/": r(
            "authz", infra("test_custom_domain_write_matrix")),
        "api/v1/infrastructures/<str:infra_id>/custom-domains/<str:domain_id>/verify/": r(
            "authz", infra("test_custom_domain_write_matrix")),
        "api/v1/internal/custom-domains/disable-for-application/": r(
            "internal", f"{INFRA_TESTS}/test_custom_domain_internal_view.py::test_rejects_invalid_body"),
        "api/v1/internal/infrastructures/exit-status/": r(
            "internal", f"{INFRA_TESTS}/test_infrastructure_exit_status_internal.py::test_returns_404_for_unknown_infrastructure"),
        "api/v1/internal/infrastructures/cluster-access/": r(
            "internal", f"{INFRA_TESTS}/test_cluster_access.py::test_endpoint_needs_the_internal_token"),
        "api/v1/internal/infrastructures/runtime-operation/": r(
            "internal", f"{INFRA_TESTS}/test_runtime_operations.py::test_endpoint_needs_the_internal_token"),
        "api/v1/internal/infrastructures/session-credentials/": r(
            "internal", f"{INFRA_TESTS}/test_aws_keyless_trust.py::test_session_credentials_need_the_internal_token"),
        "api/v1/infrastructures/<str:infra_id>/": r(
            "authz", infra("test_view_detail_allowed_for_every_role"), infra("test_delete_infrastructure_matrix")),
        "api/v1/infrastructures/<str:infra_id>/update/": r("authz", infra("test_update_config_is_owner_only")),
        "api/v1/infrastructures/<str:infra_id>/reprovision/": r("authz", infra("test_reprovision_is_owner_only")),
        "api/v1/infrastructures/<str:infra_id>/reissue-token/": r("authz", infra("test_reissue_token_is_owner_only")),
        "api/v1/infrastructures/<str:infra_id>/logs/": r("authz", infra("test_provisioning_logs_are_owner_only")),
        "api/v1/infrastructures/<str:infra_id>/evidence-pack/": r("authz", infra("test_evidence_pack_is_owner_only")),
        "api/v1/infrastructures/<str:infra_id>/exit-export/": r("authz", infra("test_exit_export_matrix")),
        "api/v1/infrastructures/<str:infra_id>/exit/": r("authz", infra("test_complete_exit_matrix")),
        "api/v1/infrastructures/<str:infra_id>/nuke/": r(
            "authz", infra("test_nuke_start_matrix"), infra("test_nuke_status_matrix")),
        "api/v1/infrastructures/<str:infra_id>/nuke/plan/": r("authz", infra("test_nuke_plan_matrix")),
        "api/v1/infrastructures/<str:infra_id>/ttl/": r("authz", infra("test_ttl_matrix")),
        "api/v1/organizations/ttl-default/": r("self", infra("test_org_ttl_default_matrix")),
        "api/v1/infrastructures/<str:infra_id>/nuke/report-token/": r(
            "authz", infra("test_nuke_report_token_matrix")),
        "api/v1/infrastructures/nuke/customer-report/": r(
            "token", f"{INFRA_TESTS}/test_customer_report.py::test_a_wrong_or_expired_token_is_rejected"),
        "api/v1/infrastructures/<str:infra_id>/cost-hints/": r("authz", infra("test_cost_hints_matrix")),
        "api/v1/infrastructures/running-costs/": r(
            "self", infra("test_running_costs_lists_only_visible_infrastructures")),
        "api/v1/infrastructures/<str:infra_id>/cfn-verify/": r(
            "authz", infra("test_cfn_verify_and_refresh_are_owner_only")),
        "api/v1/infrastructures/<str:infra_id>/cfn-refresh/": r(
            "authz", infra("test_cfn_verify_and_refresh_are_owner_only")),
        "api/v1/infrastructures/onboarding/callback/": r(
            "token", f"{INFRA_TESTS}/test_onboarding_callback.py::test_unknown_infra_and_account_mismatch_return_the_same_error"),
        "api/v1/infrastructures/agents/k8s/poll/": r(
            "token", f"{INFRA_TESTS}/test_byo_agent.py::test_poll_needs_the_live_agent_token"),
        "api/v1/infrastructures/agents/k8s/result/": r(
            "token", f"{INFRA_TESTS}/test_byo_agent.py::test_poll_hands_out_a_signed_command_and_result_completes_it"),
        "api/v1/internal/infrastructures/agent-relay/": r(
            "internal", f"{INFRA_TESTS}/test_byo_agent.py::test_relay_is_not_found_for_a_direct_mode_or_unknown_infrastructure"),
        "api/v1/infrastructures/consent/callback/": r(
            "token", f"{INFRA_TESTS}/test_azure_consent.py::test_consent_state_is_single_use_and_bound_to_its_infrastructure"),
        "api/v1/infrastructures/<str:infra_id>/users/<str:user_id>/": r(
            "authz", infra("test_remove_invited_user_matrix")),
        "api/v1/healthz/": r("ops", why="health probe"),
        "api/v1/metrics/": r("ops", why="Prometheus scrape on the internal network; no gateway route"),
        "api/v1/admin/kill-switch/": r("ops", why="platform pause behind PLATFORM_ADMIN_TOKEN; no gateway route"),
        "api/v1/liveness/": r("ops", why="health probe"),
        "api/v1/readiness/": r("ops", why="health probe"),
        "api/v1/aws/regions/": r("gap", why="static region list for any authenticated caller; no test"),
        "api/v1/capabilities/": r("self", f"{INFRA_TESTS}/test_capabilities.py::test_ecs_is_always_offered"),
        "api/v1/oidc/openid-configuration/": r(
            "public", why="OIDC issuer discovery: public metadata clouds fetch to verify Launchpad's tokens"),
        "api/v1/oidc/jwks/": r("public", why="OIDC issuer public keys (JWKS); never private material or tokens"),
    },
    "application-service": {
        **CORE,
        "api/v1/applications/": r("authz", app("test_application_list_is_scoped_to_the_infra_org"),
                                  app("test_create_application_matrix_and_stamps_infra_org")),
        "api/v1/applications/<uuid:pk>/": r(
            "authz", app("test_application_detail_is_visible_to_every_role"), app("test_delete_application_matrix")),
        "api/v1/applications/github/repos/": r(
            "self", f"{APP_TESTS}/test_github_repos.py::test_repositories_view_uses_the_stored_token",
            f"{APP_TESTS}/test_github_repos.py::test_repositories_view_without_a_github_token_is_409"),
        "api/v1/applications/github/repo-info/": r(
            "self", f"{APP_TESTS}/test_github_repos.py::test_repository_info_view_validates_url_and_returns_inspection"),
        "api/v1/applications/sources/connections/": r(
            "self", f"{APP_TESTS}/test_source_providers.py::test_connections_list_has_no_token_material"),
        "api/v1/applications/sources/repos/": r(
            "self", f"{APP_TESTS}/test_source_providers.py::test_merged_listing_labels_every_connected_source"),
        "api/v1/applications/sources/<str:provider>/repos/": r(
            "self", f"{APP_TESTS}/test_source_providers.py::test_gitlab_repositories_listing"),
        "api/v1/applications/sources/<str:provider>/repo-info/": r(
            "self", f"{APP_TESTS}/test_source_providers.py::test_gitlab_repository_info_detects_the_dockerfile"),
        "api/v1/applications/sources/<str:provider>/connection/": r(
            "self", f"{APP_TESTS}/test_source_providers.py::test_connect_validates_live_and_seals_the_token"),
        "api/v1/applications/<uuid:pk>/update/": r(
            "authz", app("test_update_config_matrix"), app("test_update_env_vars_matrix"), app("test_attach_database_matrix")),
        "api/v1/applications/<uuid:pk>/deploy/": r("authz", app("test_deploy_and_retry_matrix")),
        "api/v1/applications/<uuid:pk>/retry/": r("authz", app("test_deploy_and_retry_matrix")),
        "api/v1/applications/<uuid:pk>/sleep/": r("authz", app("test_sleep_and_wake_matrix")),
        "api/v1/applications/<uuid:pk>/wake/": r("authz", app("test_sleep_and_wake_matrix")),
        "api/v1/applications/<uuid:pk>/deployments/": r("authz", app("test_rollback_family_matrix")),
        "api/v1/applications/<uuid:pk>/deployments/<uuid:deployment_id>/preview/": r(
            "authz", app("test_rollback_family_matrix")),
        "api/v1/applications/<uuid:pk>/deployments/<uuid:deployment_id>/rollback/": r(
            "authz", app("test_rollback_family_matrix")),
        "api/v1/applications/<uuid:pk>/resume-auto-deploy/": r("authz", app("test_rollback_family_matrix")),
        "api/v1/applications/<uuid:app_id>/previews/": r(
            "authz", app("test_pr_preview_list_matrix")),
        "api/v1/applications/<uuid:app_id>/previews/<uuid:preview_id>/": r(
            "authz", app("test_pr_preview_delete_matrix")),
        "api/v1/applications/sources/<str:provider>/fix-proposals/": r(
            "self", f"{APP_TESTS}/test_fix_pull_requests.py::test_a_repository_that_is_not_an_application_yet_gets_the_same_two_calls"),
        "api/v1/applications/sources/<str:provider>/fix-proposals/<str:fix_id>/pull-request/": r(
            "self", f"{APP_TESTS}/test_fix_pull_requests.py::test_a_repository_that_is_not_an_application_yet_gets_the_same_two_calls"),
        "api/v1/applications/<uuid:app_id>/fix-proposals/": r(
            "authz", f"{APP_TESTS}/test_org_authz_matrix.py::test_fix_proposals_matrix"),
        "api/v1/applications/<uuid:app_id>/fix-proposals/<str:fix_id>/pull-request/": r(
            "authz", f"{APP_TESTS}/test_org_authz_matrix.py::test_fix_proposals_matrix"),
        "api/v1/applications/<uuid:app_id>/webhook-secret/": r("authz", app("test_rotate_webhook_secret_matrix")),
        "api/v1/builds/context/<str:token>/": r(
            "token", f"{APP_TESTS}/test_k8s_buildkit.py::test_context_download_is_single_use_and_token_bound"),
        "api/v1/webhooks/github/<uuid:app_id>/": r(
            "hmac", f"{APP_TESTS}/test_github_webhook.py::test_forged_signature_is_rejected",
            app("test_webhook_needs_a_valid_signature_not_an_org_role")),
        "api/v1/webhooks/<str:provider>/<uuid:app_id>/": r(
            "hmac", f"{APP_TESTS}/test_source_providers.py::test_gitlab_webhook_rejects_a_wrong_token",
            f"{APP_TESTS}/test_source_providers.py::test_bitbucket_webhook_rejects_a_bad_signature"),
        "api/v1/infrastructures/<uuid:infra_id>/validation/": r(
            "internal", app("test_infrastructure_validation_is_a_view_level_read")),
        "api/v1/infrastructures/<uuid:infra_id>/export-inventory/": r("internal", app("test_export_inventory_matrix")),
        "api/v1/internal/custom-domains/attach/": r(
            "internal", f"{APP_TESTS}/test_custom_domains_internal_views.py::test_attach_rejects_invalid_body"),
        "api/v1/internal/custom-domains/detach/": r(
            "internal", f"{APP_TESTS}/test_custom_domains_internal_views.py::test_attach_rejects_invalid_body"),
        "api/v1/internal/applications/nuke/": r(
            "internal", f"{APP_TESTS}/test_nuke_applications.py::test_nuke_deletes_every_application_and_returns_log_groups"),
        "api/v1/internal/applications/teardown-inventory/": r(
            "internal", f"{APP_TESTS}/test_teardown_inventory_internal.py::test_needs_the_internal_token_but_no_user_jwt"),
        "api/v1/internal/applications/mirror/": r(
            "internal", f"{APP_TESTS}/test_applications_mirror_internal.py::test_needs_the_internal_token_but_no_user_jwt"),
        "api/v1/internal/applications/<uuid:app_id>/summary/": r(
            "internal", app("test_application_summary_for_custom_domains_matrix")),
        "api/v1/healthz/": r("ops", why="health probe"),
        "api/v1/liveness/": r("ops", why="health probe"),
        "api/v1/readiness/": r("ops", why="health probe"),
        "api/v1/metrics/": r("ops", why="Prometheus scrape on the internal network; no gateway route"),
        "api/v1/applications/<uuid:app_id>/logs/": r("authz", app("test_runtime_logs_and_stream_matrix")),
        "api/v1/applications/<uuid:app_id>/metrics/": r("authz", app("test_metrics_matrix")),
        "api/v1/applications/<uuid:app_id>/runs/": r("authz", app("test_runs_matrix")),
        "api/v1/applications/cron-preview/": r("self", f"{APP_TESTS}/test_background_jobs_api.py::test_cron_preview"),
        "api/v1/applications/<uuid:app_id>/deployments/<uuid:deployment_id>/build-logs/": r(
            "authz", app("test_build_logs_and_stream_matrix")),
        "api/v1/applications/<uuid:app_id>/build-logs/current/": r("authz", app("test_build_logs_and_stream_matrix")),
        "api/v1/applications/<uuid:app_id>/logs/stream/": r("authz", app("test_runtime_logs_and_stream_matrix")),
        "api/v1/applications/<uuid:app_id>/deployments/<uuid:deployment_id>/build-logs/stream/": r(
            "authz", app("test_build_logs_and_stream_matrix")),
        "api/v1/applications/<uuid:app_id>/build-logs/current/stream/": r(
            "authz", app("test_build_logs_and_stream_matrix")),
    },
    "payment-service": {
        **CORE,
        "api/v1/payments/checkout/": r("authz", "payment-service/api/tests/test_org_authz_billing.py::test_billing_matrix"),
        "api/v1/payments/process-payment/": r(
            "authz", "payment-service/api/tests/test_org_authz_billing.py::test_billing_matrix"),
        "api/v1/payments/webhook/": r("gap", why="Stripe-signed webhook; no automated test of the signature check"),
        "api/v1/payments/success/": r("public", why="Stripe redirect target"),
        "api/v1/payments/cancel/": r("public", why="Stripe redirect target"),
        "api/v1/healthz/": r("ops", why="health probe"),
        "api/v1/liveness/": r("ops", why="health probe"),
        "api/v1/readiness/": r("ops", why="health probe"),
    },
}

# Gateway routes whose upstream path is not the gateway path with /api -> /api/v1.
GATEWAY_UPSTREAM_OVERRIDES = {
    "POST /api/payments/process": ("payment-service", "api/v1/payments/process-payment/"),
    "GET /api/infrastructures/capabilities": ("infrastructure-service", "api/v1/capabilities/"),
}


def ts(path, title):
    return f"{AUTH_TESTS}/{path}::{title}"


ORG = "service/organizations"
# Gateway routes served by the identity services (no Django urlconf to match against).
IDENTITY = {
    "POST /api/auth/register": r("token", ts("service/invited-users/legacy-invite-routes.test.ts", "flag on: re-inviting")),
    "GET /api/auth/invited-users": r(
        "token", ts("service/invited-users/legacy-invite-routes.test.ts", "flag on: list and remove of legacy invited users")),
    "DELETE /api/auth/invited-users/{user_id}": r(
        "token", ts("service/invited-users/legacy-invite-routes.test.ts", "flag on: list and remove of legacy invited users")),
    "GET /api/auth/methods": r("public", why="which sign-in methods are offered; no account data"),
    "POST /api/auth/signup": r("public", why="always 202, never reveals whether the address has an account"),
    "POST /api/auth/login": r("public", why="credential sign-in"),
    "GET /api/auth/authenticate-with-otp": r("public", why="OTP verification (magic-link form)"),
    "POST /api/auth/authenticate-with-otp": r("public", why="OTP verification"),
    "POST /api/auth/forgot-password": r("public", why="always 202, never reveals the account"),
    "POST /api/auth/verify-reset-otp": r("public", why="OTP exchange for a scoped reset token"),
    "POST /api/auth/reset-password": r("public", why="authenticated by the scoped reset token in the body"),
    "POST /api/auth/update-password": r(
        "self", ts("controllers/invited-user.controller.update-password.test.ts", "a password_reset token cannot be used")),
    "POST /api/auth/refresh": r(
        "token", ts("service/invited-users/refresh-token-lifecycle.test.ts",
                    "rotation: the old refresh token is single-use"),
        ts("service/invited-users/refresh-token-lifecycle.test.ts", "refresh after org removal")),
    "POST /api/auth/revoke": r(
        "self", ts("controllers/invited-user.controller.revoke.test.ts", "a caller can revoke their own sessions")),
    "POST /api/auth/switch-org": r(
        "self", ts(f"{ORG}/switch-org.service.test.ts", "switch-org rejects a target org the caller is not an active member")),
    "GET /api/auth/github": r("public", why="GitHub OAuth start"),
    "GET /api/user/login": r("public", why="GitHub OAuth start"),
    "GET /api/user/callback": r(
        "public", why="GitHub OAuth callback, state bound to a cookie (user.controller.oauth-state.test.ts)"),
    "GET /api/user/google/login": r("public", why="Google OIDC start"),
    "GET /api/user/google/callback": r(
        "public", why="Google OIDC callback, state bound to a cookie, ID token verified (user.controller.google.test.ts)"),
    "POST /api/user/github/link": r(
        "self", ts("service/github-link.test.ts", "a password account connects GitHub onto its own row")),
    "DELETE /api/user/github/link": r(
        "self", ts("service/github-link.test.ts", "disconnecting from a password account removes the token")),
    "GET /api/user/github/link/start": r(
        "token", ts("service/github-link.test.ts", "a start ticket that is not a signed link state is refused")),
    "GET /api/user/callback/link": r(
        "token", ts("service/github-link.test.ts", "a callback without the state cookie, with a login state")),
    "GET /api/user/oauth/{provider}/login": r("public", why="GitLab and Bitbucket OAuth start"),
    "GET /api/user/oauth/{provider}/callback": r(
        "public", why="GitLab and Bitbucket OAuth callback, state bound to a cookie, verified email only "
                      "(oauth-signin.test.ts)"),
    "POST /api/user/oauth/{provider}/link": r(
        "self", ts("service/oauth/oauth-signin.test.ts", "a signed-in account connects the provider")),
    "GET /api/user/oauth/{provider}/link/start": r(
        "token", ts("service/oauth/oauth-signin.test.ts", "a link start ticket that is not a signed link state is refused")),
    "GET /api/user/me": r("self", ts("controllers/user.controller.me.test.ts", "GET /me response never contains")),
    "GET /api/organizations": r(
        "self", ts(f"{ORG}/organization-routes.test.ts", "GET /organizations lists only the caller ACTIVE memberships")),
    "POST /api/organizations": r("self", ts(f"{ORG}/organization-routes.test.ts", "POST /organizations: the caller becomes owner")),
    "PATCH /api/organizations/{organization_id}": r("authz", ts(f"{ORG}/organization-routes.test.ts", "")),
    "GET /api/organizations/{organization_id}/members": r("authz", ts(f"{ORG}/member-routes.test.ts", "")),
    "PATCH /api/organizations/{organization_id}/members/{account_id}": r(
        "authz", ts(f"{ORG}/member-routes.test.ts", "change role: every caller role against every target role")),
    "DELETE /api/organizations/{organization_id}/members/{account_id}": r(
        "authz", ts(f"{ORG}/member-routes.test.ts", ""), ts(f"{ORG}/last-owner-rules.test.ts", "")),
    "GET /api/organizations/{organization_id}/audit-events": r(
        "authz", ts(f"{ORG}/audit-events-routes.test.ts", "owner and admin can read the log")),
    "POST /api/organizations/{organization_id}/transfer-ownership": r(
        "authz", ts(f"{ORG}/ownership-transfer.test.ts", "owner transfers: target becomes owner")),
    "POST /api/organizations/{organization_id}/invitations": r(
        "authz", ts(f"{ORG}/invitation-routes.test.ts", "an admin cannot invite as admin")),
    "GET /api/organizations/{organization_id}/invitations": r("authz", ts(f"{ORG}/invitation-routes.test.ts", "")),
    "DELETE /api/organizations/{organization_id}/invitations/{invitation_id}": r(
        "authz", ts(f"{ORG}/invitation-routes.test.ts", "")),
    "POST /api/invitations/accept": r("token", ts(f"{ORG}/invitation-accept.test.ts", "accept: the token is single-use")),
    "GET /api/api-tokens": r("self", ts("router/api-token.routes.test.ts", "create shows the secret once")),
    "POST /api/api-tokens": r("self", ts("router/api-token.routes.test.ts", "an API token cannot create, list or revoke tokens")),
    "DELETE /api/api-tokens/{token_id}": r(
        "self", ts("router/api-token.routes.test.ts", "one user cannot revoke another user's token")),
    "GET /api/api-tokens/self": r("token", ts("router/api-token.routes.test.ts", "self describes the token")),
    "GET /api/users/": r(
        "self", "identity-services/services/user-service/src/repositories/user.repositories.test.ts::searchByQuery"),
    "GET /api/users/{user_id}": r(
        "self", "identity-services/services/user-service/src/controllers/user.controller.test.ts::"
                "GetUserById: a caller can fetch their own profile"),
    "GET /api/notifications/me": r(
        "self", "identity-services/services/notification-service/src/controllers/notification.controller.test.ts::"
                "GetMyNotifications: unauthenticated request is rejected with 401"),
}


def _path_calls(tree):
    """Literal first arguments of every `path(...)` call, skipping `include(...)` mounts."""
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "path" and node.args):
            continue
        first = node.args[0]
        if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
            continue
        target = node.args[1] if len(node.args) > 1 else None
        is_include = isinstance(target, ast.Call) and getattr(target.func, "id", None) == "include"
        yield first.value, is_include


def django_routes(service):
    core, api = (ROOT / p for p in SERVICE_URLCONFS[service])
    routes, mount = set(), None
    for route, is_include in _path_calls(ast.parse(core.read_text())):
        if is_include:
            mount = route
        else:
            routes.add(route)
    assert mount, f"{service}: no include() mount found in {core}"
    routes |= {mount + route for route, _ in _path_calls(ast.parse(api.read_text()))}
    return routes


def gateway_routes():
    """Every operation in the gateway's OpenAPI document, mounted at /api as in main.py."""
    from app.api.router import api_router
    from fastapi import FastAPI

    app = FastAPI()
    app.include_router(api_router, prefix="/api")
    return {f"{method.upper()} {path}" for path, ops in app.openapi()["paths"].items() for method in ops}


def _shape(path):
    path = re.sub(r"<[^>]+>", "{}", path)
    path = re.sub(r"\{[^}]+\}", "{}", path)
    return path.strip("/")


def upstream(gw_key):
    """(service, django route) a gateway route proxies to, or None for identity services."""
    if gw_key in GATEWAY_UPSTREAM_OVERRIDES:
        return GATEWAY_UPSTREAM_OVERRIDES[gw_key]
    shape = _shape("api/v1/" + gw_key.split(" ", 1)[1][len("/api/"):])
    hits = [(svc, rt) for svc in DJANGO for rt in django_routes(svc) if _shape(rt) == shape]
    assert len(hits) <= 1, f"{gw_key} matches several upstream routes: {hits}"
    return hits[0] if hits else None


@pytest.fixture(autouse=True)
def _service_urls(monkeypatch):
    for name in ("AUTH_SERVICE_URL", "USER_SERVICE_URL", "NOTIFICATION_SERVICE_URL",
                 "INFRASTRUCTURE_SERVICE_URL", "APPLICATION_SERVICE_URL", "PAYMENT_SERVICE_URL"):
        monkeypatch.setenv(name, "http://svc:8000")


@pytest.mark.parametrize("service", sorted(DJANGO))
def test_every_django_route_is_classified(service):
    actual, table = django_routes(service), set(DJANGO[service])
    assert not actual - table, f"{service}: add these routes to DJANGO[{service!r}]: {sorted(actual - table)}"
    assert not table - actual, f"{service}: stale DJANGO entries, no such route: {sorted(table - actual)}"


def test_every_gateway_route_is_classified():
    unclassified = sorted(k for k in gateway_routes() if upstream(k) is None and k not in IDENTITY)
    assert not unclassified, f"gateway routes with no upstream Django route and no IDENTITY entry: {unclassified}"
    stale = sorted(set(IDENTITY) - gateway_routes())
    assert not stale, f"stale IDENTITY entries, no such gateway route: {stale}"
    shadowed = sorted(k for k in IDENTITY if upstream(k) is not None)
    assert not shadowed, f"IDENTITY entries that actually proxy to a Django route: {shadowed}"


def test_gateway_never_routes_to_an_internal_or_ops_endpoint():
    exposed = []
    for key in sorted(gateway_routes()):
        target = upstream(key)
        if target and DJANGO[target[0]][target[1]]["kind"] in ("internal", "ops"):
            exposed.append(f"{key} -> {target[0]} {target[1]}")
    assert not exposed, f"internal/ops routes reachable through the gateway: {exposed}"


def test_gateway_overrides_point_at_real_routes():
    for key, (service, route) in GATEWAY_UPSTREAM_OVERRIDES.items():
        assert key in gateway_routes(), f"override for missing gateway route {key}"
        assert route in django_routes(service), f"{key} override names a missing route {service} {route}"


def _entries():
    for service, table in DJANGO.items():
        for route, entry in table.items():
            yield f"{service} {route}", entry
    for key, entry in IDENTITY.items():
        yield f"gateway {key}", entry


@pytest.mark.parametrize("label,entry", list(_entries()), ids=[label for label, _ in _entries()])
def test_entry_is_justified(label, entry):
    assert entry["kind"] in KINDS, f"{label}: unknown kind {entry['kind']!r}"
    if entry["kind"] in REF_KINDS:
        assert entry["refs"], f"{label}: kind {entry['kind']} needs at least one test reference"
    else:
        assert entry["why"].strip(), f"{label}: kind {entry['kind']} needs a reason"
    for ref in entry["refs"]:
        file, _, name = ref.partition("::")
        path = ROOT / file
        assert path.is_file(), f"{label}: referenced test file {file} does not exist"
        text = path.read_text()
        if file.endswith(".py") and name.startswith("test_"):
            assert re.search(rf"^def {re.escape(name)}\(", text, re.MULTILINE), f"{label}: {file} has no test {name}"
        else:
            assert name in text, f"{label}: {file} does not contain {name!r}"


TENANT_ISOLATION = {
    "infrastructure-service": f"{INFRA_TESTS}/test_tenant_isolation_all_routes.py",
    "application-service": f"{APP_TESTS}/test_tenant_isolation_all_routes.py",
}
ALL_ROLES = {"owner", "admin", "developer", "viewer"}


def _module(file):
    return ast.parse((ROOT / file).read_text())


def _roles_definition(file, tree):
    """Source of the ROLES list a test module uses, following one `from x import ROLES`."""
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "ROLES" for t in node.targets):
            return ast.unparse(node.value)
        if isinstance(node, ast.ImportFrom) and any(a.name == "ROLES" for a in node.names) and node.module:
            service_root = Path(file).parents[2]
            source = ROOT / service_root / (node.module.replace(".", "/") + ".py")
            if source.is_file():
                return _roles_definition(str(source.relative_to(ROOT)), ast.parse(source.read_text()))
    return None


def _runs_for_every_role(file, name):
    """True when test `name` in `file` is parametrized over all four org roles."""
    tree = _module(file)
    roles = _roles_definition(file, tree)
    func = next((n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name), None)
    if func is None:
        return False
    for dec in func.decorator_list:
        if not (isinstance(dec, ast.Call) and ast.unparse(dec.func).endswith("parametrize") and len(dec.args) >= 2):
            continue
        if not (isinstance(dec.args[0], ast.Constant) and dec.args[0].value == "role"):
            continue
        values = dec.args[1]
        if isinstance(values, ast.Name) and values.id == "ROLES" and roles and "OrgRole" in roles:
            return True
        if isinstance(values, ast.List) and {getattr(e, "value", None) for e in values.elts} >= ALL_ROLES:
            return True
    return False


@pytest.mark.parametrize("label,entry", [e for e in _entries() if e[1]["kind"] == "authz" and not e[0].startswith("gateway ")],
                         ids=[e[0] for e in _entries() if e[1]["kind"] == "authz" and not e[0].startswith("gateway ")])
def test_every_authz_route_is_tested_for_every_role(label, entry):
    py_refs = [ref.partition("::") for ref in entry["refs"] if ref.partition("::")[0].endswith(".py")]
    assert any(_runs_for_every_role(file, name) for file, _, name in py_refs), (
        f"{label}: no referenced test is parametrized over all four org roles")


def _route_names(service):
    names = {}
    _, api = (ROOT / p for p in SERVICE_URLCONFS[service])
    core = ROOT / SERVICE_URLCONFS[service][0]
    mount = next(route for route, is_include in _path_calls(ast.parse(core.read_text())) if is_include)
    for node in ast.walk(ast.parse(api.read_text())):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "path" and node.args:
            name = next((k.value.value for k in node.keywords if k.arg == "name"), None)
            if name:
                names[name] = mount + node.args[0].value
    return names


@pytest.mark.parametrize("service", sorted(TENANT_ISOLATION))
def test_no_authz_route_is_exempt_from_the_tenant_isolation_walk(service):
    tree = _module(TENANT_ISOLATION[service])
    exempt = next(ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                  and any(getattr(t, "id", None) == "NOT_TENANT_SCOPED" for t in n.targets))
    names = _route_names(service)
    unknown = sorted(set(exempt) - set(names))
    assert not unknown, f"{service}: NOT_TENANT_SCOPED names no such route: {unknown}"
    leaked = sorted(f"{n} ({names[n]})" for n in exempt if DJANGO[service][names[n]]["kind"] == "authz")
    assert not leaked, f"{service}: authz routes exempted from the tenant-isolation walk: {leaked}"
