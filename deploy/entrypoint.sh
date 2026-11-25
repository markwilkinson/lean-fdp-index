#!/bin/sh
set -e

# Cron jobs run in a minimal environment, not the container's own - write the actual
# LEAN_FDP_INDEX_* values (whatever docker-compose's environment:/env_file: actually
# injected) as cron's own native NAME=value lines directly into the crontab, rather
# than a sourced shell snippet. Confirmed live this matters: a `. file && cmd` snippet
# of plain (non-exported) `KEY=value` lines looked fine under `docker exec` - which
# injects the container's own env into whatever you exec into it, masking the bug -
# but the real cron daemon has no such injection, so the spawned job never actually
# saw the vars and crashed with a KeyError the first time it fired for real. Cron's
# own env-line syntax has no such export step to miss, and no shell-requoting of the
# secret values either. 0600, root-owned - cron's daemon (which reads this as root)
# needs nothing more, and this is the only place the Virtuoso password/API key sit in
# cleartext inside the image.
{
    printenv | grep '^LEAN_FDP_INDEX_'
    echo 'SHELL=/bin/sh'
    echo 'PATH=/usr/local/bin:/usr/local/sbin:/usr/bin:/bin'
    # Hourly, not daily (decision #23) - recheck-all only actually processes entries
    # whose own last_checked has crossed RECHECK_INTERVAL_HOURS (48h default), so this
    # just needs to fire often enough to catch each one reasonably close to when it's
    # due - a daily cron would bunch everything up at the one time it fires regardless
    # of each entry's own staggered due time, and would also make a single run's own
    # batch (and Champion QC load, if configured) much larger than it needs to be.
    echo '0 * * * * lean lean-fdp-index recheck-all >> /var/log/cron.log 2>&1'
} > /etc/cron.d/lean-fdp-index-recheck
chmod 0600 /etc/cron.d/lean-fdp-index-recheck

# /data is a bind mount (deploy/docker-compose.yml) for the rolling CSV failure log -
# its ownership comes from the host side regardless of what the image set at build
# time, so this has to happen here, at runtime, as root, before dropping to `lean`
# (which both the cron job and gunicorn need to write to it as).
mkdir -p /data
chown lean:lean /data

cron
tail -F /var/log/cron.log &

# Drop from root to the unprivileged `lean` user before exec'ing the actual server -
# same gosu-drop pattern Severance's entrypoints use, for the same reason (clean
# process tree, no TTY issues). `cron`'s own daemon (started above) keeps running as
# root in the background - inherent to how cron works, not avoidable without a
# different job runner - but every job IT spawns runs as `lean` via the /etc/cron.d
# 6-field syntax, and the long-lived foreground server never runs as root at all.
# --no-control-socket: gunicorn 26's runtime-control Unix socket (for `gunicornc`)
# defaults to a path under the CWD, which `lean` can't write to (and which we have no
# use for - nothing here ever calls `gunicornc`) - disabled outright rather than just
# making the directory writable, since it's a local management surface we don't use.
# --timeout 300: gunicorn's own default worker timeout (30s) silently kills a sync
# worker mid-request and the client just sees a generic 500 - fine for an ordinary web
# request, nowhere near enough for POST / registering a real FDP, which fetches and
# QCs every resource traversal/splitting discovers *sequentially*, one HTTP round trip
# at a time (confirmed live: a 30-second-default server killed a real registration of
# wp13's 89 resources, something that works fine CLI-side with no timeout at all -
# this isn't hypothetical, it broke real registrations in production).
exec gosu lean gunicorn --bind "0.0.0.0:${PORT:-5055}" --workers 2 --timeout 300 --no-control-socket lean_fdp_index.wsgi:app
