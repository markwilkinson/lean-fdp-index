# sandbox/

A plain, single-container Virtuoso instance for local development - just the
triple store, nothing else. No Index app, no nginx proxy, no hardening
(`cap_drop`/non-root/etc.) - that's `deploy/`'s job, a separate, full 3-container
hardened stack meant for actually running the Index somewhere.

This one exists so you can run the Index app directly with plain Python
(`python3 -m lean_fdp_index.wsgi`, or the CLI), iterating on the code itself
without rebuilding a Docker image each time, while still talking to a real
Virtuoso rather than a mock. See the main [README.md](../README.md)'s "Running it
locally" section for the actual commands.

```sh
cd sandbox && docker compose up -d && cd ..

export LEAN_FDP_INDEX_VIRTUOSO_URL="http://localhost:18892"
export LEAN_FDP_INDEX_VIRTUOSO_PASSWORD="dba"
```

`database/` is Virtuoso's own binary database files - gitignored
(`sandbox/database/` in the top-level `.gitignore`), recreated automatically by
`docker compose up` if missing. Safe to delete if you want a completely fresh
store; nothing in this repo depends on its contents persisting.
