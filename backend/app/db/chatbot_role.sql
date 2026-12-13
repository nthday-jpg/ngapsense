-- Run as a database administrator after init_db. Set the password separately.
BEGIN;
SET LOCAL search_path = pg_catalog, public;

DO $$
DECLARE
    chatbot constant name := 'ngapsense_chatbot';
    allowed constant regclass[] := ARRAY[
        'public.stations'::regclass, 'public.telemetry'::regclass,
        'public.alerts'::regclass, 'public.water_alert_rules'::regclass
    ];
    write_privileges text := 'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER';
    role_id oid;
    object_name text;
    allowed_table regclass;
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = chatbot) THEN
        CREATE ROLE ngapsense_chatbot NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
    SELECT oid INTO role_id FROM pg_roles WHERE rolname = chatbot;

    IF EXISTS (SELECT FROM pg_roles WHERE oid = role_id AND
               (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
       OR EXISTS (SELECT FROM pg_auth_members WHERE member = role_id)
       OR EXISTS (SELECT FROM pg_shdepend WHERE refclassid = 'pg_authid'::regclass
                    AND refobjid = role_id AND deptype = 'o') THEN
        RAISE EXCEPTION 'Chatbot role must have no elevated attributes, memberships or object ownership';
    END IF;

    EXECUTE format('GRANT CONNECT ON DATABASE %I TO %I', current_database(), chatbot);
    GRANT USAGE ON SCHEMA public TO ngapsense_chatbot;
    GRANT SELECT ON public.stations, public.telemetry, public.alerts, public.water_alert_rules TO ngapsense_chatbot;

    IF has_database_privilege(role_id, current_database(), 'CREATE') THEN
        RAISE EXCEPTION 'Chatbot has CREATE on the database';
    END IF;
    SELECT nspname INTO object_name FROM pg_namespace
    WHERE nspname NOT IN ('pg_catalog', 'information_schema') AND nspname !~ '^pg_(toast|temp)'
      AND (has_schema_privilege(role_id, oid, 'CREATE')
           OR (nspname <> 'public' AND has_schema_privilege(role_id, oid, 'USAGE')))
    LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'Chatbot has unexpected access to schema %', object_name;
    END IF;

    IF current_setting('server_version_num')::integer >= 170000 THEN
        write_privileges := write_privileges || ', MAINTAIN';
    END IF;
    SELECT oid::regclass::text INTO object_name FROM pg_class
    WHERE relnamespace = 'public'::regnamespace AND (
        (relkind IN ('r', 'p', 'v', 'm', 'f') AND (
            has_table_privilege(role_id, oid, write_privileges || ', SELECT WITH GRANT OPTION')
            OR has_any_column_privilege(role_id, oid, 'INSERT, UPDATE, REFERENCES, SELECT WITH GRANT OPTION')
            OR (oid <> ALL(allowed) AND has_any_column_privilege(role_id, oid, 'SELECT'))
        ))
        OR (relkind = 'S' AND has_sequence_privilege(role_id, oid, 'SELECT, UPDATE, USAGE'))
    ) LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'Chatbot has unexpected privileges on %', object_name;
    END IF;

    SELECT oid::regprocedure::text INTO object_name FROM pg_proc
    WHERE pronamespace = 'public'::regnamespace AND has_function_privilege(role_id, oid, 'EXECUTE')
    LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'Chatbot can execute %', object_name;
    END IF;
    IF EXISTS (SELECT FROM pg_largeobject_metadata, LATERAL aclexplode(lomacl)
               WHERE grantee IN (0, role_id) AND privilege_type IN ('SELECT', 'UPDATE')) THEN
        RAISE EXCEPTION 'Chatbot has access to an existing large object';
    END IF;

    -- Supabase services rely on PUBLIC TEMP. The app forbids DDL in an explicit read-only transaction.
    FOREACH allowed_table IN ARRAY allowed LOOP
        IF EXISTS (SELECT FROM pg_class WHERE oid = allowed_table AND relrowsecurity)
           AND NOT EXISTS (SELECT FROM pg_policy WHERE polrelid = allowed_table AND polname = 'ngapsense_chatbot_read') THEN
            EXECUTE format('CREATE POLICY ngapsense_chatbot_read ON %s FOR SELECT TO %I USING (true)',
                           allowed_table, chatbot);
        END IF;
    END LOOP;

    ALTER ROLE ngapsense_chatbot LOGIN;
END;
$$;

COMMIT;
