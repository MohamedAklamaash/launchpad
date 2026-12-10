#!/bin/bash
# Runs init/rabbitmq-init.sh against a stub rabbitmqctl and checks the launchpad_infrastructure
# grants: it declares application-service's exited-events queue, so it needs configure and
# write on exactly that queue, and nothing else of application-service's, and no read.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

cat > "$work/rabbitmqctl" <<'STUB'
#!/bin/sh
shift
echo "$@" >> "$RABBITMQCTL_LOG"
STUB
chmod +x "$work/rabbitmqctl"

export RABBITMQCTL_LOG="$work/calls.log"
for name in AUTH USER NOTIFICATION APPLICATION INFRASTRUCTURE PAYMENT DNS_WRITER; do
    export "RABBITMQ_${name}_PASSWORD=pw"
done
PATH="$work:$PATH" sh "$here/init/rabbitmq-init.sh" > /dev/null

read -r conf write read_ < <(
    grep '^set_permissions -p / launchpad_infrastructure ' "$RABBITMQCTL_LOG" | cut -d' ' -f5-
)

queue='application-service.infra-exited-events'
fail() { echo "FAIL: $1"; exit 1; }

grep -Eq "$conf" <<< "$queue" || fail "no configure permission on $queue"
grep -Eq "$write" <<< "$queue" || fail "no write permission on $queue"
! grep -Eq "$read_" <<< "$queue" || fail "read permission must stay excluded on $queue"
for other in application-service.other-queue application-service.infra-exited-events.dlq; do
    ! grep -Eq "$conf" <<< "$other" || fail "configure permission leaks to $other"
done

# Each org.events consumer dead-letters into its own <queue>.dlq (an exchange and a queue of
# that name), so its user needs configure, write and read on exactly that name.
for pair in application:application-service infrastructure:infrastructure-service payment:payment-service; do
    user="launchpad_${pair%%:*}"; dlq="${pair#*:}.org-events.dlq"
    read -r c w r < <(grep "^set_permissions -p / $user " "$RABBITMQCTL_LOG" | cut -d' ' -f5-)
    for perm in "$c" "$w" "$r"; do
        grep -Eq "$perm" <<< "$dlq" || fail "$user lacks a permission on $dlq"
    done
done
echo "ok"
