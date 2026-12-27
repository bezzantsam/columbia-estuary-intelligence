#!/usr/bin/env bash
# Throwaway local PostgreSQL cluster for Columbia Estuary Intelligence.
#
#   scripts/pg_local.sh start    create the cluster if needed, start it, create database "cei"
#   scripts/pg_local.sh stop     stop the server (data stays in .pgdata)
#   scripts/pg_local.sh status   say whether it is running (exit 0: yes, 3: no, anything else: cannot tell)
#   scripts/pg_local.sh reset    stop, DELETE .pgdata, start again empty
#   scripts/pg_local.sh url      print the connection URL (of the running server, if there is one)
#
# The cluster lives in <repo>/.pgdata (git-ignored), listens on 127.0.0.1 only and uses
# trust authentication with user "cei": there is no password and nothing secret here.
# Do not put real credentials in it and do not expose the port. Port of a new start: CEI_PG_PORT (default 55432);
# a running server keeps its port, also through reset.
# Needs initdb, pg_ctl, psql and createdb on PATH (tested with Homebrew PostgreSQL 17).
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PGDATA_DIR="${REPO_ROOT}/.pgdata"
PG_PORT="${CEI_PG_PORT:-55432}"
PG_HOST="127.0.0.1"
PG_USER="cei"
PG_DB="cei"
LOG_FILE="${PGDATA_DIR}/server.log"

need() {
    command -v "$1" >/dev/null 2>&1 || { echo "pg_local: '$1' not found on PATH (install PostgreSQL 15+)" >&2; exit 127; }
}

print_url() {
    echo "postgresql://${PG_USER}@${PG_HOST}:${PG_PORT}/${PG_DB}"
}

# postmaster.pid stays behind after a power cut, and its number may by now belong to another program,
# which pg_ctl would take for the server and signal. So that process must be postgres with this folder.
is_running() {
    local pid folder command port=""
    need ps
    [ -f "${PGDATA_DIR}/postmaster.pid" ] || return 1
    # Its lines: process, folder, start time, port. The last two may not be written yet.
    { read -r pid && read -r folder && { read -r _; read -r port; true; }; } <"${PGDATA_DIR}/postmaster.pid" || return 1
    [ "${folder}" -ef "${PGDATA_DIR}" ] || return 1         # a copied folder names the server of the original
    command="$(LC_ALL=en_US.UTF-8 ps -ww -p "${pid}" -o command= 2>/dev/null) "     # accents as they are
    local LC_ALL=C              # the range below means plain ASCII
    case "${command}" in
        *postgres" -D ${folder} "*)
            # From here on the port is the one it listens on, whatever CEI_PG_PORT says in this terminal:
            # another port could be the database of another copy of this project.
            PG_PORT="${port:-${PG_PORT}}"
            return 0 ;;
        *postgres" -D /"*)
            # Another folder, unless ps wrote the accents of this one in its own way.
            case "${folder}" in *[!\ -~]*) ;; *) return 1 ;; esac ;;
        *postgres" -D "*) ;;                                # started by hand with a relative path
        *) return 1 ;;
    esac
    # "Not running" would be a guess, and reset would delete the folder under a running server.
    echo "pg_local: cannot tell whether process ${pid} is the database of ${PGDATA_DIR}. Restart the computer and try again." >&2
    exit 1
}

do_start() {
    need initdb; need pg_ctl; need psql; need createdb
    if [ ! -f "${PGDATA_DIR}/PG_VERSION" ]; then
        echo "pg_local: creating cluster in ${PGDATA_DIR}"
        initdb -D "${PGDATA_DIR}" -U "${PG_USER}" --auth=trust --encoding=UTF8 --locale=C >/dev/null
    fi
    if is_running; then
        echo "pg_local: already running"
    else
        # Loopback TCP only; no unix socket (avoids socket-path length limits).
        pg_ctl -D "${PGDATA_DIR}" -l "${LOG_FILE}" -w -t 60 \
            -o "-p ${PG_PORT} -h ${PG_HOST} -c unix_socket_directories=''" start >/dev/null \
            || { echo "pg_local: server did not start; see ${LOG_FILE}" >&2; exit 1; }
        echo "pg_local: started on ${PG_HOST}:${PG_PORT}"
    fi
    if ! psql -h "${PG_HOST}" -p "${PG_PORT}" -U "${PG_USER}" -d postgres -Atqc \
            "SELECT 1 FROM pg_database WHERE datname = '${PG_DB}'" | grep -q 1; then
        createdb -h "${PG_HOST}" -p "${PG_PORT}" -U "${PG_USER}" "${PG_DB}"
        # Show and parse timestamps in UTC by default, whatever the machine's time zone is.
        psql -h "${PG_HOST}" -p "${PG_PORT}" -U "${PG_USER}" -d postgres -q \
            -c "ALTER DATABASE \"${PG_DB}\" SET timezone TO 'UTC'"
        echo "pg_local: created database ${PG_DB}"
    fi
    print_url
}

do_stop() {
    need pg_ctl
    if is_running; then
        pg_ctl -D "${PGDATA_DIR}" -m fast -w -t 60 stop >/dev/null
        echo "pg_local: stopped"
    else
        echo "pg_local: not running"
    fi
}

do_status() {
    need pg_ctl
    if is_running; then
        echo "pg_local: running on ${PG_HOST}:${PG_PORT} (data: ${PGDATA_DIR})"
    elif [ -f "${PGDATA_DIR}/PG_VERSION" ]; then
        echo "pg_local: stopped (data: ${PGDATA_DIR})"
        return 3
    else
        echo "pg_local: no cluster yet (run: scripts/pg_local.sh start)"
        return 3
    fi
}

do_reset() {
    do_stop
    # Only ever remove the directory this script created.
    case "${PGDATA_DIR}" in
        */.pgdata) ;;
        *) echo "pg_local: refusing to delete unexpected path ${PGDATA_DIR}" >&2; exit 1 ;;
    esac
    if [ -d "${PGDATA_DIR}" ]; then
        if [ ! -f "${PGDATA_DIR}/PG_VERSION" ]; then
            echo "pg_local: ${PGDATA_DIR} is not a PostgreSQL cluster; not deleting it" >&2
            exit 1
        fi
        rm -rf "${PGDATA_DIR}"
        echo "pg_local: deleted ${PGDATA_DIR}"
    fi
    do_start
}

case "${1:-}" in
    start)  do_start ;;
    stop)   do_stop ;;
    status) do_status ;;
    reset)  do_reset ;;
    url)    is_running || true; print_url ;;
    *) echo "usage: $(basename "$0") start|stop|status|reset|url" >&2; exit 2 ;;
esac
