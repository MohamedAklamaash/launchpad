#!/usr/bin/env bash
# Host health at a glance, read-only: one OK/WARN line per check, exit 1 if anything warns.
# Run as root on the host (container log sizes need it): sudo /opt/launchpad/doctor.sh
#
# Thresholds (environment):
#   DOCTOR_DISK_PCT=80        warn when a filesystem (/, Docker root, backups) is this full
#   DOCTOR_MEM_MIN_PCT=10     warn when MemAvailable drops below this share of RAM
#   DOCTOR_SWAP_PCT=50        warn when this much swap is in use
#   DOCTOR_RESTARTS=3         warn when a container has restarted this often
#   DOCTOR_LOGS_MB=600        warn when container json logs (rotated, 20m x 5 each) exceed this
#   DOCTOR_FILE_LOG_MB=50     warn when /var/log/launchpad-*.log grows past this
#   DOCTOR_CERT_DAYS=14       warn when the public certificate expires sooner
#   DOCTOR_BACKUP_HOURS=26    warn when the newest complete backup is older
#   DOCTOR_QUEUE_MAX=20       warn when a deploy/provision work queue holds more jobs than this
#   DOCTOR_QUEUE_READY_MINUTES=5   warn when a RabbitMQ queue has held ready messages this long
#   DOCTOR_CONSUMER_REPORT_MAX=180 warn when a worker's consumer liveness report is older (seconds)
#   DOCTOR_STATE_DIR=/var/lib/launchpad-doctor  where the queue backlog timestamps are kept
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")" || exit 1
# shellcheck source=lib.sh
. ./lib.sh
# shellcheck disable=SC1091
[ -f ./backup.conf ] && . ./backup.conf

DISK_PCT="${DOCTOR_DISK_PCT:-80}"
MEM_MIN_PCT="${DOCTOR_MEM_MIN_PCT:-10}"
SWAP_PCT="${DOCTOR_SWAP_PCT:-50}"
RESTARTS="${DOCTOR_RESTARTS:-3}"
LOGS_MB="${DOCTOR_LOGS_MB:-600}"
FILE_LOG_MB="${DOCTOR_FILE_LOG_MB:-50}"
CERT_DAYS="${DOCTOR_CERT_DAYS:-14}"
BACKUP_HOURS="${DOCTOR_BACKUP_HOURS:-26}"
QUEUE_MAX="${DOCTOR_QUEUE_MAX:-20}"
QUEUE_READY_MINUTES="${DOCTOR_QUEUE_READY_MINUTES:-5}"
CONSUMER_REPORT_MAX="${DOCTOR_CONSUMER_REPORT_MAX:-180}"
STATE_DIR="${DOCTOR_STATE_DIR:-/var/lib/launchpad-doctor}"
BACKUP_ROOT="${BACKUP_DIR:-/var/backups/launchpad}"
HOST="${SITE_ADDRESS:-$(grep -E '^SITE_ADDRESS=' .env 2>/dev/null | cut -d= -f2- || true)}"

warned=0
ok() { echo "OK    $*"; }
warn() { echo "WARN  $*"; warned=1; }
t() { timeout "${DOCTOR_TIMEOUT:-20}" "$@"; }

# ── disk ──
docker_root="$(t docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
seen=" "
for path in / "${docker_root:-/var/lib/docker}" "$BACKUP_ROOT"; do
    [ -e "$path" ] || continue
    mount=""; pct=""
    read -r mount pct < <(df -P "$path" 2>/dev/null | awk 'NR == 2 {gsub("%", "", $5); print $6, $5}')
    [ -n "${mount:-}" ] || continue
    case "$seen" in *" $mount "*) continue ;; esac
    seen="$seen$mount "
    if [ "$pct" -ge "$DISK_PCT" ]; then warn "disk $mount ${pct}% used (>= ${DISK_PCT}%, holds $path)"; else ok "disk $mount ${pct}% used"; fi
done

# ── memory ──
mem() { awk -v k="$1:" '$1 == k {print $2}' /proc/meminfo; }
total="$(mem MemTotal)"; avail="$(mem MemAvailable)"; swap_total="$(mem SwapTotal)"; swap_free="$(mem SwapFree)"
if [ -n "$total" ] && [ -n "$avail" ]; then
    pct=$(( avail * 100 / total ))
    if [ "$pct" -lt "$MEM_MIN_PCT" ]; then warn "memory available ${pct}% ($(( avail / 1024 )) MB)"; else ok "memory available ${pct}% ($(( avail / 1024 )) MB)"; fi
fi
if [ "${swap_total:-0}" -gt 0 ]; then
    pct=$(( (swap_total - swap_free) * 100 / swap_total ))
    if [ "$pct" -ge "$SWAP_PCT" ]; then warn "swap ${pct}% used"; else ok "swap ${pct}% used"; fi
else
    warn "no swap configured (RUNBOOK §3 adds 4 GB)"
fi

# ── containers ──
ids="$(t $C ps -aq 2>/dev/null || true)"
if [ -z "$ids" ]; then
    warn "no containers for this compose project (stack not deployed, or Docker unreachable)"
else
    bad=0; restarts=0; log_bytes=0; logs_readable=1
    # Only state fields and the log path: never env or config.
    while read -r name status health exit_code count policy log_path; do
        name="${name#/}"
        case "$status/$exit_code/$policy" in
            running/*) ;;
            exited/0/no) ;;   # one-shots (restart: "no"): migrations, tf-cache-perms
            *) warn "container $name is $status (exit $exit_code)"; bad=1 ;;
        esac
        if [ "$health" = unhealthy ]; then warn "container $name is unhealthy"; bad=1; fi
        if [ "$count" -ge "$RESTARTS" ]; then warn "container $name restarted $count times"; restarts=1; fi
        if [ -n "$log_path" ] && [ -r "$log_path" ]; then
            log_bytes=$(( log_bytes + $(du -cb "$log_path"* 2>/dev/null | awk 'END {print $1}') ))
        elif [ -n "$log_path" ]; then
            logs_readable=0
        fi
    done < <(t docker inspect -f '{{.Name}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} {{.State.ExitCode}} {{.RestartCount}} {{.HostConfig.RestartPolicy.Name}} {{.LogPath}}' $ids 2>/dev/null)
    [ "$bad" = 1 ] || ok "containers: $(wc -w <<<"$ids") present, none down or unhealthy"
    [ "$restarts" = 1 ] || ok "containers: none restarted $RESTARTS+ times"
    if [ "$logs_readable" = 0 ]; then
        warn "container log sizes unreadable (run as root)"
    elif [ $(( log_bytes / 1048576 )) -ge "$LOGS_MB" ]; then
        warn "container logs $(( log_bytes / 1048576 )) MB (>= $LOGS_MB MB)"
    else
        ok "container logs $(( log_bytes / 1048576 )) MB"
    fi
fi
for f in /var/log/launchpad-*.log; do
    [ -f "$f" ] || continue
    mb=$(( $(stat -c %s "$f") / 1048576 ))
    if [ "$mb" -ge "$FILE_LOG_MB" ]; then warn "$f is $mb MB (rotate or truncate it)"; else ok "$f $mb MB"; fi
done

# ── edge: certificate and, in tunnel mode, the connector ──
if [ -z "$HOST" ]; then
    warn "no SITE_ADDRESS in .env: certificate not checked"
else
    end="$(echo | t openssl s_client -connect "$HOST:443" -servername "$HOST" 2>/dev/null | openssl x509 -noout -enddate 2>/dev/null | cut -d= -f2)"
    end_s=""
    [ -z "$end" ] || end_s="$(date -d "$end" +%s 2>/dev/null || true)"
    if [ -z "$end_s" ]; then
        warn "certificate for $HOST: could not connect or read it"
    else
        days=$(( (end_s - $(date +%s)) / 86400 ))
        if [ "$days" -lt "$CERT_DAYS" ]; then warn "certificate for $HOST expires in $days days"; else ok "certificate for $HOST valid $days more days"; fi
    fi
fi
if [ "$EDGE_MODE" = tunnel ]; then
    if [ -n "$ids" ] && t $C exec -T gateway python -c "import urllib.request; urllib.request.urlopen('http://cloudflared:2000/ready', timeout=5)" >/dev/null 2>&1; then
        ok "cloudflared connector ready"
    else
        warn "cloudflared connector not ready (or the gateway is down)"
    fi
fi

# ── operational metrics (GET /api/v1/metrics/, read inside each container with its own token) ──
# shellcheck disable=SC2016
read_metrics='import os, re, sys, urllib.request
token = os.environ.get("METRICS_TOKEN", "").strip()
if not token:
    print("OFF"); sys.exit(0)
req = urllib.request.Request(f"http://localhost:{sys.argv[1]}/api/v1/metrics/", headers={"Authorization": f"Bearer {token}"})
body = urllib.request.urlopen(req, timeout=15).read().decode()
for line in body.splitlines():
    m = re.match(r"launchpad_(amqp_dead_letters|redis_queue_length|metric_collection_errors|amqp_consumer_connected|amqp_consumer_report_age_seconds)\{\w+=\"([^\"]+)\"\} ([0-9.e+]+)$", line)
    if m:
        print(m.group(1), m.group(2), int(float(m.group(3))))'
if [ -n "$ids" ]; then
    for target in application-service:8002 infrastructure-service:8003; do
        svc="${target%%:*}"
        if ! out="$(t $C exec -T "$svc" python -c "$read_metrics" "${target##*:}" 2>/dev/null)"; then
            warn "metrics: $svc did not answer /api/v1/metrics/"
            continue
        fi
        if [ "$out" = OFF ]; then ok "metrics: $svc endpoint off (METRICS_TOKEN unset)"; continue; fi
        problems=0
        while read -r kind name value; do
            case "$kind" in
                amqp_dead_letters) [ "$value" -gt 0 ] && { warn "metrics: $value message(s) in $name (manage.py inspect_dlq --org-events)"; problems=1; } ;;
                metric_collection_errors) [ "$value" -gt 0 ] && { warn "metrics: $svc could not read $name"; problems=1; } ;;
                amqp_consumer_connected) [ "$value" -eq 0 ] && { warn "metrics: the $name consumer is not connected to RabbitMQ (RUNBOOK §8b)"; problems=1; } ;;
                amqp_consumer_report_age_seconds) [ "$value" -gt "$CONSUMER_REPORT_MAX" ] && { warn "metrics: the worker consuming $name last reported ${value}s ago (RUNBOOK §8b)"; problems=1; } ;;
                redis_queue_length)
                    case "$name" in
                        *dlq*) [ "$value" -gt 0 ] && { warn "metrics: $value job(s) in $name (manage.py inspect_dlq)"; problems=1; } ;;
                        *:processing|*:delayed) ;;
                        *) [ "$value" -gt "$QUEUE_MAX" ] && { warn "metrics: $value job(s) waiting in $name (> $QUEUE_MAX)"; problems=1; } ;;
                    esac ;;
            esac
        done <<<"$out"
        [ "$problems" = 1 ] || ok "metrics: $svc queues, dead-letter queues and consumers clear"
    done
fi

# ── RabbitMQ: every queue Launchpad owns needs a consumer, and nothing may wait unconsumed ──
# Dead-letter queues are drained by hand (inspect_dlq) and their depth is a metrics check above;
# the legacy dns-writer queue only has a consumer while the legacy-dns profile runs.
if [ -n "$ids" ]; then
    if ! queues="$(t $C exec -T rabbitmq rabbitmqctl list_queues --quiet --no-table-headers name consumers messages_ready 2>/dev/null)"; then
        warn "rabbitmq: could not list queues"
    else
        dns_writer_up="$(t $C ps -q dns-writer 2>/dev/null || true)"
        mkdir -p "$STATE_DIR" 2>/dev/null || STATE_DIR="${TMPDIR:-/tmp}/launchpad-doctor"
        mkdir -p "$STATE_DIR"
        since_file="$STATE_DIR/queue-ready-since"
        [ -f "$since_file" ] || : > "$since_file"
        now="$(date +%s)"
        next_since=""
        problems=0
        while read -r name consumers ready; do
            [ -n "$name" ] || continue
            case "$name" in *.dlq) continue ;; esac
            case "$name" in *platform-dns-writer) [ -n "$dns_writer_up" ] || continue ;; esac
            if [ "$consumers" = 0 ]; then
                warn "rabbitmq: $name has no consumer ($ready message(s) ready): restart the worker that owns it (RUNBOOK §8b)"
                problems=1
            fi
            if [ "$ready" -gt 0 ] 2>/dev/null; then
                first="$(awk -v q="$name" '$1 == q { print $2 }' "$since_file")"
                first="${first:-$now}"
                next_since="$next_since$name $first"$'\n'
                if [ $(( now - first )) -ge $(( QUEUE_READY_MINUTES * 60 )) ] && [ "$consumers" != 0 ]; then
                    warn "rabbitmq: $name has had $ready message(s) waiting for $(( (now - first) / 60 )) min (RUNBOOK §8b)"
                    problems=1
                fi
            fi
        done <<<"$queues"
        printf '%s' "$next_since" > "$since_file"
        [ "$problems" = 1 ] || ok "rabbitmq: every queue has a consumer and no backlog"
    fi
fi

# ── backups ──
newest=""
while IFS= read -r d; do
    if [ -s "$d/SHA256SUMS" ] && [ -s "$d/postgres.gz.age" ] && [ -s "$d/mysql.gz.age" ] && [ -s "$d/mongo.gz.age" ]; then newest="${d%/}"; break; fi
done < <(ls -1dt "$BACKUP_ROOT"/*/ 2>/dev/null)
if [ -z "$newest" ]; then
    warn "no complete backup under $BACKUP_ROOT"
else
    hours=$(( ($(date +%s) - $(stat -c %Y "$newest/SHA256SUMS")) / 3600 ))
    if [ "$hours" -ge "$BACKUP_HOURS" ]; then warn "newest complete backup is ${hours}h old: $newest"; else ok "newest complete backup ${hours}h old: $(basename "$newest")"; fi
fi
if systemctl is-enabled launchpad-backup.timer >/dev/null 2>&1 || grep -q 'backup\.sh' <<<"$(crontab -l 2>/dev/null)"; then
    ok "backup schedule installed"
else
    warn "no backup schedule (systemd/launchpad-backup.timer or a root cron line)"
fi

# ── last release ──
last="$(ls -1t releases/*.json releases/*.failed 2>/dev/null | head -1)"
case "$last" in
    *.failed) warn "the last deploy failed: $(basename "$last" .failed) ($(cat "$last")); see the deploy output for whether it rolled back" ;;
    *.json) ok "last release $(basename "$last" .json)" ;;
    *) warn "no release recorded under releases/" ;;
esac

[ "$warned" = 0 ] && echo "doctor: all OK" || { echo "doctor: see WARN lines above"; exit 1; }
