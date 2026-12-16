-- 015: giu_platform, a least-privilege role for the console, the public sign-up, billing and
-- logins, instead of the owner connection (which skips row-level security and can read
-- everything). The owner connection stays only for migrations, the scripts, and the console's
-- "Delete university" and "Download backup" (they must read or delete a university's chats and
-- documents).
--
-- giu_platform: LOGIN, not a superuser, not the owner of any table, no BYPASSRLS. It may make
-- universities and read plans, subscriptions and usage totals, but it can never read
-- documents (chunks), chats (conversations, messages), ratings (feedback), single usage rows,
-- assistants' settings or password hashes. Where the console needs numbers from those, it
-- calls SECURITY DEFINER functions below that return counts and totals only.
-- The password is NOT in this file: ALTER ROLE giu_platform PASSWORD '...'; (README).
--
-- Also: a university's own domains (Admin -> Website) are run as giu_app, which now sees and
-- changes only its own university's rows of tenant_domains (row-level security). Finding the
-- university of a host (every request, /tls-check) and "is this domain used anywhere" go
-- through functions that return only an id or true/false.
--
-- Nothing is deleted. Safe to run again: privileges are revoked and granted afresh, policies
-- and functions are replaced.

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'giu_platform') THEN
        CREATE ROLE giu_platform LOGIN;
    END IF;
    ALTER ROLE giu_platform LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO giu_platform', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO giu_platform;

-- ---------------------------------------------------------------- privileges, afresh
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM giu_platform;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM giu_platform;

-- Universities: made (console wizard, sign-up), suspended, approved, moved to another plan.
-- Never deleted by this role (the console's Delete uses the owner connection).
GRANT SELECT, INSERT ON tenants TO giu_platform;
GRANT UPDATE (status, plan) ON tenants TO giu_platform;
GRANT SELECT, INSERT ON tenant_domains TO giu_platform;              -- a new university's address
GRANT SELECT ON plans, agent_templates TO giu_platform;
GRANT UPDATE (name, price_egp, trial_days, monthly_token_cap, max_assistants, public, description,
              requests_per_minute, parallel_requests) ON plans TO giu_platform;
-- Assistants: made from a template or a name; counted. Their settings are never read.
GRANT INSERT ON agents TO giu_platform;
GRANT SELECT (tenant_id, deleted_at) ON agents TO giu_platform;
-- Users: the first admin is made; emails checked and listed. No password_hash: the console
-- login reads platform owners' hashes through platform_owner_login() only.
GRANT INSERT ON users TO giu_platform;
GRANT SELECT (id, email, name, role, tenant_id, active, created_at) ON users TO giu_platform;
GRANT UPDATE (last_login_at) ON users TO giu_platform;
-- Sign-up and billing
GRANT SELECT, INSERT, UPDATE ON signups, subscriptions TO giu_platform;
GRANT SELECT, INSERT ON checkouts TO giu_platform;
GRANT UPDATE (status, finished_at) ON checkouts TO giu_platform;
GRANT SELECT, INSERT ON billing_events TO giu_platform;
GRANT UPDATE (tenant_id, plan_key, amount_egp) ON billing_events TO giu_platform;
GRANT SELECT ON platform_settings TO giu_platform;
GRANT UPDATE (value) ON platform_settings TO giu_platform;
-- Logins (admin pages and console) and the one-time login links after a sign-up
GRANT SELECT, INSERT, UPDATE, DELETE ON sessions TO giu_platform;
GRANT SELECT, INSERT, DELETE ON login_tickets TO giu_platform;
-- No privilege at all on chunks, conversations, messages, feedback or usage.

-- Sequences of the tables it inserts into (today their keys are UUIDs or text, so there are
-- none; a serial column added later gets USAGE here, so an INSERT never fails for lack of it).
DO $$
DECLARE
    seq RECORD;
BEGIN
    FOR seq IN
        SELECT DISTINCT s.relname
        FROM pg_class s
        JOIN pg_depend d ON d.objid = s.oid AND d.deptype IN ('a', 'i')
        JOIN pg_class t ON t.oid = d.refobjid
        WHERE s.relkind = 'S' AND t.relnamespace = 'public'::regnamespace
          AND t.relname IN ('tenants', 'tenant_domains', 'agents', 'users', 'signups', 'subscriptions',
                            'checkouts', 'billing_events', 'sessions', 'login_tickets')
    LOOP
        EXECUTE format('GRANT USAGE ON SEQUENCE %I TO giu_platform', seq.relname);
    END LOOP;
END $$;

-- ---------------------------------------------------------------- row-level security
-- The tables with row-level security that it works on across universities. Its privileges
-- above still decide what it may do with those rows.
DROP POLICY IF EXISTS platform_insert ON tenants;
CREATE POLICY platform_insert ON tenants FOR INSERT TO giu_platform WITH CHECK (true);
DROP POLICY IF EXISTS platform_update ON tenants;
CREATE POLICY platform_update ON tenants FOR UPDATE TO giu_platform USING (true) WITH CHECK (true);
DO $$
DECLARE
    tname TEXT;
BEGIN
    FOREACH tname IN ARRAY ARRAY['users', 'agents', 'subscriptions', 'billing_events'] LOOP
        EXECUTE format('DROP POLICY IF EXISTS platform_access ON %I', tname);
        EXECUTE format('CREATE POLICY platform_access ON %I TO giu_platform USING (true) WITH CHECK (true)', tname);
    END LOOP;
END $$;

-- tenant_domains: until now every role read every row. Now giu_app sees and changes only its
-- own university's rows, and may only add, check and remove the domains a university added
-- itself (custom), added unverified. giu_platform reads all (console, sign-up checks) and adds
-- a new university's address.
ALTER TABLE tenant_domains ENABLE ROW LEVEL SECURITY;
ALTER TABLE tenant_domains FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS own_read ON tenant_domains;
CREATE POLICY own_read ON tenant_domains FOR SELECT TO giu_app
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid);
DROP POLICY IF EXISTS own_add ON tenant_domains;
CREATE POLICY own_add ON tenant_domains FOR INSERT TO giu_app
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid
                AND custom AND NOT verified AND NOT is_primary);
DROP POLICY IF EXISTS own_check ON tenant_domains;
CREATE POLICY own_check ON tenant_domains FOR UPDATE TO giu_app
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid AND custom)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid AND custom);
DROP POLICY IF EXISTS own_remove ON tenant_domains;
CREATE POLICY own_remove ON tenant_domains FOR DELETE TO giu_app
    USING (tenant_id = NULLIF(current_setting('app.tenant_id', true), '')::uuid AND custom);
DROP POLICY IF EXISTS platform_access ON tenant_domains;
CREATE POLICY platform_access ON tenant_domains TO giu_platform USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, DELETE ON tenant_domains TO giu_app;
GRANT UPDATE (verified, verified_at) ON tenant_domains TO giu_app;

-- ---------------------------------------------------------------- narrow functions
-- SECURITY DEFINER: they run as their owner (who made this migration), so each returns only
-- what its name says. search_path fixed; nobody but the named role may call them.

-- The university of a verified host (TenantMiddleware, /tls-check): its id, or NULL.
CREATE OR REPLACE FUNCTION tenant_of_host(p_host TEXT) RETURNS UUID
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT tenant_id FROM tenant_domains WHERE host = p_host AND verified
$$;
-- Whether a domain is used by any university (own domains: "already used").
CREATE OR REPLACE FUNCTION domain_in_use(p_host TEXT) RETURNS BOOLEAN
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT EXISTS (SELECT 1 FROM tenant_domains WHERE host = p_host)
$$;
-- The console login: a platform owner's account with its password hash (nobody else's).
CREATE OR REPLACE FUNCTION platform_owner_login(p_email TEXT)
    RETURNS TABLE (id UUID, email TEXT, name TEXT, role TEXT, tenant_id UUID, password_hash TEXT, active BOOLEAN)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT u.id, u.email, u.name, u.role, u.tenant_id, u.password_hash, u.active
    FROM users u WHERE u.email = p_email AND u.role = 'platform_owner'
$$;
-- The console's Universities page: numbers per university, never a chat or a message.
CREATE OR REPLACE FUNCTION platform_university_activity()
    RETURNS TABLE (tenant_id UUID, conversations BIGINT, questions_30d BIGINT, tokens_month BIGINT,
                   tokens_total BIGINT, tokens_30d BIGINT, cost_30d NUMERIC)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT t.id,
           (SELECT count(*) FROM conversations c WHERE c.tenant_id = t.id),
           (SELECT count(*) FROM messages m WHERE m.tenant_id = t.id AND m.role = 'user'
                                              AND m.created_at >= now() - interval '30 days'),
           (SELECT coalesce(sum(x.total_tokens), 0) FROM usage x
             WHERE x.tenant_id = t.id AND x.created_at >= date_trunc('month', now())),
           (SELECT coalesce(sum(x.total_tokens), 0) FROM usage x WHERE x.tenant_id = t.id),
           (SELECT coalesce(sum(x.total_tokens), 0) FROM usage x
             WHERE x.tenant_id = t.id AND x.created_at >= now() - interval '30 days'),
           (SELECT coalesce(sum(x.cost_usd), 0) FROM usage x
             WHERE x.tenant_id = t.id AND x.created_at >= now() - interval '30 days')
    FROM tenants t
$$;
-- The console's Models page: calls, tokens and cost per model in the last 30 days.
CREATE OR REPLACE FUNCTION platform_model_usage()
    RETURNS TABLE (model TEXT, kind TEXT, calls BIGINT, tokens BIGINT, cost NUMERIC)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT x.model, x.kind, count(*), sum(x.total_tokens), sum(x.cost_usd) FROM usage x
    WHERE x.created_at >= now() - interval '30 days' GROUP BY x.model, x.kind
$$;
-- The console's Usage page: calls, tokens and cost per university and month (last 6 months).
CREATE OR REPLACE FUNCTION platform_monthly_usage()
    RETURNS TABLE (tenant_id UUID, month TEXT, calls BIGINT, tokens BIGINT, cost NUMERIC)
    LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp AS $$
    SELECT x.tenant_id, to_char(date_trunc('month', x.created_at), 'YYYY-MM'), count(*),
           sum(x.total_tokens), sum(x.cost_usd)
    FROM usage x WHERE x.created_at >= date_trunc('month', now()) - interval '5 months'
    GROUP BY 1, 2
$$;

REVOKE ALL ON FUNCTION tenant_of_host(TEXT), domain_in_use(TEXT), platform_owner_login(TEXT),
                       platform_university_activity(), platform_model_usage(), platform_monthly_usage() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION tenant_of_host(TEXT), domain_in_use(TEXT) TO giu_app;
GRANT EXECUTE ON FUNCTION platform_owner_login(TEXT), platform_university_activity(), platform_model_usage(),
                          platform_monthly_usage() TO giu_platform;
