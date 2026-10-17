# Architecture and failure boundaries

RAD uses Python/FastAPI and Supabase-backed PostgreSQL. Its worker polls external sources; it is not a generic incoming-webhook service. Source scheduling, observations, processing revisions, maintenance attempts, and notification deliveries have persisted state. A process-local task is not the durable authority.

The README diagram describes the collection path. Maintenance has a separate recovery lifecycle:

```mermaid
stateDiagram-v2
    [*] --> Due
    Due --> Reserved: lock / increment attempt / persist deadline
    Reserved --> Complete: successful work and matching attempt
    Reserved --> Waiting: recoverable failure
    Reserved --> Due: crash deadline expires
    Waiting --> Due: retry time reached
    Reserved --> Terminal: terminal outcome or fifth failure
    Due --> Terminal: five attempts already reserved
```

Each PostgreSQL function call is a short transaction. Provider calls occur outside that transaction. Source writes check the active owner and lease holder inside the mutation transaction; completion also compares the observed revision. Maintenance settlement compares the reserved attempt count and timestamp. These checks prevent different classes of stale writes; neither makes a database transaction atomic with an external API request.

Production also renews source leases, supervises polling from FastAPI lifespan, preserves checkpoints when item processing fails, and marks abandoned running polls failed on the next valid poll. These are inspected source behaviors, omitted from the compact examples. A retry can encounter already-persisted work, so identity and revision checks remain necessary after recovery.

The SQL example uses generic sources, signals, recovery tasks, and notifications. A recovery task doubles as a synthetic notification subject. In RAD, candidate eligibility and lifecycle checks are much richer. The example deliberately exposes no scoring or business rules.

Notification creation and processing completion are separate database calls in RAD. A failure between them can replay creation, which is deduplicated in PostgreSQL. A failure after a provider accepts delivery can replay the same provider key. Delivery still depends on the provider's idempotency contract and retention window. There is no distributed exactly-once guarantee.

The example uses owner-scoped invoker functions in a schema with public access revoked. Production uses a private schema, RLS, restricted grants, and service-role RPCs with fixed search paths. The public schema is a local test harness, not a Supabase security or deployment template.
