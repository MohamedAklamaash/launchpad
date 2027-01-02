DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'launchpad_dns_writer') THEN
        CREATE ROLE launchpad_dns_writer LOGIN PASSWORD 'CHANGE_ME_SET_VIA_ENV_NOT_THIS_FILE';
    END IF;
END
$$;

GRANT CONNECT ON DATABASE infrastructure_db TO launchpad_dns_writer;
GRANT USAGE ON SCHEMA public TO launchpad_dns_writer;

GRANT SELECT ON api_infrastructure TO launchpad_dns_writer;
GRANT UPDATE (host_readiness_version) ON api_infrastructure TO launchpad_dns_writer;
GRANT SELECT ON environments TO launchpad_dns_writer;
GRANT SELECT ON api_infrastructurecertificate TO launchpad_dns_writer;

GRANT SELECT, INSERT, UPDATE, DELETE ON api_platformdnsrecord TO launchpad_dns_writer;

