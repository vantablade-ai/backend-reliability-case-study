-- Faithful adaptation of a production implementation, NOT a production migration.
-- Synthetic schema and fields; no scoring, customer data, or infrastructure.
-- Invoker functions: run only in an isolated local test database as its owner.
CREATE SCHEMA reliability_example;
REVOKE ALL ON SCHEMA reliability_example FROM PUBLIC;

CREATE TABLE reliability_example.sources (
 owner_id text NOT NULL, id text NOT NULL,
 enabled boolean NOT NULL DEFAULT true,
 next_at timestamptz NOT NULL DEFAULT now(), backoff_until timestamptz,
 lease_owner text, lease_until timestamptz,
 PRIMARY KEY(owner_id,id)
);
CREATE TABLE reliability_example.signals (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 owner_id text NOT NULL, source_id text NOT NULL, external_id text NOT NULL,
 material jsonb NOT NULL, material_hash text NOT NULL,
 revision integer NOT NULL DEFAULT 0, completed_revision integer,
 last_seen_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(owner_id,source_id,external_id),
 FOREIGN KEY(owner_id,source_id) REFERENCES reliability_example.sources(owner_id,id)
);

CREATE FUNCTION reliability_example.claim_sources(p_owner text,p_worker text)
RETURNS SETOF reliability_example.sources LANGUAGE sql AS $$
 WITH due AS (
  SELECT owner_id,id FROM reliability_example.sources
  WHERE owner_id=p_owner AND enabled AND next_at<=now()
   AND (backoff_until IS NULL OR backoff_until<=now())
   AND (lease_until IS NULL OR lease_until<=now())
  ORDER BY next_at,id LIMIT 1 FOR UPDATE SKIP LOCKED
 ) UPDATE reliability_example.sources s
 SET lease_owner=p_worker,lease_until=now()+interval '5 minutes'
 FROM due WHERE s.owner_id=due.owner_id AND s.id=due.id RETURNING s.*;
$$;

CREATE FUNCTION reliability_example.assert_lease(p_owner text,p_source text,p_worker text)
RETURNS void LANGUAGE plpgsql AS $$
BEGIN
 -- The lock holds through the mutation in the same transaction. Never perform
 -- this check in one transaction and the protected write in another.
 PERFORM 1 FROM reliability_example.sources WHERE owner_id=p_owner AND id=p_source
  AND lease_owner=p_worker AND lease_until>now() FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'lease_lost'; END IF;
END; $$;

CREATE FUNCTION reliability_example.upsert_signal(
 p_owner text,p_source text,p_worker text,p_external text,p_material jsonb)
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE s reliability_example.signals; created boolean; changed boolean;
 fingerprint text:=md5(p_material::text);
BEGIN
 PERFORM reliability_example.assert_lease(p_owner,p_source,p_worker);
 -- Owner-wide serialization also protects absent-row decisions. MD5 detects
 -- material changes; it is not a security hash or the uniqueness authority.
 PERFORM pg_advisory_xact_lock(hashtextextended(p_owner,7782));
 INSERT INTO reliability_example.signals(owner_id,source_id,external_id,material,material_hash)
 VALUES(p_owner,p_source,p_external,p_material,fingerprint)
 ON CONFLICT(owner_id,source_id,external_id) DO NOTHING RETURNING * INTO s;
 created:=FOUND; changed:=created;
 IF NOT created THEN
  SELECT * INTO s FROM reliability_example.signals WHERE owner_id=p_owner
   AND source_id=p_source AND external_id=p_external FOR UPDATE;
  changed:=s.material_hash IS DISTINCT FROM fingerprint;
  UPDATE reliability_example.signals SET material=p_material,material_hash=fingerprint,
   revision=revision+CASE WHEN changed THEN 1 ELSE 0 END,last_seen_at=now()
  WHERE id=s.id RETURNING * INTO s;
 END IF;
 RETURN jsonb_build_object('signal',to_jsonb(s),'created',created,
  'materially_changed',changed,'processing_required',
  created OR changed OR s.completed_revision IS DISTINCT FROM s.revision);
END; $$;

CREATE FUNCTION reliability_example.complete_signal(
 p_owner text,p_source text,p_worker text,p_signal bigint,p_revision integer)
RETURNS boolean LANGUAGE plpgsql AS $$
BEGIN
 PERFORM reliability_example.assert_lease(p_owner,p_source,p_worker);
 UPDATE reliability_example.signals SET completed_revision=p_revision
 WHERE id=p_signal AND owner_id=p_owner AND source_id=p_source AND revision=p_revision;
 RETURN FOUND;
END; $$;

-- Reduced maintenance metadata, separate from the application's business state.
CREATE TABLE reliability_example.recovery_tasks (
 owner_id text NOT NULL, id text NOT NULL,
 attempts integer NOT NULL DEFAULT 0 CHECK(attempts BETWEEN 0 AND 5),
 attempt_at timestamptz, next_at timestamptz DEFAULT now(),
 pending boolean NOT NULL DEFAULT true, terminal boolean NOT NULL DEFAULT false,
 error_code text, PRIMARY KEY(owner_id,id)
);
CREATE FUNCTION reliability_example.begin_recovery(p_owner text,p_id text)
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE t reliability_example.recovery_tasks;
BEGIN
 SELECT * INTO t FROM reliability_example.recovery_tasks
 WHERE owner_id=p_owner AND id=p_id FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'task_missing'; END IF;
 IF t.terminal OR NOT t.pending OR t.next_at>now() THEN RETURN NULL; END IF;
 IF t.attempts>=5 THEN
  UPDATE reliability_example.recovery_tasks SET terminal=true,pending=false,next_at=NULL,
   error_code=coalesce(error_code,'unknown_processing_error') WHERE owner_id=p_owner AND id=p_id;
  RETURN NULL;
 END IF;
 UPDATE reliability_example.recovery_tasks SET attempts=attempts+1,
  attempt_at=clock_timestamp(),next_at=now()+interval '5 minutes',pending=true
 WHERE owner_id=p_owner AND id=p_id RETURNING * INTO t;
 RETURN to_jsonb(t);
END; $$;
CREATE FUNCTION reliability_example.finish_recovery(
 p_owner text,p_id text,p_attempt integer,p_at timestamptz,p_outcome text,p_error text)
RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE t reliability_example.recovery_tasks; is_terminal boolean;
BEGIN
 IF p_outcome IS NULL OR p_outcome NOT IN ('succeeded','failed','terminal') OR
  (p_error IS NOT NULL AND p_error NOT IN ('primary_signal_missing','candidate_revision_conflict',
   'storage_conflict','storage_unavailable','provider_timeout','provider_rate_limited','unknown_processing_error'))
 THEN RAISE EXCEPTION 'invalid_outcome'; END IF;
 SELECT * INTO t FROM reliability_example.recovery_tasks
 WHERE owner_id=p_owner AND id=p_id FOR UPDATE;
 IF NOT FOUND THEN RAISE EXCEPTION 'task_missing'; END IF;
 IF t.attempts IS DISTINCT FROM p_attempt OR t.attempt_at IS DISTINCT FROM p_at
 THEN RAISE EXCEPTION 'state_changed'; END IF;
 is_terminal:=p_outcome='terminal' OR (p_outcome='failed' AND p_attempt>=5);
 UPDATE reliability_example.recovery_tasks SET terminal=is_terminal,
  pending=p_outcome='failed' AND NOT is_terminal,error_code=p_error,
  attempts=CASE WHEN p_outcome='succeeded' THEN 0 ELSE attempts END,
  next_at=CASE WHEN p_outcome='failed' AND NOT is_terminal THEN now()+
   CASE p_attempt WHEN 1 THEN interval '5 minutes' WHEN 2 THEN interval '15 minutes'
    WHEN 3 THEN interval '1 hour' ELSE interval '6 hours' END ELSE NULL END
 WHERE owner_id=p_owner AND id=p_id RETURNING * INTO t;
 RETURN to_jsonb(t);
END; $$;

CREATE TABLE reliability_example.notifications (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 owner_id text NOT NULL, subject_id text NOT NULL, priority text NOT NULL,
 policy_version text NOT NULL, channel text NOT NULL CHECK(channel IN ('in_app','email')),
 status text NOT NULL CHECK(status IN ('pending','failed','sent','acknowledged','suppressed')),
 attempts integer NOT NULL DEFAULT 0, max_attempts integer NOT NULL DEFAULT 5,
 created_at timestamptz NOT NULL DEFAULT now(),next_at timestamptz NOT NULL DEFAULT now(),
 lease_owner text,lease_until timestamptz,error_code text,
 UNIQUE(owner_id,subject_id,priority,policy_version,channel)
);
CREATE FUNCTION reliability_example.enqueue_notification(
 p_owner text,p_subject text,p_priority text,p_policy text)
RETURNS integer LANGUAGE plpgsql AS $$
DECLARE n integer;
BEGIN
 -- Use the same subject row lock as production's candidate lock. The example
 -- uses a recovery task only as a synthetic subject and eligibility gate.
 PERFORM 1 FROM reliability_example.recovery_tasks WHERE owner_id=p_owner AND id=p_subject
  AND NOT pending AND NOT terminal FOR UPDATE;
 IF NOT FOUND THEN RETURN 0; END IF;
 IF EXISTS(SELECT 1 FROM reliability_example.notifications WHERE owner_id=p_owner
  AND subject_id=p_subject AND channel='in_app' AND status IN ('sent','acknowledged')) THEN RETURN 0; END IF;
 INSERT INTO reliability_example.notifications(owner_id,subject_id,priority,policy_version,channel,status)
 VALUES(p_owner,p_subject,p_priority,p_policy,'in_app','sent'),
       (p_owner,p_subject,p_priority,p_policy,'email','pending') ON CONFLICT DO NOTHING;
 GET DIAGNOSTICS n=ROW_COUNT;
 RETURN n;
END; $$;
CREATE FUNCTION reliability_example.claim_notifications(p_owner text,p_worker text)
RETURNS SETOF reliability_example.notifications LANGUAGE plpgsql AS $$
BEGIN
 UPDATE reliability_example.notifications SET status='suppressed',error_code='delivery_retry_window_expired'
 WHERE owner_id=p_owner AND channel='email' AND status IN ('pending','failed')
  AND created_at<now()-interval '23 hours';
 UPDATE reliability_example.notifications n SET status='suppressed',error_code='candidate_inactive'
 FROM reliability_example.recovery_tasks t WHERE n.owner_id=p_owner AND t.owner_id=n.owner_id
  AND t.id=n.subject_id AND (t.pending OR t.terminal) AND n.channel='email' AND n.status IN ('pending','failed');
 RETURN QUERY WITH due AS (
  SELECT n.id FROM reliability_example.notifications n
  JOIN reliability_example.recovery_tasks t ON t.owner_id=n.owner_id AND t.id=n.subject_id
  WHERE n.owner_id=p_owner AND n.channel='email' AND n.status IN ('pending','failed')
   AND NOT t.pending AND NOT t.terminal AND n.attempts<n.max_attempts AND n.next_at<=now()
   AND (n.lease_until IS NULL OR n.lease_until<=now())
  ORDER BY n.next_at,n.id LIMIT 5 FOR UPDATE OF n SKIP LOCKED
 ) UPDATE reliability_example.notifications n SET lease_owner=p_worker,
  lease_until=now()+interval '60 seconds',attempts=attempts+1
 FROM due WHERE n.id=due.id RETURNING n.*;
END; $$;
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA reliability_example FROM PUBLIC;
