#!/bin/bash
#
# Tests compare-report-sql.sh against throwaway MySQL 5.6 and 8.4 containers.
# Needs only Docker. Containers and the network are named uhm3175-t9-* and are
# removed on exit, including on failure.

set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TOOL="$HERE/compare-report-sql.sh"
PREFIX="uhm3175-t9"
NET="$PREFIX-net"
A_NAME="$PREFIX-a"
B_NAME="$PREFIX-b"
WORK="$(mktemp -d)"
FAILS=0

cleanup() {
    docker rm -f "$A_NAME" "$B_NAME" >/dev/null 2>&1
    docker network rm "$NET" >/dev/null 2>&1
    rm -rf "$WORK"
}
trap cleanup EXIT

check() {
    # check <description> <condition-result: 0 = pass>
    if [ "$2" -eq 0 ]; then
        echo "ok   - $1"
    else
        echo "FAIL - $1"
        FAILS=$((FAILS + 1))
    fi
}

# Throwaway password, passed to containers and the tool only through the environment.
export MYSQL_PWD_A="t9-throwaway-a"
export MYSQL_PWD_B="t9-throwaway-b"
printf 'MYSQL_ROOT_PASSWORD=%s\n' "$MYSQL_PWD_A" >"$WORK/env-a"
printf 'MYSQL_ROOT_PASSWORD=%s\n' "$MYSQL_PWD_B" >"$WORK/env-b"

cleanup_old() { docker rm -f "$A_NAME" "$B_NAME" >/dev/null 2>&1; docker network rm "$NET" >/dev/null 2>&1; }
cleanup_old
docker network create "$NET" >/dev/null || exit 1
docker run -d --name "$A_NAME" --network "$NET" --env-file "$WORK/env-a" mysql:5.6 >/dev/null || exit 1
docker run -d --name "$B_NAME" --network "$NET" --env-file "$WORK/env-b" mysql:8.4 >/dev/null || exit 1

# The image's init server has no network, so a successful connection over the
# network means the real server is up.
wait_for() {
    local name="$1" password="$2" i
    for i in $(seq 1 90); do
        if MYSQL_PWD="$password" docker run --rm --network "$NET" -e MYSQL_PWD mysql:8.4 \
            mysql -h "$name" -uroot -e 'select 1' >/dev/null 2>&1; then
            return 0
        fi
        sleep 2
    done
    echo "Timed out waiting for $name"
    return 1
}
wait_for "$A_NAME" "$MYSQL_PWD_A" || exit 1
wait_for "$B_NAME" "$MYSQL_PWD_B" || exit 1

setup_db() {
    local name="$1" password="$2" extra="$3"
    MYSQL_PWD="$password" docker run --rm -i --network "$NET" -e MYSQL_PWD mysql:8.4 \
        mysql -h "$name" -uroot <<SQL || exit 1
CREATE DATABASE openmrs;
USE openmrs;
CREATE TABLE t_same (id INT, name VARCHAR(40));
INSERT INTO t_same VALUES (1, 'SECRETVALUE-one'), (2, 'SECRETVALUE-two'), (3, 'SECRETVALUE-three');
CREATE TABLE t_diff (id INT, name VARCHAR(40));
INSERT INTO t_diff VALUES (1, 'SECRETVALUE-one'), (2, 'SECRETVALUE-two');
$extra
SQL
}
setup_db "$A_NAME" "$MYSQL_PWD_A" ""
setup_db "$B_NAME" "$MYSQL_PWD_B" "INSERT INTO t_diff VALUES (3, 'SECRETVALUE-extra');"

mkdir "$WORK/all" "$WORK/slow" "$WORK/multi"
echo "SELECT id, name FROM t_same;" >"$WORK/all/1_same.sql"
echo "SELECT id, name FROM t_diff;" >"$WORK/all/2_differs.sql"
# rank is reserved in 8.x
echo "SELECT id AS rank FROM t_same;" >"$WORK/all/3_error.sql"
echo "SELECT SLEEP(IF(VERSION() LIKE '8.4%', 1.5, 0.1));" >"$WORK/all/4_slower.sql"
# Error text that quotes a value
cat >"$WORK/all/5_error_value.sql" <<'SQL'
CREATE TEMPORARY TABLE d (n VARCHAR(40) PRIMARY KEY);
INSERT INTO d VALUES ('SECRETVALUE-dup'), ('SECRETVALUE-dup');
SQL
# Duplicate value containing an apostrophe: the message must be cut before it.
cat >"$WORK/all/6_error_apostrophe.sql" <<'SQL'
CREATE TEMPORARY TABLE d2 (n VARCHAR(40) PRIMARY KEY);
INSERT INTO d2 VALUES ('SECRETVALUE-O''Brien-dup'), ('SECRETVALUE-O''Brien-dup');
SQL
# Window function: a syntax error on 5.6 only, so the error is on A.
mkdir "$WORK/aonly"
echo "SELECT id, ROW_NUMBER() OVER (ORDER BY id) FROM t_same;" >"$WORK/aonly/7_error_a_only.sql"
cp "$WORK/all/4_slower.sql" "$WORK/slow/"

# The runtime (JDBC) talks UTF-8; a client that falls back to latin1 makes @-variables latin1 and
# fails or converts what the runtime does not.
mkdir "$WORK/charset"
echo "SELECT id FROM t_same WHERE @@character_set_client = 'utf8mb4' AND @@character_set_connection = 'utf8mb4' AND @@character_set_results = 'utf8mb4';" >"$WORK/charset/charset.sql"

# Temp table, SET, comments, and a final SELECT; parameters of each form.
cat >"$WORK/multi/multi.sql" <<'SQL'
-- comment line
set @limit_id = 2;
create temporary table tmp_ids as select id from t_same;
/* block
   comment */
select id from tmp_ids where id >= @limit_id and @label = 'O''Brien' and @flag = true and @startDate = '2024-01-31'
SQL

OUT="$WORK/all.out"
"$TOOL" --a="$A_NAME:3306:root" --b="$B_NAME:3306:root" --database=openmrs \
    --sql-dir="$WORK/all" --docker-network="$NET" >"$OUT" 2>"$WORK/all.err"
check "exit 1 when files differ or error" $([ $? -eq 1 ] && echo 0 || echo 1)
sed 's/\t[0-9a-f]\{64\}//g' "$OUT"

status_of() { awk -F'\t' -v f="$1" '$1 == f { print $8 }' "$OUT"; }
check "same" $([ "$(status_of 1_same.sql)" = "same" ] && echo 0 || echo 1)
check "differs" $([ "$(status_of 2_differs.sql)" = "differs" ] && echo 0 || echo 1)
check "error" $(status_of 3_error.sql | grep -q '^error:\[b\]' && echo 0 || echo 1)
check "slower" $([ "$(status_of 4_slower.sql)" = "slower" ] && echo 0 || echo 1)
check "error with quoted value" $(status_of 5_error_value.sql | grep -q '^error:' && echo 0 || echo 1)
check "row counts for differs file are 2 and 3" $(awk -F'\t' '$1 == "2_differs.sql" && $2 == 2 && $3 == 3 { f = 1 } END { exit !f }' "$OUT" && echo 0 || echo 1)
check "no row values in output or stderr" $(cat "$OUT" "$WORK/all.err" | grep -q SECRETVALUE && echo 1 || echo 0)
check "error with apostrophe in value is cut at the first quote" $(status_of 6_error_apostrophe.sql | grep -q '^error:\[a\] ERROR 1062 (23000) at line [0-9]*: Duplicate entry ?$' && echo 0 || echo 1)
check "no fragment of the apostrophe value in output or stderr" $(cat "$OUT" "$WORK/all.err" | grep -qE 'Brien|dup|SECRET' && echo 1 || echo 0)

"$TOOL" --a="$A_NAME:3306:root" --b="$B_NAME:3306:root" --database=openmrs \
    --sql-dir="$WORK/aonly" --docker-network="$NET" >"$WORK/aonly.out" 2>&1
check "exit 1 when the error is on A only" $([ $? -eq 1 ] && echo 0 || echo 1)
check "error on A only is error:[a]" $(grep -q 'error:\[a\] ERROR 1064' "$WORK/aonly.out" && echo 0 || echo 1)

"$TOOL" --a="$A_NAME:3306:root" --b="$B_NAME:3306:root" --database=openmrs \
    --sql-dir="$WORK/slow" --docker-network="$NET" >"$WORK/slow.out" 2>&1
check "exit 0 when only slower" $([ $? -eq 0 ] && echo 0 || echo 1)
check "slower reported" $(grep -q 'slower$' "$WORK/slow.out" && echo 0 || echo 1)

"$TOOL" --a="$A_NAME:3306:root" --b="$B_NAME:3306:root" --database=openmrs \
    --sql-dir="$WORK/multi" --docker-network="$NET" \
    --param label="O'Brien" --param flag=true --param startDate=2024-01-31 >"$WORK/multi.out" 2>&1
check "multi-statement file with parameters: exit 0" $([ $? -eq 0 ] && echo 0 || echo 1)
check "multi-statement file takes the final result (2 rows)" $(awk -F'\t' '$2 == 2 && $3 == 2 && $8 == "same" { f = 1 } END { exit !f }' "$WORK/multi.out" && echo 0 || echo 1)

"$TOOL" --a="$A_NAME:3306:root" --b="$B_NAME:3306:root" --database=openmrs \
    --sql-dir="$WORK/charset" --docker-network="$NET" >"$WORK/charset.out" 2>&1
check "connects as utf8mb4, like the runtime (3 rows on each side)" $(awk -F'\t' '$2 == 3 && $3 == 3 { f = 1 } END { exit !f }' "$WORK/charset.out" && echo 0 || echo 1)

if [ "$FAILS" -ne 0 ]; then
    echo "$FAILS check(s) failed"
    exit 1
fi
echo "all checks passed"
