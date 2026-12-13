-- Run once as a database administrator after init_db. Set the password separately,
-- after verifying the role's effective privileges on this database.
BEGIN;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'ngapsense_chatbot') THEN
        CREATE ROLE ngapsense_chatbot LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE;
    END IF;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO ngapsense_chatbot', current_database());
END
$$;

GRANT USAGE ON SCHEMA public TO ngapsense_chatbot;
GRANT SELECT ON public.stations, public.telemetry, public.alerts, public.water_alert_rules TO ngapsense_chatbot;

COMMIT;
