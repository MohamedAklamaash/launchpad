#!/bin/sh
# Per-service RabbitMQ users with permissions scoped to their own queues. Runs INSIDE the
# rabbitmq container (deploy.sh: `docker compose exec rabbitmq sh /opt/launchpad/...`), so
# no management HTTP API is needed. Idempotent; rerun to rotate passwords.
#
# What this stops: one compromised container draining another service's queue, or
# touching the dns_writer's exchange/queues. What it does NOT stop: publishing to the
# shared event exchanges every service already uses (a forged event from a compromised
# service is still possible; topic permissions would narrow it but need per-routing-key
# testing against the real consumers).
#
# Exchanges: auth.events, org.events, infrastructure.events, application_events (shared),
# platform_dns.events (infrastructure-service + dns_writer only).
set -e

: "${RABBITMQ_AUTH_PASSWORD:?}" "${RABBITMQ_USER_PASSWORD:?}" "${RABBITMQ_NOTIFICATION_PASSWORD:?}"
: "${RABBITMQ_APPLICATION_PASSWORD:?}" "${RABBITMQ_INFRASTRUCTURE_PASSWORD:?}"
: "${RABBITMQ_PAYMENT_PASSWORD:?}" "${RABBITMQ_DNS_WRITER_PASSWORD:?}"

ctl() { rabbitmqctl --quiet "$@"; }

ensure() {
    name="$1"; pw="$2"; conf="$3"; wr="$4"; rd="$5"
    if ctl list_users | cut -f1 | grep -qx "$name"; then
        ctl change_password "$name" "$pw" >/dev/null
    else
        ctl add_user "$name" "$pw" >/dev/null
    fi
    ctl set_user_tags "$name" >/dev/null
    ctl set_permissions -p / "$name" "$conf" "$wr" "$rd" >/dev/null
    echo "rabbitmq user $name ensured"
}

SHARED='auth\.events|org\.events|infrastructure\.events'
APP_EX='application_events'
DNS_Q='infrastructure-service\.platform-dns-writer(\.dlq)?'

ensure launchpad_auth "$RABBITMQ_AUTH_PASSWORD" \
    "^(auth-service\..*|$SHARED)\$" "^(auth-service\..*|$SHARED)\$" "^(auth-service\..*|$SHARED)\$"

ensure launchpad_user "$RABBITMQ_USER_PASSWORD" \
    "^(user-service\..*|$SHARED)\$" "^(user-service\..*|$SHARED)\$" "^(user-service\..*|$SHARED)\$"

ensure launchpad_notification "$RABBITMQ_NOTIFICATION_PASSWORD" \
    "^(notification-service\..*|$SHARED)\$" "^(notification-service\..*|$SHARED)\$" "^(notification-service\..*|$SHARED)\$"

ensure launchpad_application "$RABBITMQ_APPLICATION_PASSWORD" \
    "^(application-service\..*|$SHARED|$APP_EX)\$" "^(application-service\..*|$SHARED|$APP_EX)\$" "^(application-service\..*|$SHARED|$APP_EX)\$"

ensure launchpad_payment "$RABBITMQ_PAYMENT_PASSWORD" \
    "^(payment-service\..*|$SHARED)\$" "^(payment-service\..*|$SHARED)\$" "^(payment-service\..*|$SHARED)\$"

# infrastructure-service declares and publishes to the dns_writer's queues but never reads them.
# It also declares and binds application-service's exited-events queue so a publish before that
# consumer first runs is not dropped; that needs configure and write on this one queue, not read.
APP_EXITED_Q='application-service\.infra-exited-events'
INFRA_OWN='infrastructure-service\.(auth-events|org-events|application-events)(\.dlq)?'
ensure launchpad_infrastructure "$RABBITMQ_INFRASTRUCTURE_PASSWORD" \
    "^($INFRA_OWN|$DNS_Q|$APP_EXITED_Q|$SHARED|$APP_EX|platform_dns\.events)\$" \
    "^($INFRA_OWN|$DNS_Q|$APP_EXITED_Q|$SHARED|$APP_EX|platform_dns\.events)\$" \
    "^($INFRA_OWN|$SHARED|$APP_EX|platform_dns\.events)\$"

# The writer declares its own queue and DLQ at startup (declare_dlq), so it needs configure and
# write on exactly those two queues as well as the two exchanges. Binding its queue needs read on
# its own exchange (platform_dns.events), but not on infrastructure.events, which it only publishes to.
ensure launchpad_dns_writer "$RABBITMQ_DNS_WRITER_PASSWORD" \
    "^(platform_dns\.events|infrastructure\.events|$DNS_Q)\$" \
    "^(platform_dns\.events|infrastructure\.events|$DNS_Q)\$" \
    "^(platform_dns\.events|$DNS_Q)\$"

# The built-in guest account only works from loopback, but remove it anyway.
ctl list_users | cut -f1 | grep -qx guest && ctl delete_user guest >/dev/null || true
