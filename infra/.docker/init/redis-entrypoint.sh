#!/bin/sh
set -e

if [ -n "$DNS_WRITER_REDIS_PASSWORD" ]; then
    ACL_FILE=/tmp/users.acl
    cat >"$ACL_FILE" <<-EOF
user default on >${REDIS_PASSWORD} ~* &* +@all
user launchpad_dns_writer on >${DNS_WRITER_REDIS_PASSWORD} ~platform_dns:* +@read +@write +@keyspace -@dangerous +get +set +setnx +setex +del +exists +select +ping
EOF
    exec redis-server --aclfile "$ACL_FILE"
else
    exec redis-server --requirepass "$REDIS_PASSWORD"
fi
