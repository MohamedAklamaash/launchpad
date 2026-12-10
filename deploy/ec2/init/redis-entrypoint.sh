#!/bin/sh
# Renders the ACL file at start. Everything is rotated by editing env/data.env and
# redeploying.
#
#  default             the application services' shared user. Every service except the
#                      gateway authenticates as the default user with REDIS_PASSWORD;
#                      admin commands are denied.
#  launchpad_gateway   the internet-facing gateway: rate-limit counters only. It cannot
#                      read OTP jobs, deployment queues or locks stored in the same Redis.
#  launchpad_dns_writer  platform_dns:* only.
set -e
: "${REDIS_PASSWORD:?}" "${GATEWAY_REDIS_PASSWORD:?}" "${DNS_WRITER_REDIS_PASSWORD:?}"

ACL_FILE=/tmp/users.acl
umask 077
cat >"$ACL_FILE" <<EOF
user default on >${REDIS_PASSWORD} ~* &* +@all -@admin -flushall -flushdb
user launchpad_gateway on >${GATEWAY_REDIS_PASSWORD} ~rate_limit:* +@read +@write +@keyspace +ping +select +@transaction +eval +evalsha -@dangerous
user launchpad_dns_writer on >${DNS_WRITER_REDIS_PASSWORD} ~platform_dns:* +@read +@write +@keyspace -@dangerous +get +set +setnx +setex +del +exists +select +ping
EOF
exec redis-server --aclfile "$ACL_FILE" --appendonly yes
