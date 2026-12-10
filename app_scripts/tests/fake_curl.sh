#!/bin/bash
# Stand-in `curl` for test_multi_infra_trust_policy.sh. Not shipped to customers.
#
# FAKE_CURL_CODE   HTTP status to report (default 202)
# FAKE_CURL_BODY   response body written to the -o file (default "{}")
# FAKE_CURL_EXIT   when set to a non-zero number, behaves like a connect failure: real curl
#                  still prints "000" for -w '%{http_code}' and then exits with that code.
# Every request body (-d, or the file named by -d @file) is appended to $FAKE_CURL_LOG.
# FAKE_CURL_ARGV_LOG, when set, gets the raw argv and FAKE_CURL_HEADERS_LOG the -H @file contents.
set -e
[ -n "${FAKE_CURL_ARGV_LOG:-}" ] && printf '%s\n' "$*" >> "$FAKE_CURL_ARGV_LOG"

OUT_FILE=""
WRITE_OUT=""
DATA=""
while [ $# -gt 0 ]; do
  case "$1" in
    -o) OUT_FILE="$2"; shift ;;
    -w) WRITE_OUT="$2"; shift ;;
    -d) DATA="$2"; shift ;;
    -H) case "$2" in @*) [ -n "${FAKE_CURL_HEADERS_LOG:-}" ] && cat "${2#@}" >> "$FAKE_CURL_HEADERS_LOG" ;; esac; shift ;;
  esac
  shift
done

case "$DATA" in
  @*) DATA="$(cat "${DATA#@}")" ;;
esac
[ -n "${FAKE_CURL_LOG:-}" ] && printf '%s\n' "$DATA" >> "$FAKE_CURL_LOG"

if [ "${FAKE_CURL_EXIT:-0}" != "0" ]; then
  echo "curl: (7) Failed to connect to launchpad.example port 443: Connection refused" >&2
  [ -n "$WRITE_OUT" ] && printf '000'
  exit "$FAKE_CURL_EXIT"
fi

[ -n "$OUT_FILE" ] && printf '%s' "${FAKE_CURL_BODY:-{\}}" > "$OUT_FILE"
[ -n "$WRITE_OUT" ] && printf '%s' "${FAKE_CURL_CODE:-202}"
exit 0
