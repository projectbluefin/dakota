#!/bin/sh
# Pre-build deterministic man-db index caches for /usr/share/man (and /usr/man
# when present) into /usr/lib/dakota/man-db and let systemd-tmpfiles copy them
# into /var/cache/man when empty so `man -k` works on fresh installs.
# MAN_DISABLE_SECCOMP=1 avoids seccomp/fakecap friction inside the sandbox.
set -eu

LAYER_ROOT="${1:-/layer}"
MANDB_CACHE="${LAYER_ROOT}/usr/lib/dakota/man-db"
MANDB_CONF="$(mktemp)"
trap 'rm -f "$MANDB_CONF"' EXIT

mkdir -p "$MANDB_CACHE"
cat > "$MANDB_CONF" <<EOF
MANDATORY_MANPATH ${LAYER_ROOT}/usr/man
MANDATORY_MANPATH ${LAYER_ROOT}/usr/share/man
MANDB_MAP ${LAYER_ROOT}/usr/man ${MANDB_CACHE}/fsstnd
MANDB_MAP ${LAYER_ROOT}/usr/share/man ${MANDB_CACHE}
SECTION 1 n l 8 3 0 2 3type 5 4 9 6 7
EOF

MAN_DISABLE_SECCOMP=1 mandb -C "$MANDB_CONF" --create --no-straycats --quiet "${LAYER_ROOT}/usr/share/man"
if [ -d "${LAYER_ROOT}/usr/man" ]; then
  mkdir -p "${MANDB_CACHE}/fsstnd"
  MAN_DISABLE_SECCOMP=1 mandb -C "$MANDB_CONF" --create --no-straycats --quiet "${LAYER_ROOT}/usr/man"
fi
find "$MANDB_CACHE" -type d -name 'cat*' -empty -delete
if [ ! -s "${MANDB_CACHE}/index.db" ]; then
  echo "FATAL: pre-built man-db index is missing or empty at ${MANDB_CACHE}/index.db" >&2
  exit 1
fi
cat > "${LAYER_ROOT}/usr/lib/tmpfiles.d/man-db.conf" <<'EOF'
C /var/cache/man 0755 root root a:1w /usr/lib/dakota/man-db
x /var/cache/man/index*
x /var/cache/man/*/index*
EOF
