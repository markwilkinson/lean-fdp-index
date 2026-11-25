# Lean FDP Index — architecture & design decisions

*Written for: the ERDERA Data Services Hub team (WP13–15) and anyone maintaining or extending this
index. Captures the architecture agreed between Mark Wilkinson and Claude on 2026-10-23, including
the reasoning behind each decision, so the "why" survives even if the people involved don't.*

## Why this exists

The production ERDERA VP FDP Index (the FAIRDataTeam Java reference implementation) requires every
record to carry `fdp-o:FAIRDataPoint` typing and hard-coded LDP containment triples (`ldp:contains`,
`ldp:BasicContainer`/`DirectContainer`) before it will ingest anything. That requirement exists only
because the reference implementation's generic admin UI lets operators invent arbitrary custom
"child" resource types (`ejp:BioBank`, `PatientRegistry`, `Guideline`...) with no single predictable
connecting predicate, so its own internal crawler falls back to injecting LDP breadcrumbs it can
always follow regardless of which "real" predicate was chosen.

The practical cost: **plain DCAT — the vast majority of datasets published in Europe — cannot be
ingested at all** without a painful translation layer (see `FDP-Index-Proxy` in this user's `/CODE`
folder, whose HANDOFF.md documents a multi-month saga of registry persistence bugs, cache races,
and retry storms, entirely caused by having to *fake* a reference-implementation-compatible
push-ping on behalf of FDPs that were never built to do that).

An audit of the live production Index on 2026-10-23 (see `erdera/report/` in this repo) confirmed the scale
of the problem directly: 8 of 32 registered entries carried zero usable metadata, and 73 of 121
`dcat:DataService` records were dead.

**The goal:** a minimal, SPARQL-only Index that accepts plain DCAT with no FDP-specific typing or
LDP requirement; checks liveness itself (pull) instead of relying on the record pinging it (push);
is mostly self-curating (harshly prunes what stops responding, since re-registration is trivial);
and reuses the Virtuoso/LDP Docker pattern already used across this user's other projects.

## Key design decisions

### 1. No generic crawler — registration is just `(resource URI, fetch URL)`

Ingestion is one HTTP GET of the whole graph at the given URL, loaded into its own named graph
(graph IRI = the resource URI). If a publisher's catalog is split across several files, each file
is registered separately as its own tuple → its own named graph. The link between them (whatever
predicate the publisher used — `dcat:service`, `dct:hasPart`, anything) already exists as an
ordinary triple in whichever graph declared it; once both graphs are in the same store, a SPARQL
query over the union of graphs reconnects them with no traversal code anywhere.

**Adopted as v1, explicitly provisional** — revisit if cross-graph queries prove too awkward once
there's something real to query against.

**Reversed 2026-10-30 - "no crawler" didn't survive contact with a real reference-implementation
FDP.** Registering `https://w3id.org/duchenne-fdp` by hand and fetching it live showed exactly the
single-resource-delivery pattern decision #2 already describes: the FDP's own document only points
at its Catalog (`fdp:metadataCatalog`), which only points at its Dataset (`dcat:dataset`), which
only points at its Distribution and DataServices - each one only a pointer, never bundled. A real
record can have hundreds of these pointers several hops deep, and nobody registering one is going
to walk that chain and register each node by hand. Registration now **traverses**: a curated,
deliberately small set of containment predicates (`TRAVERSAL_PREDICATES` in `vocab.py` -
`fdp:metadataCatalog`, `dcat:dataset`, `dcat:distribution`, `dcat:service`, `dcat:accessService`,
`ldp:contains`, `dct:hasPart` - never every URI-valued predicate, which would try to "ingest"
ontology terms, logos, and license pages as if they were FDP resources) is followed automatically,
recursively, for any pointer whose target isn't already described in a document already in hand.

This folds together with a second realization, prompted directly by the user: the VP Portal's
discovery queries need **every** VPDiscoverable resource individually taggable/manageable, and that
requirement doesn't go away just because several resources happened to arrive in one bundled
document instead of needing separate fetches. So "traversal" (a pointer needing its own fetch) and
"splitting" (an entity already sitting in a document in hand) turned out to be the same operation
with a shared trigger - `traverse.is_discoverable`: a core DCAT type (`Catalog`/`Dataset`/
`Distribution`/`DataService`, same as decision #9's injection scope), or a custom type (e.g. a
publisher's own `ejp:BioBank`) that's already natively tagged `ejprd:vpConnection
ejprd:VPDiscoverable`. Every such entity - whether reached by traversal or found bundled - gets its
own named graph and its own independently-tracked registry entry, duplicating data into the store
if that's what it takes (`ingest.py`'s `_split_bundled_entities`), extracted via a Concise Bounded
Description (`traverse.describe` - the entity's own triples plus any blank nodes hanging off it).
The document that was actually fetched is still stored in full, unreduced, under its own graph too
- nothing is lost by also splitting entities out of it, since the Portal's queries run over the
union of all graphs regardless of which specific graph a triple lives in.

The cross-document containment link gets the same `dct:hasPart` normalization decision #3 already
does for same-document links - added to the parent's own stored graph, not the child's.

The periodic recheck (decision #8) re-traverses on every run, not just at first registration, so a
publisher adding a new child later is picked up automatically - the self-curating philosophy
extended to "new children appearing," not just "existing children dying."

**Verified live against the real Duchenne FDP** (not a fixture): registering just the root URI
discovered and registered 8 further entities (a Catalog, a Dataset, a Distribution, and 5 live
DataServices) across 3 levels of traversal depth, correctly skipped 4 further pointers that turned
out to be dead/stale links in the source FDP's own data (`HTTP 404` on fetch - reported, not
silently dropped, and didn't block anything else from registering), and - the actual point of all
this - the fixed `vp_level1_query.sparql`/`vp_level2_query.sparql` (`ERDERA/WP13.3_document_based_fdp#1`)
correctly found every one of the 9 successfully-registered entities.

### 2. Named-graph shapes will be inconsistent, and that's OK

An early version of this plan assumed most submissions would arrive as one bundled file containing
a whole Catalog→Dataset→Distribution→DataService tree, based on an audit of the current production
Index's harvested data. **That assumption was wrong, and it's worth recording why:** almost every
current entry was authored via the FDP reference implementation's editor, and querying *that*
software for a single resource returns *only* that resource's own triples — the "everything bundled
together" shape we saw came from the *old Index's own* pre-assembled `/data` dump, which had already
done LDP-based crawl-and-bundle work internally before we ever saw it.

Real submissions going forward will be a genuine mix: one file with the whole tree, a lone Dataset
with nothing else, a Catalog and a related Dataset registered as two separate files, etc. Named
graphs in the store will therefore hold wildly different combinations of resource types.

Decided this does **not** need a new mechanism: SPARQL queried over the union of graphs (the
normal/default mode) doesn't care which graph a triple physically lives in, each registration's
`CLEAR GRAPH` + reload stays cleanly scoped to only what *it* contributed regardless of bundle size,
and the QC/liveness pass (below) already scans for "whatever DCAT types are present" rather than
assuming a fixed shape. **The ingestion/QC design must be shape-agnostic from day one** — never
assume a registration contains any particular combination of resource types. Revisit this decision
only if real SPARQL query-writing against the mixed shapes turns out to be genuinely awkward.

### 3. `dct:hasPart` replaces LDP as the generic containment convention — in our copy only

Going forward, `dct:hasPart` is the documented convention for "this resource contains a
non-core-DCAT child" (replacing `ldp:contains`). At ingestion time, the service auto-injects a
`dct:hasPart` triple (parent → child) whenever it can detect existing parentage via some other
predicate and `dct:hasPart` isn't already present — purely additive, purely inside our own Virtuoso
graph.

**This never touches the source FDP's own published data, and never touches the current production
reference-implementation Index** — so it carries no interoperability risk to either system.

### 4. Public SPARQL endpoint: open, no auth, read-only

Matches Virtuoso's default behavior as long as the anonymous SPARQL role is never granted
`SPARQL_UPDATE`/INSERT rights — no extra configuration needed, just don't grant it. Acknowledged
as a real security tradeoff (open to query-based attacks) but accepted as sufficient for now.

### 5. Ingestion/registration is a separate, authenticated, privileged path

Not part of the public SPARQL surface. Protected with a simple API key / Bearer token, the same
pattern as the current production Index's own API keys.

**Reversed 2026-10-31 for the registration path specifically - see decision #13.** The "same
pattern as the current production Index's own API keys" assumption turned out to be wrong: reading
the actual FAIR Data Point reference implementation's source (`IndexPingController`) showed its
registration ("ping") endpoint has no API key at all - it's open, relying on rate limiting instead.
Recheck (`/entries/recheck`) and delete (`/entries/delete`) remain Bearer-protected exactly as
decided here; only registration changed.

### 6. QC policy: reject only if seriously broken; otherwise accept with a warning

Severe failures — empty/unparseable harvest, or the registered URI not actually described in the
fetched graph at all — are rejected outright, nothing is stored. Anything short of that (e.g. some
individual dead `DataService`(s) inside an otherwise-good bundle) is **accepted**, with the problem
recorded as a warning in the registry status rather than blocking ingestion.

QC reuses the exact methodology developed for the production-Index audit (`erdera/report/` in this repo):
empty-harvest detection, per-`DataService` liveness check via `endpointURL` (or `landingPage` for
the `DataService2` convention, per the EJP-RD "algorithmic/plotting service" distinction) with
`dct:type` captured, and a sanity check that the registered URI is actually a subject in the fetched
graph.

### 7. Registry is RDF too, in its own public graph — no separate database

One dedicated named graph in the same Virtuoso store holds `uri`, `url`, `status`, `lastChecked`,
`consecutiveFailures`, and `qcNotes` as plain triples, queryable through the same open SPARQL
endpoint. This keeps the whole system's operational state inside the one store, minimizing
deployment footprint.

Added 2026-10-30: the registry also caches each entry's `dcterms:title`, captured at ingest/
re-check time. Title isn't operational state - it already lives in the resource's own data graph
- but caching it here lets the admin UI's listing (decision #11) sort and page entries with one
query against this one small graph, instead of a second cross-graph query per entry against
however-many-hundred separate data graphs.

### 8. Self-curating, harsh pruning — the "ping" replacement

A record that keeps failing its periodic re-check is **deleted outright**, not just flagged.
Re-registration is trivial, so there's no reason to keep dead weight around waiting for a human
audit (unlike the production Index today, which required exactly this kind of manual audit to find
73 dead `DataService`s).

Concrete rule: delete when **either** 3 consecutive failed re-checks **or** more than 7 days since
the last successful check have accumulated — whichever comes first. Both constants are easily
tunable later; the daily cron interval is equally adjustable with no architectural impact.

This is the literal replacement for "the record pings the Index": the Index now checks for
existence itself, pull-based, and prunes itself autonomously.

### 9. Portal-discoverability is a first-class QC concern, separate from liveness

Added 2026-10-24, prompted by the real goal of this project: a partner needs to actually *find*
things in this Index via the ERDERA VP Portal, not just know they're alive. The Portal's own
production queries (`vp_level1_query.sparql`, `vp_level2_query.sparql` in
[ERDERA/WP13.3_document_based_fdp](https://github.com/ERDERA/WP13.3_document_based_fdp/tree/master/queries))
require, as **non-optional, literal triple patterns** (no RDFS/OWL inference):

- Every discoverable resource needs `?resource a dcat:Resource` **explicitly** (even though every
  `dcat:Catalog`/`Dataset`/`Distribution`/`DataService` already *is* one per the ontology - the
  query doesn't infer it) and `?resource ejprd:vpConnection ejprd:VPDiscoverable` **explicitly**
  (not inherited from a parent, not a default).
- A `dcat:DataService` additionally needs `dcterms:type` as a **required** triple (Level 2 treats
  it exactly like `dcterms:title` - not `OPTIONAL`). Missing it makes the service invisible
  regardless of whether its endpoint is alive.

**Empirical check against the 2026-10-23 production-Index backup** (verified three independent
ways after the user pushed back on how bad the number looked - raw grep with no RDF parser
involved, checking a second, older `http://purl.org/ejp-rd/vocabulary/` namespace some publishers
still use instead of the query's actual `https://w3id.org/ejp-rd/vocabulary#`, and cross-checking
arithmetic against the morning's independent liveness audit): of 121 real `dcat:DataService`
records, only 3 (2%) are *both* alive and visible to the Portal's own query - liveness and
Portal-visibility are almost entirely uncorrelated failure modes. Of 54 Catalogs, only 22 (40%)
satisfy Level 1's requirements.

**Response, split by what we can and can't safely do automatically** (refined through several
rounds of discussion the same day - the back-and-forth is worth keeping on record since the
reasoning is non-obvious):

- `dcat:Resource` typing and `vpConnection`/`VPDiscoverable` are both auto-injected into our own
  copy, unconditionally, for every `dcat:Catalog`/`Dataset`/`Distribution`/`DataService` - same
  non-interference guarantee as the `dct:hasPart` injection (decision #3). The reasoning differs
  between the two, though both land on "always inject":
  - `dcat:Resource` is pure ontology boilerplate - every core-typed resource already *is* one, the
    query just doesn't infer it. Nothing for a publisher to decide here at all.
  - `vpConnection`/`VPDiscoverable` looked at first like a genuine publisher choice worth
    respecting (an earlier draft of this section only emitted a low-severity notice and never
    injected it, matching "it's fine to not want to be found"). That was wrong: registering a
    resource with this Index *is* the opt-in - requiring a second, separate flag on top of that is
    redundant (if you don't want to be seen, don't register), and this is exactly why
    `FDP-Index-Proxy` already injects the same property for the same reason. `ejprd:VPInvisible` is
    also deprecated - it's never checked; lack of `VPDiscoverable` alone means invisible, and this
    Index always provides it, so the deprecated marker is simply ignored if present.
- `dcterms:title` and `dcterms:type` carry real information only the publisher has, so they are
  never fabricated - `qc.py` reports them instead, but at two deliberately different severities.
  Missing `dcterms:title` on any Catalog/Dataset/Distribution/DataService is a normal **warning**
  (accept-with-warning, not reject - consistent with decision #6 and the "a dead nested
  sub-resource doesn't block the rest of a bundle" precedent): there's no legitimate reason for a
  DCAT resource to have no title at all.
- Missing `dcterms:type` on a `dcat:DataService`, by contrast, went through a real back-and-forth
  the same day before landing on **notice**, not warning - worth keeping on record. The initial
  instinct (strong warning, "absolutely not acceptable... discoverable or not") was prompted by the
  user, reacting to how bad the empirical Portal-visibility numbers looked. On reflection, the user
  walked it back: plain DCAT commonly omits `dcterms:type` on a `DataService` and it is still
  entirely valid DCAT - treating its absence as a defect on par with a dead endpoint would flag
  "all kinds of public interfaces" that are perfectly fine, just not yet enriched for the ERDERA VP
  specifically. So this is now a low-severity **notice** (QcReport.notices, not .warnings - doesn't
  affect the accept/reject verdict), same "heads up, not an admonishment" treatment as
  `vpConnection`, while still keeping the actionable guidance (the known EJP-RD service-type URIs,
  e.g. the Beacon v2 types) since that part of the finding remains useful. It still fires regardless
  of whether the service is also dead (unrelated defects, both worth surfacing) and regardless of
  whether the service exposes an `endpointURL` or only a `landingPage` (the `DataService2`
  convention does not exempt it - per the user, "if you offer a data service (even via a landing
  page) we need to know what the service DOES," so this is still always surfaced, just gently).
- **A sharper caveat the user raised afterward**: the Portal doesn't just use `dcterms:type` for
  generic discovery - it specifically filters for the known Beacon type URIs before it will attempt
  to issue Beacon-protocol queries against a `DataService` at all. Having *some* `dcterms:type` is
  enough to satisfy `vp_level2_query.sparql`'s generic pattern, but not enough to actually be
  queried as a Beacon. Rather than guess this from the service's name/IRI, `beacon.py` actually
  probes the live endpoint with a real, read-only GET and checks the response for a `beaconId`
  field - the one thing the GA4GH Beacon v2 Framework spec guarantees on every compliant Beacon's
  info response, regardless of which entity types or extensions a given implementation supports.
  Only probed when the service is alive and not already typed as a known Beacon - never for a dead
  endpoint or one already correctly declared. When the probe confirms it, `qc.py` emits a sharper,
  specific notice ("you are registering a beacon without declaring it") instead of the generic
  missing-type one - still a notice, not a warning, for the same reason as above.
- **Deliberately scoped to the 4 core DCAT types only, not yet extended to custom non-core resource
  types** (`BioBank`, `PatientRegistry`...) - scanning every typed subject for this would also hit
  auxiliary blank nodes (`vcard:Agent` contact points, `dct:RightsStatement`, SPAR identifiers...)
  that aren't independently-discoverable resources at all, producing meaningless noise. Extending
  correctly to custom types (ideally by reusing whatever `dct:hasPart` already linked, after
  decision #3's injection runs) is a known, flagged gap for a follow-up pass.

### 10. Implementation language: Python, not Ruby

This reverses the user's usual stack choice (Ruby/Sinatra, used in `FDP-Index-Proxy`,
`FDP-Client-Ruby`, `FTR-Ruby`) specifically for this project. Rationale: this is shared
infrastructure other people may eventually need to maintain, and the user's wider research
community is predominantly Python — optimizing for successor-readability outweighs stack
consistency with the user's other, personally-maintained tools. Uses `rdflib` (already proven in
the production-Index audit for parsing/classification) plus a minimal web framework (Flask or
FastAPI) for the one authenticated ingestion endpoint. Virtuoso itself is unaffected by this
choice — it's language-agnostic either way.

### 11. Admin UI: one static HTML page, server-side sort/page, no build step

Added 2026-10-30. A single `static/index.html` (vanilla JS, no framework/bundler) served by the
same Flask app at `/`, listing registered entries with a Ping and Delete button per row, plus a
one-field form to register a new URL (the field becomes `clientUrl` - decision #13 - used as both
the registered URI and the fetch URL).

**Updated 2026-10-31 for decision #13:** registering a split URI/fetch-URL pair (where the
resource's own identifying URI differs from the URL its RDF is fetched from) is no longer possible
through the HTTP API at all, only through the CLI (`lean-fdp-index register <uri> <url>`) - the
reference-implementation-compatible `clientUrl` field has no way to express two different values.
A known, accepted narrowing of the HTTP API's capability in exchange for drop-in compatibility.

**Updated again 2026-10-31, same day, for decision #13's further extension:** there is no longer a
separate recheck endpoint at all - "Ping" now calls the exact same open `POST /` as registering a
new URL, since re-registering an already-known one has an identical effect on success (fresh fetch,
fresh store, title/type/warnings refreshed, failure count reset to 0). Caught live, by the user,
that the first cut of this left "Ping" still Bearer-protected while registration itself had just
become open - "one protected route and one open route, both publicly known, does nothing for us"
applies just as much to recheck-vs-register as it did to the original two registration routes.
`/entries/delete` is now the *only* authenticated route left: the one genuinely irreversible action
(no "just re-register it" undo), as distinct from register/ping/list, which are all safe to repeat.
One real behavior change, confirmed and accepted: a manually-triggered ping that fails does nothing
to the registry at all now (`ingest()` never touches an existing entry on REJECT, by design) -
only the scheduled cron's `recheck-all` (which calls `scheduler.recheck_entry` directly in Python,
entirely unaffected by this route removal) still advances the consecutive-failure count and
auto-deletes past the threshold. Self-curation remains fully automatic; a human clicking "Ping" no
longer has any pruning side effect, which is arguably more correct than before (pruning driven by
the scheduled check, not by whoever happens to be looking at the admin UI at the time).

Anticipating several hundred registered entries by the end of the project, sorting and pagination
happen in the SPARQL query (`registry.list_entries`'s `ORDER BY`/`LIMIT`/`OFFSET` against the
registry graph), not by pulling every entry into Python first - see decision #7's title-caching
note. Hit a real Virtuoso gotcha doing this: `ORDER BY` on an inline expression silently sorts
wrong; the expression must be bound to a projected variable first (see the
`reference_virtuoso_order_by_gotcha` memory note). Verified against the sandbox: register, sorted/
paginated list, re-check, and delete (including confirming the deleted entry's *data* graph is
actually gone, not just its registry entry) all exercised end-to-end over real HTTP against a real
Virtuoso instance.

**Extended same day, after decision #1's traversal/splitting revision:** each registered entry now
also caches a human-readable resource type (`ingest._type_of` - the entity's own core DCAT type, or
`fdp:FAIRDataPoint` as a fallback for a reference-implementation root, which typically carries
neither), shown as its own Type column - the same "cache it in the registry so the listing UI
doesn't need a second query per entry" reasoning as the existing title cache. The register form's
status line now lists each warning/notice/unreachable-discovery-failure individually (with the
failing URI and reason) instead of a bare verdict - the admin UI previously discarded this detail
even though the API already returned it, confirmed live after a user registering the real Duchenne
FDP through the UI saw no failure report at all for its 4 dead pointers. The page itself was
restyled using the palette/shadow/button tokens from the `templatemo_633_celadon` design template
(placed in `static/`, not committed - see `.gitignore`), with rows alternating between a flat and a
sunken background for readability, and a small logo mark ("Convergent Signal": independent records,
each a different size, each with one line to a shared hub - chosen over two other directions after
live comparison) added to the header and wired up as the page's favicon.

## Components

### Storage — Virtuoso

Reuses `/home/osboxes/CODE/new_virtuoso_ldp/docker-compose.yml`'s pattern (`markw/ldp_server_2026`
image, ports 8890 + 1111, `./database` volume). Two graph categories:

- One named graph per registered resource, graph IRI = the resource URI itself (shapes vary per
  decision #2 above — expected and fine).
- One shared registry graph holding registration + status metadata as plain triples (decision #7).

No application-level database — everything is RDF, queryable through the one public endpoint.

### Ingestion/registration service

Python (`rdflib` + Flask). `src/lean_fdp_index/`: `fetch.py` (content-negotiated GET + liveness
check), `qc.py` (the QC pipeline below), `normalize.py` (our-copy-only enrichment), `traverse.py`
(discoverable-entity detection, CBD extraction, containment-predicate traversal targets - decision
#1's revision), `beacon.py` (live Beacon-v2 probing), `failure_log.py` (rolling CSV rejection log -
see its own decision below), `store.py` (Virtuoso Graph Store Protocol + Digest auth), `registry.py`
(registry-graph RDF), `ingest.py` (orchestration: fetch → QC → normalize → split/traverse → store →
register, recursively), `app.py` (`GET /` the admin UI, `POST /` the reference-implementation-
compatible registration ping - decision #13, `GET /entries`, `POST /entries/delete` - the only
Bearer/API-key-protected route left), `static/index.html` (the admin UI, decision #11), `cli.py`
(`register`/`recheck-all`, installs as
the `lean-fdp-index` command), `wsgi.py` (dev-server entry point). Pipeline, per document fetched
(root or any traversal target - recursive, see decision #1's revision for the traversal/splitting
half of this):

1. Fetch `url` (content-negotiated GET: turtle → json-ld → rdf/xml fallback, timeout).
2. Parse; reject (severe failure) if empty or unparseable.
3. Sanity-check the registered URI is actually a subject with triples in the fetched graph; reject
   (severe failure) if not.
4. QC pass: per-`DataService` liveness (`dead` → **warning**), missing `dcterms:title` on any core
   type (**warning**), missing `dcterms:type` on a `DataService` (**notice**, see decision #9),
   and a live Beacon probe for any alive, untyped-as-Beacon `DataService` (**notice** if it turns
   out to actually be one and isn't declared).
5. Normalization pass: auto-inject missing `dct:hasPart` (decision #3), `dcat:Resource` typing, and
   `vpConnection`/`VPDiscoverable` (decision #9) - all our-copy-only.
6. On accept (incl. accept-with-warning): `CLEAR GRAPH <uri>` then load triples into `GRAPH <uri>`
   over the privileged Virtuoso connection (never the public endpoint). Update the registry graph
   (status, warnings, `consecutiveFailures` reset to 0). Return the QC report (warnings + notices)
   to the caller.
7. On severe-failure reject: return the QC report with an error status; store nothing.

### Periodic re-check scheduler

Daily cron job re-running the *same* ingestion pipeline (steps 1–6 above, same code path, not
duplicated) for every URI already in the registry graph. On success: update status, reset
`consecutiveFailures`. On failure: increment `consecutiveFailures`; delete the registration once
the threshold in decision #8 is crossed.

### What's eliminated entirely

No `fdp-o:FAIRDataPoint`/`r3d:Repository` typing requirement. No `ldp:contains`/`BasicContainer`/
`DirectContainer` requirement. No push-ping, no FDP-Index-Proxy-style shadow pinger ever needed
again. No Java reference-implementation app, no admin UI, no SHACL schema editor, no public write
API beyond the one authenticated ingestion endpoint.

## Development approach

Built and verified in a local sandbox first (`sandbox/docker-compose.yml`, plain
`openlink/virtuoso-opensource-7:latest`), not against production. The 2026-10-23 production-Index
audit (`erdera/backup/`, local-only, gitignored) supplied realistic test fixtures covering the full range
of healthy/dead/bundled/single-resource/partial-failure cases; the small subset the test suite
actually needs is copied into tracked `tests/fixtures/`. The production Index was not touched by
any of this work - confirmed anonymous SPARQL writes are rejected, and all writes went through the
sandbox's own privileged Digest-auth connection.

## Verification plan - all done, 2026-10-23/24

- ✅ Stood up Virtuoso fresh in the sandbox; confirmed anonymous SPARQL writes are rejected
  (403/500), privileged writes need Digest auth (see the Virtuoso-auth-gotchas memory note).
- ✅ Registered a mix of real entries live: `fdp.eatris.eu` (healthy, lands in Virtuoso, queryable),
  `fdp.castoredc.com` (empty → severe-failure rejection, nothing stored), `45.88.81.224:7070`
  (confirmed now fully dead since the morning audit → clean rejection).
- ✅ The same Catalog's root and child registered as two separate files → a SPARQL query spanning
  both graphs reconnects them correctly, with no crawler.
- ✅ Simulated repeated re-check failure → confirmed actual deletion after 3 consecutive failures,
  not just flagging.
- ✅ Ran the ERDERA VP Portal's *actual* `vp_level1_query.sparql`/`vp_level2_query.sparql` files
  (from `ERDERA/WP13.3_document_based_fdp`) against the sandbox after registering real data -
  confirmed both the positive case (found after normalization) and the negative case (a
  `DataService` genuinely missing `dcterms:type` is genuinely absent from Level 2's results, not a
  false warning). Also found and worked around a real bug in those query files themselves
  (`?resource` listed twice in the same `SELECT DISTINCT`, which Virtuoso rejects outright) - worth
  flagging upstream.
- ✅ Full HTTP round-trip: ran the Flask app for real, registered and rejected entries over real
  HTTP, confirmed the registry graph updates correctly either way.

## Open / deferred decisions

- **Migration of the current 24 healthy production entries into the new store** is deliberately
  deferred — to be done as part of sandbox testing (re-register fresh from `erdera/backup/` vs. a bulk
  import), not as a production cutover decision made now.
- **The "no crawler" / per-file-registration model (decision #1)** is adopted provisionally; revisit
  if it proves awkward in practice.
- **SKOS non-compliance in the FDP reference implementation.** Flagged by the user (2026-10-24) as
  a future consideration, not something to act on now: the reference implementation does not
  follow the DCAT standard's use of SKOS for concept/scheme-typed properties (e.g. `dcat:theme`,
  which DCAT expects to resolve to a `skos:Concept` within a `skos:ConceptScheme`). Since this
  index ingests whatever RDF a publisher's own data actually contains rather than re-deriving or
  validating it, this mostly becomes a QC/reporting question later: should ingestion flag (not
  reject) resources that use SKOS-typed predicates without proper `skos:Concept`/`skos:ConceptScheme`
  typing, the way it already flags a dead `DataService` as a warning? No design decision made yet -
  revisit once there's a concrete need (e.g. a partner publishing proper SKOS-based themes and
  asking why mismatched ones aren't being caught).
- **Extending `dcat:Resource`/`vpConnection` auto-injection and the title/type checks to custom
  non-core resource types** (`BioBank`, `PatientRegistry`...) - deliberately out of scope so far,
  see decision #9's last bullet.

### 12. Deployment: Docker Compose, hardened per-service, nginx allowlists Virtuoso's public surface

Added 2026-10-30. Three services (`deploy/docker-compose.yml`, built image from the repo-root
`Dockerfile`): `virtuoso` (no published ports - unreachable from the host/internet),
`index` (this app + cron, also no published ports), `proxy` (nginx, the only service with a
published port). All three run `security_opt: no-new-privileges:true` and `cap_drop: ALL`, with
only the specific capabilities each actually needs added back - verified live, not guessed:
`virtuoso` needs `DAC_OVERRIDE`/`CHOWN`/`FOWNER`/`SETUID`/`SETGID` (its own vendor entrypoint fails
without them); `index` needs `SETUID`/`SETGID` (for cron's root daemon to drop to `lean` when
spawning the recheck-all job) and, as of the rolling failure-log CSV (see the failure-log decision
below), `CHOWN` too (entrypoint.sh chowns the `./data` bind mount at startup - its ownership comes
from the host side, not whatever the image set at build time, the same reason Severance's external
component needs it); `proxy` (the `nginxinc/nginx-unprivileged` image) needs nothing added back at
all. Matches the hardening posture of Severance's own Dockerfiles (plain public base images, pinned
UID-1000 non-root app user, gosu to drop root→app cleanly) - see `Dockerfile` and
`deploy/entrypoint.sh`.

Virtuoso serves its anonymous `/sparql` and its privileged `/sparql-auth`/
`/sparql-graph-crud-auth` on the same port (decision #4's accepted tradeoff) - `proxy`'s
`nginx.conf` is a default-deny allowlist, not a blocklist: only `location = /sparql` is forwarded
to Virtuoso; everything else (including the `-auth` paths) falls through to `index` instead, which
has no routes for them and 404s. The `-auth` endpoints are reachable only from the `index`
container itself, over the internal-only `backend` Docker network. TLS is terminated upstream of
this host (plain HTTP inside the stack), matching Severance's own containers' assumption.

Real cron, not a sourced-env-file trick: cron jobs run in a near-empty environment, not the
container's own, so `entrypoint.sh` writes the real `LEAN_FDP_INDEX_*` values as cron's own native
`NAME=value` lines directly into `/etc/cron.d/lean-fdp-index-recheck` at container startup (when
the real secrets are available) rather than a `. file && cmd` shell snippet. That snippet approach
was tried first and looked correct under `docker exec` - which injects the container's own defined
environment into anything you exec into it, masking the bug - but failed for real the first time
cron actually fired the job itself (`KeyError: LEAN_FDP_INDEX_VIRTUOSO_URL`, since a sourced plain
`KEY=value` line sets a shell variable, not an *exported* one, so the spawned child process never
saw it). Fixed and reconfirmed via a genuine live-fire test (temporarily `* * * * *`, waited for an
automatic, unprompted run, reverted to the real `0 2 * * *`) - this is exactly the class of bug a
manual dry run cannot catch.

**Why nginx lives inside this stack rather than in a shared host-level reverse proxy (2026-10-31):**
the user's other projects commonly do this `/sparql`-vs-`/sparql-auth`-style path allowlisting in a
single shared host proxy (e.g. lighttpd) that fronts every project on the machine, rather than
nesting a dedicated proxy inside each project's own compose stack - a legitimate, simpler, more
common pattern for a single-host, multi-project setup, and one this deployment deliberately departs
from. The concrete reason: `virtuoso` has no published port at all here - unreachable from the host
under any circumstance. Moving the allowlisting into a host-level proxy instead would require
publishing Virtuoso's port to the host (at least to `localhost`) so that proxy could reach it, which
collapses the security boundary down to "the host proxy's config is correct" as the *only* thing
standing between the internet and `-auth`. With nginx inside the compose network instead, that's a
second, independent layer - even a host-proxy misconfiguration, or something reaching the host
directly and bypassing it, still can't reach Virtuoso's privileged endpoints, because nothing
outside the `backend` Docker network can reach Virtuoso's port at all. Trade-off acknowledged and
accepted: an extra container, an extra hop, and inconsistency with the user's usual per-host-proxy
pattern, in exchange for this deployment enforcing its own security boundary regardless of what (if
anything) ends up in front of whatever host it's eventually run on.

### 13. Registration matches the FAIR Data Point reference implementation's own ping signature exactly

Added 2026-10-31, at the user's explicit request to make this Index a drop-in replacement for the
reference-implementation Index wherever existing infrastructure already knows how to register with
one - a real FDP's own periodic self-ping, or `FDP-Index-Proxy` (the project this Index is meant to
make unnecessary - see "Why this exists"). Read the actual upstream source rather than guess:
`FAIRDataPoint`'s `IndexPingController` (`@RequestMapping("/")`, `@PostMapping`, body `PingDTO{
@NotNull @URL String clientUrl }`, `@ResponseStatus(HttpStatus.NO_CONTENT)` - i.e. `204` on
success, no body) and confirmed live that `FDP-Index-Proxy`'s own client code
(`FDP.call_fdp_index`) POSTs exactly `{clientUrl: proxied_address}.to_json` to that same bare root
URL with no `Authorization` header at all. `POST /` on this Index now matches that precisely:
`{"clientUrl": "<url>"}` in, `204` with an empty body out on success, `400` with `{"error": "..."}`
on a malformed request or a QC/fetch rejection - `clientUrl` is treated as both the registered
`uri` and the fetch `url` (the ordinary case already), and the full traversal/splitting pipeline
(decision #1) still runs underneath; only the HTTP contract changed, not what registration does.

**This replaced, not supplemented, the previous Bearer-protected `POST /entries`.** Deliberately
not kept as a second route alongside the new one - the user's own words: "having one protected
route, and another non-protected route, that are both publicly known, does nothing for us." A
second, differently-authenticated front door to the same effect is not real protection, it's just
more surface to reason about. The admin UI's register form calls the same open `POST /` now too -
its "API key" field is only for `/entries/recheck` and `/entries/delete`, unchanged.

**Real trade-off, accepted deliberately, not overlooked:** registration is now an open, unauthenticated
write endpoint, matching the reference implementation's own trust model (which relies on per-IP/
per-URL rate limiting, not a key, to bound abuse) rather than decision #5's original one. This
Index does **not** implement that rate limiting (out of scope for matching the *signature* - a
behavioral addition, not an interface one) - a known gap, not a silent omission; add one (e.g. at
the nginx layer, decision #12) before relying on this in a hostile-network deployment.

**Consequence for the response body:** since `204` has no content, a caller gets no synchronous
`discovered`/`discovery_failures`/`warnings` report from the ping call itself anymore - exactly
the reference implementation's own limitation (its harvesting is asynchronous, decoupled from the
ping's HTTP response entirely). That information isn't lost, just no longer synchronous: every
discovered entity still gets its own registry entry (visible via `GET /entries`), and a registered
entry's own `warnings` field is still populated and visible there too.

### 14. A rolling CSV failure log, for spotting systematic publisher errors over time

Added 2026-10-31. The admin UI already shows a registration's own failures on-screen (decision
#13's extension above), but that's only ever visible for one registration at a time, to whoever
happened to be looking right then - nowhere to come back to later and ask "are our users making
the same mistake repeatedly?" `failure_log.py`'s `log_failure(url, reason, now)` appends one row
(plain CSV: `url,date,reason`) to a file whose path is `LEAN_FDP_INDEX_FAILURE_LOG` (default
`lean-fdp-index-failures.csv` in the working directory for local/CLI use; the deployment sets it to
`/data/failures.csv`, backed by a new bind mount - see decision #12's `index.cap_add` update).

Called from exactly two places, both inside `ingest()` itself - its fetch/parse-error early return,
and its QC-REJECT early return - never from `app.py`/`cli.py`/`scheduler.py`. Because traversal
recurses through this same `ingest()` function for every discovered sub-resource, those two call
sites automatically cover every rejection path there is: a direct registration, a recheck, and a
traversal-discovered child failing mid-crawl, with no separate logging code needed for any of them.
Verified live against the real Duchenne FDP's 4 known dead pointers - all 4 landed in `/data/
failures.csv` on the host, correctly quoted/escaped (plain `csv.writer`, not hand-built strings),
and survived a container recreate.

Best-effort, deliberately: a failure to write the log itself (disk full, permission denied) is
caught, reported to stderr, and swallowed - never raised. This is a side channel for future
analysis, not part of the request/response contract; it must never be the reason an already-handled
rejection turns into an unhandled 500.

### 15. Verdict strings are past tense - a status report, not an imperative

Added 2026-10-31, per the user: "accept" (and "accept_with_warning") read as a command ("accept!"),
not a report of what happened. `qc.Verdict`'s *values* changed to `"accepted"`/
`"accepted_with_warning"`/`"rejected"` (the enum member names - `Verdict.ACCEPT` etc. - are
unchanged, so this touched nothing outside the handful of places that serialize or compare the
string itself: the registry's `status` field, the admin UI's status-pill logic, and the API/
OpenAPI docs). `"reject"` → `"rejected"` was not explicitly requested but extended here too, for
the same grammatical reason, applied consistently rather than leaving one verdict out of three
past-tense and the other two not.

### 16. `rdfs:isDefinedBy` fallback when the registered URI isn't itself described

Added 2026-10-31, while migrating a backlog of known-FAIR-but-currently-registered-under-the-
wrong-address FDPs from a prior Index's audit. Some real FDPs self-identify with a URI other than
whatever address actually resolves them (a w3id.org persistent identifier pointing at a document
that describes itself using that PID, not the physical hostname you fetched it from, is the most
common case - but not the only one seen: a hostname+port whose own RDF names a completely
different domain, or the same hostname minus a port number).

Decision #1's traversal/splitting already resolves a *discovered child's* identity from the
graph's own triples rather than assuming the URL it was found at is also its identity - this
extends the same principle to the top-level registered resource itself, but only when the mismatch
is *explicitly declared*, not guessed: `qc.resolve_canonical_uri()` only honors it when some other
subject `S` in the fetched graph carries `S rdfs:isDefinedBy <fetch-url>` (accepting a plain
URIRef object or the `xsd:anyURI`-typed literal form - both seen in the wild; the latter is real
usage already present in FDP-Index-Proxy's own proxied output). Zero matches rejects as before
(decision #13's exact-match contract is unchanged for the common case); more than one match also
rejects rather than guess which one is meant. Deliberately *not* a heuristic like "exactly one
`fdp:FAIRDataPoint`-typed subject in the document" - that would silently paper over exactly the
kind of publisher error this Index's failure log (decision #14) exists to surface instead of hide.
Verified against the real 2026-10-23 ERDERA VP Index audit backlog: none of the 4 real, live FDPs
found registered under a mismatched address during that migration actually declare
`rdfs:isDefinedBy` - so this rule doesn't retroactively rescue them, it only produces a more
precise rejection reason for them and gets future, better-behaved publishers in correctly.

When this resolves to a different URI than what was registered/fetched with, *that* resolved URI
becomes the canonical `uri` for everything downstream (title/type extraction, the stored named
graph, the registry entry) - the caller's original address is only used for the HTTP fetch itself.

### 17. Listing can sort by type too; optional operator-configured "preview query" buttons

Added 2026-10-31. `GET /entries` gained `sort=type` (title stays the default and is always the
secondary key, so a type sort still groups consistently) and `order=asc|desc` - same SPARQL-side
sort/page design as the existing title sort (decision #7), same Virtuoso bound-variable ORDER BY
requirement.

Separately, the admin UI can optionally show "preview" buttons - e.g. a VP's own discovery
queries, so a publisher can self-check what they actually find right after registering, without
separate tooling. Deliberately config-driven (`LEAN_FDP_INDEX_PREVIEW_QUERIES`, a JSON file of
`{id, label, sparql}`) rather than anything baked into this generic project - no env var or empty
config means no buttons at all, not an error. Each query runs read-only against the same store
already backing `/sparql`, and results come back as simplified CSV (just each variable's plain
value, no RDF type/datatype decoration) rather than a rendered table - sufficient for a quick
self-check, not a second query UI.

### 18. gunicorn/nginx timeouts raised to 300s - registration is not an ordinary fast request

Added 2026-10-31, found live against the real production deployment: gunicorn's default sync-
worker timeout (30s) silently killed any `POST /` whose fetch/QC/traversal took longer than that,
returning a bare 500 with no useful reason - not a rejection our own code ever produced. Registering
a real FDP fetches and QCs every resource traversal/splitting discovers *sequentially*, one HTTP
round trip at a time, so this wasn't an edge case: it broke registering `wp13` (89 resources) through
the actual HTTP API, the only path a real external FDP or `FDP-Index-Proxy` can register through -
even though the identical registration worked fine through the CLI, which has no such timeout.
`deploy/entrypoint.sh` now passes `--timeout 300` to gunicorn; `deploy/nginx.conf` raises
`proxy_read_timeout` to match, since nginx's own 60s default would otherwise become the next
bottleneck the moment gunicorn's was raised. A reverse proxy/CDN in front of this deployment
(Cloudflare, in the case that surfaced this) may have its own shorter timeout outside this
project's control - not fixed here, flagged as a residual limit worth checking per-deployment.

### 19. Registration is fire-and-forget; GET /failures is the only way to see why one didn't land

Added 2026-10-31, after decision #18's fix surfaced a deeper problem live: raising gunicorn/nginx's
timeouts helps, but any reverse proxy/CDN in front of the deployment (Cloudflare, in the case that
found this) has its own timeout outside this project's control, and a registration slow enough to
hit it looks like a failure to the caller even when the server finishes the work anyway (confirmed
live: a `wp13` registration that got a Cloudflare 504 had, in fact, fully completed server-side -
all 90 resources landed in the registry under the exact timestamp of the "failed" request). Chasing
ever-larger timeout numbers across an unbounded chain of proxies doesn't fix this; not depending on
any of them staying connected does.

`POST /` now does only the trivial, instant check (`clientUrl` is a well-formed `http(s)` URL - no
network I/O) synchronously and can still `400`. Once that passes, the real fetch/QC/traversal runs
on a background thread (`threading.Thread(daemon=False)` - no task queue/broker, matching this
project's minimal-footprint posture elsewhere) and the response is always `204` immediately,
meaning "accepted," not "succeeded." This isn't a compromise against decision #13's reference-impl
fidelity - it's completing it: the reference implementation's own ping is already documented as
"asynchronous, decoupled from the ping's HTTP response" (see `receive_ping`'s docstring); this
Index was the one doing something upstream never promised (synchronous rejection reporting).

Real trade-off, not free: a registration in flight can be lost if the container is killed outright
(`SIGKILL`, not a graceful restart - `daemon=False` means Python waits for it otherwise), and
nothing auto-retries a registration that never made it into the registry at all (the scheduled
cron recheck only revisits entries *already* registered). Accepted rather than solved with real
task-queue infrastructure, since re-POSTing is free and idempotent - consistent with this project's
existing risk posture (e.g. decision #8's harsh, best-effort pruning).

Since the caller no longer gets a reason back in the response at all, `GET /failures` (tailing the
existing rolling CSV failure log, decision #14 - nothing new to maintain) stops being a diagnostic
nicety and becomes the only way to see why a registration didn't land. Surfaced on the admin UI as
a "Recent Failures" button next to the preview-query buttons (decision #17) - same plain-text,
click-and-see pattern, no new UI mechanism needed, per the user's own call on both the uptake method
and the UI treatment.

### 20. Operator-supplied branding: a project logo and a free-form footer block

Added 2026-11-21, user request: deployments need to show their own project's logo beside
this generic project's own mark, and an acknowledgement block (grant numbers, partner
logos, links) at the foot of the page - with "other things" the user wants to put there
too, not just one fixed field.

Same config-driven, nothing-baked-in posture as preview queries (decision #17):
`branding.py`'s `load_branding()` reads `LEAN_FDP_INDEX_LOGO_URL`/`_LOGO_LINK`/`_LOGO_ALT`
(plain env vars - the logo is just an `<img src>`, no reason to need a file for the URL
itself) and `LEAN_FDP_INDEX_FOOTER_HTML` (a file path, since footer content is open-ended
HTML, not a single value). All optional; unset means nothing extra renders. `index()`
injects the results via plain string substitution on two HTML comment placeholders
(`<!--BRANDING_LOGO-->`, `<!--BRANDING_FOOTER-->`) - no templating engine, matching this
project's minimal-dependency posture elsewhere.

The logo can be an external URL, but supporting an actual uploaded image file needed a
real place to serve it from - added `GET /assets/<path:filename>`, a generic static-file
route (not logo-specific) backed by `LEAN_FDP_INDEX_ASSETS_DIR` (default `assets/`,
`send_from_directory` guards path traversal). `deploy/docker-compose.yml` always mounts
`./assets:/assets:ro` and `./footer.html:/config/footer.html:ro`, same "always mounted,
missing/empty degrades to nothing shown, never an error" pattern as preview-queries.json.
`deploy/footer.example.html` is the tracked placeholder; real footer content and any logo
image files are gitignored (`deploy/footer.html`, `deploy/assets/`) - not generic to this
project, same reasoning as the preview-query config.

Footer HTML is injected verbatim, not sanitized - it's operator-authored content the
deployer fully controls, same trust level as their own preview-queries.json SPARQL text,
not end-user input.

### 21. Keyword search reuses GET /entries rather than a separate endpoint/view

Added 2026-11-21, user request: a homepage keyword search over title and description,
with search results rendered through "exactly the same display used for the default
all." `GET /entries` gained an optional `q` param (case-insensitive substring match
against cached title OR description - an entry matching in both still only returns
once, not twice) rather than adding a second route - the admin UI's search box just
sets the same `currentQuery` state that drives the existing fetch/render path, so
there is no second table/pager implementation to keep in sync with the first.

Required caching `dcterms:description` at ingest time, same mechanism and same
reasoning as title/resource_type (decision #7) - one more field threaded through
`ingest.py`'s `_description_of()` → `registry.upsert_on_success()` → `RegistryEntry`.
`q` is the first genuinely free-text, unauthenticated input interpolated into a SPARQL
query in this codebase (every other interpolated value - `uri`, sort keys - originates
from the registry's own data, not arbitrary end-user text) - escaped via
`_escape_sparql_literal()` before embedding, unlike those other call sites.

"Display all" (clearing an active search) is the project's own brand block (mark +
title) - standard "click the logo to go home" behavior, not a separate button.

### 22. FAIR Champion QC: Conditions (not raw test results) decide reject/warn, with per-condition severity

Added 2026-11-21, user request: attach a FAIR Champion (OSTrails/EOSC) Benchmarking
Algorithm to ingestion, so a registration can be rejected or warned based on what that
algorithm reports - without Lean-FDP-Index ever re-implementing Champion's own pass/fail
logic, and without the two systems disagreeing about a verdict.

Champion always runs every Test/Condition in an algorithm unconditionally - there is no
server-side way to ask it to skip tests for a given resource type (confirmed by tracing
`Algorithm#run_tests`/`#process_resultset` in Champion's own `lib/algorithm.rb`), so any
resource-type filtering has to happen on our side. The decision unit is Champion's
**Condition** (an aggregate boolean formula over tests, e.g. `(T1 > 0) AND (T2 > 0)`),
not the raw per-test `test_results` - deliberately, so Lean-FDP-Index never duplicates
whatever pass/fail logic an algorithm's author already encoded there. A Condition's
pass/fail state isn't an explicit boolean in Champion's response; it's read from
`guidances[i]` being empty (pass) or a non-empty list of `[url, text]` pairs (fail),
matched to `conditions[i]["condition"]` by reference (e.g. `"C1"`).

`champion_qc.py` (new module) loads an optional, operator-supplied JSON config
(`LEAN_FDP_INDEX_QC_CONFIG`, same degrade-to-nothing-when-absent posture as every other
optional config in this project) mapping each Condition reference to a **severity**
(`mandatory` -> reject, `warn` -> accept with warning - error treated the same as fail,
for either) and a list of full resource-type URIs it governs, with the literal string
`"default"` meaning "applies to every resource type, unconditionally" - not a
fallback-of-last-resort. **More than one Condition can be relevant to the same resource
at once** (e.g. a `default` Condition and a `DataService`-only one both apply to a
DataService); each relevant Condition is evaluated independently, and the overall
verdict is the worst severity among the relevant Conditions that actually failed
(`mandatory` beats `warn`) - there is no "pick exactly one Condition" rule anywhere, the
config's own `types` lists decide relevance completely. Type URIs are spelled out in
full, not CURIEs - user's explicit correction: "we don't know how people are going to
use namespaces," so there's no prefix-expansion table to get wrong or extend.

`ingest.py` calls `champion_qc.run_champion_qc()` right after the existing `qc.run_qc()`
(only when that hasn't already rejected), mutating the same `QcReport` in place via a
small `_apply_champion_qc()` helper - a `mandatory` failure sets `Verdict.REJECT` so the
*existing* REJECT short-circuit and `failure_log.log_failure()` call handle it with zero
new code; a `warn` failure appends to `report.warnings` and upgrades
`ACCEPT -> ACCEPT_WITH_WARNING`, the same idiom already used for the
`resolved_via_isdefinedby` warning. Split entities (`_split_bundled_entities`) get the
identical treatment, checked before anything is stored - a rejected split entity never
ends up with an orphaned graph and no registry entry, matching the main path's own
REJECT-before-store posture.

**No cascading, by explicit user decision**: "I am loathe to suddenly try to keep track
of the dcat hierarchy, and I am loathe to put a warning on an object that is, in fact,
internally consistent." Each discovered entity is judged entirely on its own; a rejected
sub-resource never affects its parent's own verdict. The remaining problem - fire-and-
forget registration gives a publisher no other way to learn "2 of your 5 DataServices
got rejected" - is solved without any persistent hierarchy tracking: at the end of each
`ingest()` call (which, since it recurses, means at every level of a discovered tree),
if any entry in that call's own `discovered` list was rejected, the entity's own report
picks up one summary warning and is re-upserted (`upsert_on_success` is already safe to
call twice - re-registration already relies on exactly that) - computed fresh per run,
nothing stored between runs.

Champion being unreachable, erroring, timing out, or a config/algorithm mismatch (the
configured Condition reference isn't in the response at all) all degrade gracefully to a
no-op - QC is simply skipped for that run, same posture as every other optional
operator-config feature here. Champion's own availability must never be the reason a
registration is rejected.

A warning may carry a trailing `(guidance: <url>)` suffix (Champion's own per-condition
guidance link) - a plain string convention, not a schema change, so `warnings` stays
`string[]` everywhere including `openapi.yaml`. Needed because the existing warnings
tooltip is a native HTML `title` attribute (plain text only, confirmed by reading the
actual code - an earlier suggestion to put a clickable link inside it was wrong and
caught before implementation); the admin UI instead regex-extracts that suffix and
renders a small separate link next to the warning badge, leaving the tooltip untouched.

The homepage footer link ("Quality Control via the FAIR Champion Benchmark: ...") and
the per-entry "Reproduce" button both reuse config/report data already in hand rather
than adding new backend routes: the footer link is the config's own static
`landing_page` field (**v1 simplification** - not a live fetch-and-resolve of the
Algorithm's own `dcat:landingPage`/Benchmark-override chain from the original design
sketch; revisit if keeping it in sync by hand proves annoying), and "Reproduce" is a
client-side auto-submitting `<form method=post target=_blank>` straight to Champion's
own assess-algorithm endpoint - a real navigation, not a `fetch`, so it never touches
CORS at all; Champion renders its own report in the new tab.

**Addendum, same day - two real bugs found and fixed before this ever reached production:**

1. `requests.post(..., allow_redirects=True)` (the default) silently demotes a
   301/302/303 retry to GET, dropping the POST body - only 307/308 preserve the method.
   Champion's own `w3id.org/FAIR-Champion/...` PIDs currently 302-redirect to their real
   host (`tools.ostrails.eu`), and the GET route at that same path still returns 200
   with valid JSON (the endpoint's own OpenAPI spec, not a report) - so this failed
   *silently*, with no exception anywhere. The very first live audit against production
   came back "0 rejected, 0 warned, all pass," which was wrong in exactly this way, not
   evidence of a clean backlog - caught by sanity-checking one known-bad example
   end-to-end rather than trusting a suspiciously clean result. Fixed with
   `_post_following_redirects()` in `champion_qc.py` - follows redirects manually,
   re-POSTing the same body at every hop, regardless of what any given operator's
   configured `algorithm_endpoint` sits behind. The *real* fix belongs upstream (w3id.org
   PID rules for `FAIR-Champion/*` should be 307, not 302 - the user is custodian of that
   record and is making the change; OSTrails' infrastructure is also moving to new hosts
   when the project ends in January 2027, so these redirects already need to become
   307/308 for that migration regardless) - this project's own redirect-following stays
   regardless as defense-in-depth, since an operator's config can point at anything.
2. `guidances[i]` is a **list** of `[url, text]` pairs, not a bare `[url, text]` pair
   itself (confirmed against a live response) - `run_champion_qc` was taking `guidance[0]`
   directly, which (whenever a guidance pair existed) placed the entire first pair into
   the warning text instead of just its URL. Fixed to iterate every pair, emitting one
   `(guidance: <url>)` suffix each - the admin UI's own extraction regex already matches
   globally, so multiple guidance links on one condition now all render correctly.

Re-running the live audit with both fixes in place confirmed the user's original
instinct: a 64-of-117-entry partial run (stopped early, work paused - see below) already
showed 35 reject / 22 warn / 6 pass / 1 transient network error. The backlog genuinely
needs attention before enforcement goes live, which is now expected and tracked, not a
surprise discovered the hard way after deployment.

**Work paused 2026-11-21**, to let two prerequisites land first: the w3id.org
`FAIR-Champion/*` 307 fix, and the user adding genuine baseline-quality Core Tests to
Champion itself (beyond plain ERDERA SHACL conformance) so the integration could be
validated against the real, intended test battery rather than one placeholder algorithm.
**Both landed 2026-11-22/23** (w3id.org PR merged; the `erdera_vp_core_quality` Core Test
deployed and referenced from the Algorithm spreadsheet) and work resumed - see the
germplasm validation below.

The staggering/queueing concern raised earlier - running Champion QC synchronously on every
single `ingest()` call, including the nightly `recheck-all` cron iterating every registered
entry, doesn't scale once an index holds hundreds of entries - is resolved by decision #23
below.

The one-off audit/cleanse script (`audit_champion_qc.py`, repo root) is dry-run by default
and reuses the exact production `champion_qc.run_champion_qc` code path, so its predictions
are guaranteed to match what the deployed app would do. `--execute` performs real deletions
via the existing authenticated `/entries/delete` endpoint. (`audit_vp_index.py`, also in the
repo root, is an unrelated one-off audit of the production ERDERA VP Index's own site/service
liveness - not part of this Champion QC work, and not tracked in this repo.)

A real live audit of the germplasm Index (2026-11-23, 77 entries) initially came back 74
rejected - alarming, but verified (not a bug): every single rejection traced back to L1
(`erdera_core_vp_metadata`) requiring `dcat:landingPage`, a field the SHACL profile given to
partners never actually required. Confirmed directly against one resource's own harvested
triples (every other L1-required predicate present, only `landingPage` missing) before
concluding anything. Fixed upstream in `Community-FAIR-Tests` (moved `landingPage` from
required to recommended for L1; it remains genuinely required for L2 DataServices with no
`dcat:endpointURL`, which the test already handled correctly) rather than worked around
here - retroactively failing publishers for a requirement they were never actually given
would have been exactly the kind of "rug-pull" (the user's own term) this project's QC
design is meant to avoid inflicting silently.

A second full re-audit (still 2026-11-23, after the `landingPage` fix) found `dcat:keyword`
missing on most of the same backlog - genuinely a requirement that should exist (unlike
`landingPage`), but, same root cause, never actually enforced by the SHACL profile partners
were given. Treated differently from `landingPage` on purpose: temporarily commented out of
`erdera_core_vp_metadata.rb` (not permanently loosened) while the user hand-patches the
existing backlog, to be re-enabled once that's done - see
`feedback_avoid_rug_pulling_publishers` (this project's memory) for the general principle
this follows. A separate, unrelated crash bug was also found and fixed upstream in the same
pass: `erdera_vp_core_quality.rb`'s `predicates.map` had been accidentally split across two
lines (`pred`/`icates.map`), making the CORE test 500 on every call.

Final re-audit (2026-11-25) against germplasm's 28 originally-rejected entries, after the
user manually patched the backlog by hand, confirmed: 22 entries now pass every Condition
relevant to their own type; 4 were fixed live during this session's validation (their
description had been a verbatim or near-verbatim restatement of the title, contributing no
new distinctive words - the exact failure CORE is designed to catch); the remaining 2 are
each FDP's own root `DataService` record, still failing `T1` (missing required metadata)
for a reason the user has identified as a bug in that FDP's own docker image, pending an
upgrade on their side - not a Lean-FDP-Index or Champion QC defect. One more quirk surfaced
and is worth knowing about rather than fixing here: a root `DataService` resource can serve
byte-identical content whether requested with or without a trailing slash (no HTTP redirect
to normalize the two), while the RDF inside always names its own subject without the slash -
so testing such a resource by hand *with* a trailing slash gives a false "metadata not
found," even though the automated pipeline (which uses the registry's own stored, slash-free
URI string) is unaffected.

### 23. `recheck-all` is per-entry-interval-driven, hourly, with an advisory lock against overlap

Added 2026-11-23, resolving the staggering/queueing concern above. Previously `recheck-all`
unconditionally rechecked every registered entry once a day (`0 2 * * *`) - fine when a
recheck was a single fetch, but Champion QC can add several real seconds per entry (measured
live: ~3.7s for a 3-test algorithm; the user reports some operators configure algorithms with
up to 22 tests), so a single run over a large index could take long enough to still be
running when the next day's cron fires - two concurrent sweeps hitting Champion and the
registry for the same entries at once.

Resolved two ways:
- `scheduler.due_for_recheck(entry, now)` - an entry is only actually rechecked once
  `RECHECK_INTERVAL_HOURS` (48, the user's own choice - "closer to the original
  implementation's behavior" than a shorter interval, since the FDP reference
  implementation's own Index already rechecks weekly, staggered by deposit time) have
  passed since its own `last_checked`. Deliberately keyed off each entry's own timestamp,
  not a global "everyone at once" sweep - entries were registered/last-checked at different
  times to begin with, so due times land spread across the day on their own, no artificial
  staggering logic needed. `cli.py`'s `recheck-all` filters to due entries by default; `
  --force` bypasses the filter for a manual full sweep (e.g. right after a QC config change -
  used live this session).
- The cron schedule itself moved from daily to hourly (`deploy/entrypoint.sh`), so staggered
  due times actually get caught close to when they're due, and each run's own batch (and
  Champion load) stays small - a daily cron would have bunched everything up at the one time
  it fires regardless of the per-entry interval.
- An OS-level advisory lock (`fcntl.flock`, non-blocking) around `cmd_recheck_all`'s body, as
  a cheap defense-in-depth backstop regardless of how small batches usually are - a second
  invocation while one is already running logs that and exits cleanly (exit 0) instead of
  running concurrently. Released automatically by the kernel even on a hard crash/kill, so
  there's no stale-lock cleanup to get wrong. Lives under `/tmp` (the container's own tmpfs,
  wiped every restart) deliberately - a restart means no process survived to hold it anyway.

User's own reasoning for not also needing a faster feedback path: a publisher who fixes
something doesn't have to wait for the cron at all - clicking "Ping" (or re-POSTing) already
runs the same `ingest()` pipeline immediately and resets `last_checked` on success, exactly
like a cron-driven recheck would. The 48h/hourly cron is purely the background safety-net
sweep for entries nobody proactively re-checked, not the fast path - that's what Ping is for.

## Punch list before this can run anywhere real (last updated 2026-11-25)

- **Cloudflare rejects some well-formed multi-line `GET /sparql` queries with `400`.**
  Confirmed 2026-11-23 with a generic SPARQL client (Python's `SPARQLWrapper`), isolated by
  testing the identical request through production (Cloudflare-fronted) versus directly
  against the local dev stack (nginx+Virtuoso, no Cloudflare) - the latter returns a correct
  `200`, so this is Cloudflare's own edge rejecting a raw newline inside a GET query string
  (e.g. a `PREFIX` line, which most SPARQL tooling emits by default), not this project's
  nginx config or Virtuoso itself. Not a CORS issue either - CORS is browser-enforced and
  has no effect on `curl`/`SPARQLWrapper`, which is all that was used to reproduce this.
  Documented as "use POST, not GET" in `API.md`/`openapi.yaml` for now; a Cloudflare-side
  fix/workaround (if one exists) is still to be investigated.
- **Registration (`POST /`) has no rate limiting.** Decision #13 made it unauthenticated to match
  the reference implementation's own signature exactly, but did not add the rate limiting that
  implementation relies on instead of a key. Anyone who can reach this Index can trigger an
  ingest/traversal run for any URL, as often as they like. Add it (e.g. at the nginx layer, decision
  #12) before deploying this somewhere a hostile client could reach it.
- **No deployment target (host) chosen yet.** The deployment artifacts now exist and are verified
  (decision #12), but the user is still looking for an actual server to run them on for partners
  to test against.
- **Still running everything as Virtuoso's `dba`.** Unchanged - a scoped, non-`dba` service account
  for the ingestion/scheduler process hasn't been created, and `store.py`'s `delete_graph` (Graph
  Store Protocol HTTP DELETE) has not been verified under a restricted account - per
  `reference_virtuoso_auth_gotchas` (this project's memory), a non-`dba` account may lack
  DROP/CLEAR privilege and need the `DELETE {...} WHERE {...}` pattern instead (which
  `registry.py` already uses, but `store.py` does not). The 2026-10-30 deployment deliberately did
  not address this - see `deploy/env_template`.
- ~~No cron actually installed anywhere.~~ **Done 2026-10-30** - decision #12.
- **Migration of the current production Index's real entries** into this one is still untouched -
  deliberately deferred per the "Open / deferred decisions" item above.
- ~~The ERDERA VP Portal query bug~~ **Fixed and reported upstream 2026-10-30** - the duplicate
  `?resource` in `SELECT DISTINCT` (confirmed live: Virtuoso error `SQ149`, broke both
  `vp_level1_query.sparql` and `vp_level2_query.sparql` outright) plus a second bug found alongside
  it (`?resourceHomepage`/`?resourceHomePage` case mismatch, silently dropped the homepage field).
  Fixed in `ERDERA/WP13.3_document_based_fdp#1`; verified live that the fixed queries actually
  discover both an existing registered FDP and a freshly-registered `dcat:DataService` ingested
  through this project's own pipeline.
