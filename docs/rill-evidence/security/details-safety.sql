-- S6/T3 AC4: the keys of security_events.details in the demo data (read-only SELECT), listed before any of them is shown. Run:
--   docker exec -i -e PGOPTIONS='-c default_transaction_read_only=on' wallet-e2e-demo-postgres-1 psql -U postgres -d casino_wallet_prod -X -f - < details-safety.sql
\echo '== keys of details per event type, with the type of the value, the number of distinct values and the longest value (values are listed only where they come from a closed list)'
select e.event_type, k.key, jsonb_typeof(e.details -> k.key) as json_type, count(*) as events, count(distinct e.details ->> k.key) as distinct_values, max(length(e.details ->> k.key)) as longest
from security_events e, jsonb_object_keys(e.details) as k(key) group by 1, 2, 3 order by 1, 2;
\echo '== events with no details at all'
select event_type, count(*) from security_events where details = '{}'::jsonb group by 1 order by 1;
\echo '== the values of the keys that are shown (method, path, reason of refusal events): all of them'
select e.event_type, k.key, e.details ->> k.key as value, count(*) from security_events e, jsonb_object_keys(e.details) as k(key) where e.event_type = 'signature_rejected' group by 1, 2, 3 order by 1, 2, 3;
\echo '== the free-text key (key_deactivated reason): only the number of events, never the text'
select count(*) as events_with_free_text_reason from security_events where event_type = 'key_deactivated' and details ? 'reason';
