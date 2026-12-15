#!/bin/bash
#
# Runs every *.sql file in a directory against two MySQL servers and compares the
# result. See README.md. Never prints result rows: only counts, checksums, timings.

set -u

IMAGE="mysql:8.4"

usage() {
    cat <<USAGE
Usage: compare-report-sql.sh --a=<host:port:user> --b=<host:port:user> \\
         --database=<name> --sql-dir=<dir> [--param name=value ...]
         [--slow-factor=2] [--slow-min-ms=1000] [--docker-network=host]

Passwords come from the MYSQL_PWD_A and MYSQL_PWD_B environment variables.
Prints one line per file:
  <file> <rows_a> <rows_b> <checksum_a> <checksum_b> <ms_a> <ms_b> <status>
(tab separated). Status is same, slower, differs or error:<message>.
Exit 1 if any file is differs or error.
USAGE
}

A=""
B=""
DATABASE=""
SQL_DIR=""
SLOW_FACTOR=2
SLOW_MIN_MS=1000
NETWORK="host"
PARAMS=()

while [ $# -gt 0 ]; do
    case "$1" in
        -h|--help) usage; exit 0 ;;
        --a=*) A="${1#--a=}" ;;
        --b=*) B="${1#--b=}" ;;
        --database=*) DATABASE="${1#--database=}" ;;
        --sql-dir=*) SQL_DIR="${1#--sql-dir=}" ;;
        --slow-factor=*) SLOW_FACTOR="${1#--slow-factor=}" ;;
        --slow-min-ms=*) SLOW_MIN_MS="${1#--slow-min-ms=}" ;;
        --docker-network=*) NETWORK="${1#--docker-network=}" ;;
        --param)
            shift
            PARAMS+=("${1:-}") ;;
        --param=*) PARAMS+=("${1#--param=}") ;;
        *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done

if [ -z "$A" ] || [ -z "$B" ] || [ -z "$DATABASE" ] || [ -z "$SQL_DIR" ]; then
    usage >&2
    exit 2
fi
if [ ! -d "$SQL_DIR" ]; then
    echo "Not a directory: $SQL_DIR" >&2
    exit 2
fi
if [ -z "${MYSQL_PWD_A:-}" ] || [ -z "${MYSQL_PWD_B:-}" ]; then
    echo "MYSQL_PWD_A and MYSQL_PWD_B must be set" >&2
    exit 2
fi

IFS=: read -r HOST_A PORT_A USER_A <<<"$A"
IFS=: read -r HOST_B PORT_B USER_B <<<"$B"
if [ -z "$HOST_A" ] || [ -z "$PORT_A" ] || [ -z "$USER_A" ] || [ -z "$HOST_B" ] || [ -z "$PORT_B" ] || [ -z "$USER_B" ]; then
    echo "--a and --b must look like host:port:user" >&2
    exit 2
fi

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

# Same as the runtime (reporting module's SqlRunner.parseParametersIntoStatements):
# each parameter becomes "set @name=<value>" ahead of the file's own statements.
# Numbers and booleans go in bare, everything else (dates included, as yyyy-MM-dd)
# is quoted with single quotes doubled.
# utf8mb4 on both servers, as the runtime talks UTF-8. Set again after connecting because an 8.4 client
# asks for utf8mb4 with a collation 5.6 does not know, and 5.6 then falls back to its default (latin1).
# On the same line as autocommit, so error line numbers count as before.
SETUP="set names utf8mb4; set autocommit=0;"
for p in "${PARAMS[@]+"${PARAMS[@]}"}"; do
    name="${p%%=*}"
    value="${p#*=}"
    if [ "$name" = "$p" ] || [ -z "$name" ]; then
        echo "--param needs name=value, got: $name" >&2
        exit 2
    fi
    if [[ "$value" =~ ^-?[0-9]+(\.[0-9]+)?$ ]] || [ "$value" = "true" ] || [ "$value" = "false" ]; then
        sql_value="$value"
    else
        sql_value="'${value//\'/\'\'}'"
    fi
    SETUP="$SETUP"$'\n'"set @$name=$sql_value;"
done

# Runs one file on one server. Sets RESULT_ROWS, RESULT_CHECKSUM, RESULT_MS and,
# if the run failed, RESULT_ERROR.
#
# The runtime appends the rows of every statement that returns a result set, so
# --skip-column-names with --batch (one line per row) gives the same rows. utf8mb4, as the runtime
# talks UTF-8: the image's client would otherwise fall back to latin1 and make @-variables latin1. Rows
# are sorted and hashed on the way through and never stored or printed.
run_side() {
    local host="$1" port="$2" user="$3" password="$4" file="$5"
    local err="$WORK/err" count="$WORK/count" sum="$WORK/sum"
    local rc line
    : >"$err"
    echo 0 >"$count"

    { printf '%s\n' "$SETUP"; cat "$file"; } \
        | MYSQL_PWD="$password" docker run --rm -i --network "$NETWORK" -e MYSQL_PWD \
            --entrypoint bash "$IMAGE" -c '
                s=$(date +%s%N)
                mysql "$@"
                rc=$?
                e=$(date +%s%N)
                echo "MS:$(( (e - s) / 1000000 ))" >&2
                exit $rc' _ \
            -h "$host" -P "$port" -u "$user" --default-character-set=utf8mb4 \
            --batch --skip-column-names "$DATABASE" 2>"$err" \
        | LC_ALL=C sort -T "$WORK" \
        | awk -v cf="$count" '{ n++; print } END { print n + 0 > cf }' \
        | sha256sum | cut -d' ' -f1 >"$sum"
    rc="${PIPESTATUS[1]}"  # [0] is the input group, [1] is docker

    RESULT_ROWS="$(cat "$count")"
    RESULT_CHECKSUM="$(cat "$sum")"
    RESULT_MS="$(sed -n 's/^MS:\([0-9]*\)$/\1/p' "$err" | tail -n 1)"
    RESULT_ERROR=""
    if [ "${rc:-1}" -ne 0 ] || [ -z "$RESULT_MS" ]; then
        # First error line only. The server can quote values in messages (duplicate
        # entry, bad date), so the text is cut at the first single quote and ? added.
        # (Replacing quoted pairs would leak the tail of a value containing a quote.)
        line="$(grep -v '^MS:' "$err" | grep -v '\[Warning\]' | grep -v '^$' | head -n 1 \
            | tr -d '\t\r' | sed "s/'.*/?/" | cut -c1-200)"
        RESULT_ERROR="${line:-failed with exit code $rc}"
        RESULT_MS="${RESULT_MS:-0}"
        RESULT_ROWS="-"
        RESULT_CHECKSUM="-"
    fi
}

FAILED=0
FOUND=0
for file in "$SQL_DIR"/*.sql; do
    [ -f "$file" ] || continue
    FOUND=1

    run_side "$HOST_A" "$PORT_A" "$USER_A" "$MYSQL_PWD_A" "$file"
    ROWS_A="$RESULT_ROWS"; SUM_A="$RESULT_CHECKSUM"; MS_A="$RESULT_MS"; ERR_A="$RESULT_ERROR"
    run_side "$HOST_B" "$PORT_B" "$USER_B" "$MYSQL_PWD_B" "$file"
    ROWS_B="$RESULT_ROWS"; SUM_B="$RESULT_CHECKSUM"; MS_B="$RESULT_MS"; ERR_B="$RESULT_ERROR"

    if [ -n "$ERR_A" ]; then
        STATUS="error:[a] $ERR_A"
    elif [ -n "$ERR_B" ]; then
        STATUS="error:[b] $ERR_B"
    elif [ "$ROWS_A" != "$ROWS_B" ] || [ "$SUM_A" != "$SUM_B" ]; then
        STATUS="differs"
    elif awk -v a="$MS_A" -v b="$MS_B" -v f="$SLOW_FACTOR" -v m="$SLOW_MIN_MS" \
            'BEGIN { exit !(b > f * a && b >= m) }'; then
        STATUS="slower"
    else
        STATUS="same"
    fi

    case "$STATUS" in
        differs|error:*) FAILED=1 ;;
    esac

    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' "$(basename "$file")" \
        "$ROWS_A" "$ROWS_B" "$SUM_A" "$SUM_B" "$MS_A" "$MS_B" "$STATUS"
done

if [ "$FOUND" -eq 0 ]; then
    echo "No *.sql files in $SQL_DIR" >&2
    exit 2
fi
exit "$FAILED"
