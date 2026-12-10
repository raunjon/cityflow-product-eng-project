# Future improvements

**Status:** proposals only. None of these is committed scope for the assignment, and none is implemented.

**Context:** the user decided, on 2026-12-10, to keep file-based persistence and name-based identity, and to support several agents through one server process (`decisions.jsonl`). Each brief below sets out what would have to change, and when it would be worth it.

## 1. Authentication and session management (JWT)

- **Current limitation:**
  - The agent's name is typed in and stored in a cookie.
  - The audit `actor` is therefore self-declared and unauthenticated: anyone can act as anyone.
- **Proposed solution:**
  - Sign-in against an identity provider (SSO/OIDC) or a local user store with hashed passwords.
  - The server issues a short-lived signed JWT (about 15 minutes) in an HttpOnly, Secure, SameSite=Strict cookie, plus a refresh token stored server-side.
  - Forms carry an anti-forgery (CSRF) token.
- **Architectural changes:**
  - An auth middleware resolves the actor from the token.
  - `Workspace` actions take the actor from the request context, never from form input.
  - Key management (signing key, rotation).
  - Login, logout and refresh routes.
- **Benefits:** a trustworthy audit actor, and a false-escalation metric no one can game.
- **Trade-offs:**
  - JWTs can't be revoked before they expire without a deny-list. Server-side sessions are simpler to revoke and are a reasonable alternative at this scale.
  - More moving parts: keys, expiry, clock skew.
- **Justified when:** real agents use the system, audit attribution has to stand up to scrutiny, or the app is reachable beyond one trusted machine.
- **Acceptance criteria:**
  - Unauthenticated requests are refused.
  - Every audit actor matches the authenticated subject.
  - An expired or tampered token is rejected.
  - Logging out stops access within the token's lifetime.
  - State-changing requests require a valid CSRF token.

## 2. Role-based access control

- **Current limitation:** everyone can do everything. The lead view and the decisions reserved for leads aren't restricted.
- **Proposed solution:**
  - Roles carried in the session or token: `agent`, `lead`, `finance`.
  - A permission table, enforced server-side on every action.
- **Architectural changes:**
  - A permission check in `Workspace` (or the route layer), with the role recorded in each audit event.
  - The UI hides actions the user isn't allowed to take, but the server is what enforces it.
- **Benefits:** separation of duties. For example, only a lead could take over another agent's claim or see the false-escalation metric, and only finance could act on finance-routed claims.
- **Trade-offs:** needs authentication first (§1). There are more states to test, and roles must be managed.
- **Justified when:** responsibilities split between agents, leads and finance, or a policy requires a second person to approve something.
- **Acceptance criteria:**
  - Every action has a declared permission.
  - A forbidden action returns 403 and is logged.
  - Each role's permissions are covered by tests.

## 3. SQLite or a database for operational state

- **Current limitation:**
  - State is a projection over a hash-chained JSONL file.
  - Each event is written atomically, but there are no multi-record transactions, no indexes and no ad-hoc queries.
- **Proposed solution:**
  - An `events` table in SQLite (WAL mode) with the same hash-chain columns (`seq`, `prev_hash`, `hash`).
  - Append-only, enforced by triggers.
  - Optional projection tables, updated in the same transaction as the event.
- **Architectural changes:**
  - A storage interface behind `AuditLog`/`Workspace`.
  - Migrations.
  - Integrity checks read from SQL.
  - Tamper tests rewritten to modify rows instead of file lines.
  - Run assessment logs could stay JSONL.
- **Benefits:** transactions, crash safety from the database engine, safe concurrent readers, indexed queries.
- **Trade-offs:**
  - It doesn't make the log more tamper-resistant: someone with file access can still edit the database.
  - It adds a migration and a schema to maintain.
- **Justified when:** more than one writer process (§4), multi-event operations that need transactions (§5), or reporting across many runs.
- **Acceptance criteria:**
  - Existing behaviour tests pass unchanged against the database backend.
  - Each multi-event operation commits or rolls back as a whole.
  - Integrity verification still detects edited or deleted events.

## 4. Multi-process and multi-instance deployment

- **Current limitation:**
  - One server process owns the actions log. U0.3 refuses a second writer rather than coordinating with it.
  - Alert escalation runs only when a request triggers it.
- **Proposed solution:**
  - Shared database storage (§3) or an event store with optimistic concurrency (append if `seq` is still N).
  - A single scheduler, elected as leader, for alert timers.
  - Shared session storage.
- **Architectural changes:**
  - Remove the per-file writer lock.
  - Move timer checks out of request handling into a worker.
  - Health checks.
- **Benefits:** horizontal scale, zero-downtime deploys, escalations that happen even when nobody has the UI open.
- **Trade-offs:** operational complexity, plus the need for idempotent event handling and clock agreement between instances.
- **Justified when:** load or availability needs exceed one process, or escalations must fire with no UI open.
- **Acceptance criteria:**
  - Two instances under concurrent claims never produce duplicate ownership.
  - Each alert transition is logged exactly once across instances.
  - Killing one instance loses no acknowledged write.

## 5. Transactional multi-event operations

- **Current limitation:**
  - A few actions write several events. Raising a resolved ticket to P1 writes `TICKET_REOPENED`, then `PRIORITY_CHANGED`, then `P1_ALERT_RAISED`.
  - A crash between them leaves a consistent but partial state: reopened, at the old priority. The next alert check corrects it only if the priority was already recorded.
- **Proposed solution:** either
  - (a) group events: write one record holding several events, and let the projection apply it as a whole; or
  - (b) use database transactions (§3).
- **Architectural changes:** an event envelope for grouped events and projection support for it, or a transaction boundary in the storage interface.
- **Benefits:** a crash can never leave a half-applied action.
- **Trade-offs:** a more complex event schema, and a migration for existing logs.
- **Justified when:** more compound actions appear (bulk reassignment, merging incidents), or a partial state causes a real handling error.
- **Acceptance criteria:**
  - A crash simulated at every point inside a compound action leaves the projection showing either all of the action or none of it.

## 6. Event-log snapshots and projection performance

- **Current limitation:** every read re-parses the whole actions log and rebuilds every ticket's state. That costs time in proportion to the total number of events, on every request and alert poll.
- **Proposed solution:**
  - Periodic signed snapshots of the projection: state as of a given `seq`, plus that record's hash.
  - Reads load the latest snapshot and replay only the events after it, with an in-memory cache invalidated on append.
- **Architectural changes:**
  - A snapshot writer and reader.
  - Snapshot verification against the hash chain.
  - Cache invalidation in `Workspace`.
- **Benefits:** reads stay fast as the log grows.
- **Trade-offs:**
  - Snapshots must be verifiable, or they become a way to hide tampering.
  - The cache can serve stale state.
- **Justified when:** the actions log reaches tens of thousands of events, or poll latency becomes noticeable.
- **Acceptance criteria:**
  - Snapshot and replay give the same state as a full replay.
  - A tampered snapshot is detected.
  - Poll latency stays bounded as the log grows.
