FROM python:3.12-slim

# Plain public image, not a "hardened" vendor variant - same deliberate choice as
# Severance's Dockerfiles (own patching: rebuild on a new base tag + `pip install -U`,
# not a vendor-hardened image).

# cron: runs the daily recheck-all job inside the container (replaces FDP-Index-Proxy's
# cron-based ping - this project's whole point is that the Index no longer needs that
# proxy). gosu: drop from root to the unprivileged app user cleanly (same tool Severance
# uses, for the same reason - avoids su's TTY issues, clean process tree).
RUN apt-get update -qq && \
    apt-get install -y --no-install-recommends \
      cron \
      gosu \
    && rm -rf /var/lib/apt/lists/*

# Non-root user, UID pinned to 1000 (matches Severance's convention).
RUN groupadd -r -g 1000 lean && \
    useradd -r -u 1000 -g lean -d /app -s /sbin/nologin -c "Docker app user" lean

WORKDIR /app

# Dependency layer, cached separately from app code.
COPY pyproject.toml ./
COPY src/ ./src/
RUN pip install --no-cache-dir ".[deploy]"

ARG LEAN_FDP_INDEX_VERSION=0.6.0
LABEL org.opencontainers.image.title="lean-fdp-index" \
      org.opencontainers.image.version="${LEAN_FDP_INDEX_VERSION}" \
      org.opencontainers.image.description="Lean FDP Index: minimal, SPARQL-only FAIR Data Point Index"

# The real /etc/cron.d/lean-fdp-index-recheck (see decision #8/the periodic re-check
# scheduler in ARCHITECTURE.md) is written by entrypoint.sh at container startup, not
# here - it needs the actual runtime secrets (Virtuoso password, API key), which
# don't exist at build time. Just the log file the job appends to, every run, as the
# unprivileged `lean` user.
RUN touch /var/log/cron.log && chown lean:lean /var/log/cron.log

COPY deploy/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENV PORT=5055
EXPOSE 5055

# The one piece of local state this app keeps - the rolling CSV failure log
# (failure_log.py) - needs a volume, unlike everything else, which lives in Virtuoso.
# entrypoint.sh chowns this at startup (root, before dropping to `lean`) since a bind
# mount's ownership comes from the host side, not whatever this image set at build
# time - see deploy/docker-compose.yml's `index.cap_add` for the capability this needs.
ENV LEAN_FDP_INDEX_FAILURE_LOG=/data/failures.csv
VOLUME /data

# Starts as root (needed for `cron` itself and to install the crontab's captured
# env) - entrypoint.sh execs the actual web server via gosu, dropping to `lean`.
ENTRYPOINT ["/entrypoint.sh"]
