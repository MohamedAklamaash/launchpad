# Managed databases on EC2 (Docker host)

Status: **Beta, mock-verified only.** This path has never run against a real AWS account. Do not call it
verified until the checklist at the end has been done once on a real account and recorded in `docs/REAL_RUN.md`.

An `ec2` infrastructure can create the same managed databases as ECS Fargate (PostgreSQL and MySQL on RDS,
Redis on ElastiCache, MongoDB-compatible on DocumentDB). They use the same Terraform modules, the same
`Database` rows and the same create / delete / Delete everything flow. Everything lives in the infrastructure's
one VPC; no second VPC is ever created.

## Switch: `EC2_DATABASES_ENABLED` (default off)

Set `EC2_DATABASES_ENABLED=true` in **both** `infrastructure.env` and `application.env` (`check-env.sh` requires
them to agree and warns while it is on). Off, the API refuses to create a database on an `ec2` infrastructure,
`/capabilities` reports `databases: false` for `ec2` (the dashboard shows "Databases aren't available on EC2 (Docker
host) infrastructures yet"), the Terraform root gets no data subnets, client group or `random` provider, and a deploy
with a database attached is refused. Demo mode simulates it regardless. Keep it off until the checklist below passes
on a real account. Databases that already exist keep rendering if the flag is switched off later (so a destroy of
the module is never implied by the flag), and the network pieces stay while a database exists; do not turn the flag
off while apps still hold the client group.

## What Terraform builds

`TerraformConfigMixin._generate_config_ec2` renders, per live `Database` row, the same `modules/rds`
(`elasticache`, `docdb`) block ECS uses, pointed at the EC2 network:

| Input | EC2 value | Why |
|---|---|---|
| `vpc_id` | `module.network.network_id` | the infra's single VPC |
| `private_subnet_ids` | `module.network.data_subnet_ids` | two subnets in two zones, no route to the internet (`vm_network`) |
| `app_security_group_id` | `module.network.app_security_group_id` | the `<env>-app-clients` group, see below |

The RDS module is unchanged: DB subnet group, a security group whose only ingress rule is the database port from
`app_security_group_id`, `publicly_accessible = false`, encrypted storage, backup settings unchanged from the ECS path (the module sets no retention, so the AWS default applies),
a master password that AWS creates and keeps in Secrets Manager (it never enters Terraform state), and the final
snapshot named `lp-final-<database id>` unless the run is a Nuke without "keep snapshots".

`vm_network` gains the two data subnets and the `<env>-app-clients` security group. That group has **no rules of
its own**; it only identifies instances. `vm_identity` gains `db_secret_arns`: `secretsmanager:GetSecretValue` on
exactly the ARNs of this infrastructure's live databases, plus `kms:Decrypt` only through Secrets Manager. The
instance profile is shared by every app instance of the infrastructure, so an instance can read the secrets of
this infrastructure's databases and nothing else in the account. As on ECS, per-app isolation is at the network
layer (the client group below), not at the credential layer.

Existing EC2 infrastructures pick up the data subnets and the client group on their next apply (any database
create, or a policy-refresh reprovision). They are additive.

## How an app gets its database

Attach the database to the application (the same Databases picker as ECS) and redeploy. For a database named
`orders-db`, the container receives (the name is upper-cased, anything not `A-Z0-9` becomes `_`):

| Variable | Value |
|---|---|
| `ORDERS_DB_HOST`, `ORDERS_DB_PORT` | endpoint and port |
| `ORDERS_DB_DB` | schema name (`orders_db`) |
| `ORDERS_DB_USERNAME`, `ORDERS_DB_PASSWORD` | from the RDS-managed secret |
| `ORDERS_DB_TLS`, `ORDERS_DB_AUTH_TOKEN` | Redis only |

Build the URL in the app, for example `postgres://$ORDERS_DB_USERNAME:$ORDERS_DB_PASSWORD@$ORDERS_DB_HOST:$ORDERS_DB_PORT/$ORDERS_DB_DB`.
The plain variables are `-e` flags. The secret values are not: ECS hands them to the task as `secrets`, and EC2
has no such mechanism, so `api/runtimes/ec2.py` sends SSM Run Command a script that runs
`aws secretsmanager get-secret-value` **on the instance** (with the instance profile), writes the values to a
`0600` file under `/run`, starts the container with `--env-file`, and removes the file on exit. No secret value
is in the command Launchpad sends or in SSM's command history. A secret value that contains a newline is refused
rather than split into two variables.

Redeploy and rollback go through the same path and re-inject. Stop/start keeps the container's stored
environment.

## Who can reach the database

An instance holds `<env>-app-clients` **only when its app has an attached, ACTIVE database**. The deploy adds the
group to a new instance, adds or removes it on a running one (`ModifyInstanceAttribute`) when attachments
change. The database security group allows its port from that group and from nowhere else, so:

- a new app gets access by attaching a database, without any change to the database's rules;
- an app without an attachment cannot connect, even though it shares the VPC and the instance profile;
- the database is never open to a CIDR.

If an infrastructure predates the client group, the deploy stops with "reprovision the infrastructure" before
launching anything.

## Lifecycle

- **Create** (`POST /api/infrastructures/<id>/databases/`): accepted for `ecs_fargate` and `ec2`
  (`AwsAdapter.database_computes`), queued, applied by the provisioning worker, row goes `ACTIVE` from the
  Terraform outputs.
- **Delete one database**: row `DELETING`, next apply removes the module (final snapshot kept), row `DELETED`.
- **Delete infrastructure** is refused while databases are live. **Delete everything** (Nuke) renders the config
  with `skip_final_snapshot` unless "keep snapshots" is chosen, runs `terraform destroy`, then the tag sweep and
  verify, which already know every kind involved: `rds:db`, `rds:subgrp`, `secretsmanager:secret`,
  `ec2:security-group`, `ec2:subnet` (`teardown/resources.json`; pinned in `test_aws_teardown.py`). Cleanup is by
  tag and exact identifier, never by name prefix.

## IAM policy

No change. `policy.json` already grants `ec2:*`, `rds:*`, `secretsmanager:*` and `kms:*` to the deployment role,
which cover the subnets, groups and databases; the instance role is created by Terraform under the existing
`iam:*` grants. No policy version bump and no script-ref bump.

## Real-run checklist (not done)

Owner-approved account only, small instance classes, tear down afterwards. Record the result in `docs/REAL_RUN.md`.

1. EC2 infrastructure Active (an existing one proves the additive apply; a fresh one proves the cold path).
2. Create a PostgreSQL `db.t3.micro` database. Expect: apply adds two data subnets, the `app-clients` group,
   subnet group, database group, instance, secret; row `ACTIVE` with a host in the infra VPC.
3. Check the database security group: one ingress rule, port 5432, source `<env>-app-clients`. Check the instance
   is `publicly_accessible = false` and storage encrypted.
4. Deploy `examples/hello-launchpad` (or an app that connects) with the database attached. Expect the instance to
   hold both groups, `ORDERS_DB_*` in `docker inspect`, no password in the SSM command history, and a successful
   connection from the app.
5. Deploy a second app **without** the database; from it, confirm the port is unreachable.
6. Redeploy and roll back the first app; confirm it still connects. Stop/start the instance; confirm it still connects.
7. Detach the database and redeploy; confirm the instance drops the client group and can no longer connect.
8. Delete the database; confirm a final snapshot `lp-final-<id>` exists, then delete the snapshot.
9. Delete everything; confirm verify reports nothing tagged left (note the known terminated-instance tag index lag)
   and no `rds!` secret, subnet group or snapshot remains.
