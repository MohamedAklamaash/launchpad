#!/bin/bash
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

for pair in application:application-service infrastructure:infrastructure-service payment:payment-service; do
    user="launchpad_${pair%%:*}"; dlq="${pair#*:}.org-events.dlq"
    read -r c w r < <(grep "^set_permissions -p / $user " "$RABBITMQCTL_LOG" | cut -d' ' -f5-)
    for perm in "$c" "$w" "$r"; do
        grep -Eq "$perm" <<< "$dlq" || fail "$user lacks a permission on $dlq"
    done
done
echo "ok"
