# compare-report-sql

Runs each `*.sql` report file in a directory against two MySQL servers (A and B) and compares
row count, a checksum of the rows, and the query time. Built for the MySQL 5.6 to 8.4 upgrade:
A is the old server, B the new one, both holding the same data.

Result rows are never printed, because the data may be patient data. The tool prints only counts,
checksums and timings. Needs Docker and Bash; the client is the `mysql:8.4` image.

```
MYSQL_PWD_A=... MYSQL_PWD_B=... ./compare-report-sql.sh \
  --a=db56.example.org:3306:openmrs --b=db84.example.org:3306:openmrs \
  --database=openmrs \
  --sql-dir=content/configuration/backend_configuration/reports/reportdescriptors/dataexports/sql \
  --param startDate=2024-01-01 --param endDate=2024-03-31 --param locale=en
```

Options: `--slow-factor` (default 2), `--slow-min-ms` (default 1000), and `--docker-network` (default
`host`; set it when the servers are reachable only from a Docker network, as the test does).

## Output

One tab-separated line per file:

`file  rows_a  rows_b  checksum_a  checksum_b  ms_a  ms_b  status`

- `same`: rows and checksum match.
- `slower`: results match, `ms_b` > `--slow-factor` x `ms_a`, and `ms_b` >= `--slow-min-ms`.
- `differs`: row count or checksum differ.
- `error:[a] ...` or `error:[b] ...`: the file failed on that server. The text is the first line of
  the server error cut at its first single quote and ended with `?`, since the server can quote data
  values (duplicate entry, bad date). The line number counts the parameter `set` statements the
  tool adds first.

Exit 1 if any file is `differs` or `error`. `slower` alone exits 0.

## How the runtime runs a report, and what this matches

The runtime is `SqlFileDataSetEvaluator` and `SqlRunner` in openmrs-module-reporting (the SQL data
exports in pihcore go through it, for example `StatusDataEvaluator` in pihcore):

- Parameters are not substituted into the text. The runtime runs one `set @name=value` statement
  per parameter, ahead of the file's own statements, in the same session. Report files therefore
  read `@startDate`, `@endDate`, `@locale`, `@location` and so on; there is no `:startDate` form,
  and the files under `dataexports/sql` use none. Files often create temporary tables first
  and then end with the result SELECT.
- Values: numbers and booleans are bare; dates are `'yyyy-MM-dd'`; anything else is a string with
  single quotes doubled. This tool does the same from `--param name=value`: `true`, `false` and
  numbers go in bare, everything else is quoted (so a date is passed as `2024-01-31`). No null.
- Statements are run one at a time in one session with autocommit off (and rolled back, since reports
  only query). The tool sets `autocommit=0` and lets the `mysql` client split the file.
- The runtime talks UTF-8, so the session is utf8mb4 on both servers (`set names utf8mb4`, ahead of
  `autocommit`). Without it the `mysql:8.4` client falls back to latin1, which makes `@` variables
  latin1: 8.4 then fails with "Illegal mix of collations" where the runtime does not, and values
  outside latin1 come back converted.
- Every statement that returns a result set adds its rows to the result. Normally only the final
  `SELECT` returns rows, so that is the result; if a file returns more than one result set, the
  rows of all of them are counted, as at runtime. Column names are not part of the checksum.

Checksum: rows come from `mysql --batch --skip-column-names` (one line per row), are sorted
(`LC_ALL=C`), and hashed with sha256. Order of rows is therefore ignored. Temporary sort files
live in a private temp directory that is removed on exit.

Differences from the runtime: the file is split by the `mysql` client, not by `SqlRunner`, so a
`-- delimiter` comment line is not honored (a plain `DELIMITER` line is); and the value format of
`--batch` output (such as dates and NULL) is the same on both servers, so it compares fine, but is
not what the runtime's JDBC driver would show.

## Passwords

`MYSQL_PWD_A` and `MYSQL_PWD_B` are handed to the client container as `MYSQL_PWD` through the
environment, never on a command line.

## Test

`./test-compare-report-sql.sh` starts throwaway MySQL 5.6 and 8.4 containers (names start with
`uhm3175-t9-`), checks `same`, `differs`, `error`, `slower`, the exit codes, parameters, multi-statement
files and that no row values appear in the output, and removes the containers when it finishes.

## Things to know

- A missing directory, or a directory with no `*.sql` files, exits 2 (as does bad usage).
- Each file runs once, A before B, with no warm-up. A cold cache can make the first file's timing
  slower on whichever server it runs on, and B always runs right after A on the same file.
- Parameter values are typed by shape: a string parameter that looks numeric (`007`, `12`) is passed
  bare, as a number. The runtime passes the Java type, so a numeric-looking String would be quoted.
- A SQL NULL and the string `NULL` hash the same, because `--batch` prints both as `NULL`.
- Liquibase changesets with `-- DELIMITER` lines are not report SQL and are out of scope; point
  `--sql-dir` at report SQL only.
