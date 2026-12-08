#!/bin/sh
# Ensures the notifications database user exists with the current password. Idempotent: run by
# deploy.sh on every release (inside the mongo container), so a failed first init or a rotated
# password is repaired, which docker-entrypoint-initdb.d (first init only) cannot do.
# notification-service connects with this user, never with the root account.
set -e
: "${MONGO_INITDB_ROOT_USERNAME:?}" "${MONGO_INITDB_ROOT_PASSWORD:?}"
: "${NOTIFICATIONS_MONGO_USER:?}" "${NOTIFICATIONS_MONGO_PASSWORD:?}"

mongosh --quiet --authenticationDatabase admin \
    -u "$MONGO_INITDB_ROOT_USERNAME" -p "$MONGO_INITDB_ROOT_PASSWORD" notifications --eval '
  const user = process.env.NOTIFICATIONS_MONGO_USER;
  const pwd = process.env.NOTIFICATIONS_MONGO_PASSWORD;
  if (db.getUser(user)) {
    db.updateUser(user, { pwd });
  } else {
    db.createUser({ user, pwd, roles: [{ role: "readWrite", db: "notifications" }] });
  }
  print("mongo user ensured");
'
