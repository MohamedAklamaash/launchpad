#!/bin/sh
set -e

if [ -z "$DNS_WRITER_RABBITMQ_PASSWORD" ]; then
    echo "DNS_WRITER_RABBITMQ_PASSWORD not set — skipping launchpad_dns_writer RabbitMQ user"
    exit 0
fi

API="http://rabbitmq:15672/api"
AUTH="${RABBITMQ_DEFAULT_USER}:${RABBITMQ_DEFAULT_PASS}"

for _ in $(seq 1 30); do
    curl -sf -u "$AUTH" "$API/overview" >/dev/null 2>&1 && break
    sleep 1
done

curl -sf -u "$AUTH" -X PUT "$API/users/launchpad_dns_writer" \
    -H 'content-type: application/json' \
    -d "{\"password\":\"${DNS_WRITER_RABBITMQ_PASSWORD}\",\"tags\":\"\"}"

curl -sf -u "$AUTH" -X PUT "$API/permissions/%2F/launchpad_dns_writer" \
    -H 'content-type: application/json' \
    -d '{
        "configure": "^(platform_dns\\.events|infrastructure\\.events)$",
        "write": "^(platform_dns\\.events|infrastructure\\.events)$",
        "read": "^infrastructure-service\\.platform-dns-writer(\\.dlq)?$"
    }'

echo "launchpad_dns_writer RabbitMQ user configured"
