#!/bin/sh
# First-init only (docker-entrypoint-initdb.d): a user limited to the notifications
# database. notification-service connects with it, never with the root account.
set -e
mongosh --quiet notifications --eval '
  db.createUser({
    user: process.env.NOTIFICATIONS_MONGO_USER,
    pwd: process.env.NOTIFICATIONS_MONGO_PASSWORD,
    roles: [{ role: "readWrite", db: "notifications" }]
  })
'
