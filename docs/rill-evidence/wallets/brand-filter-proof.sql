-- S5/T3/A03: other-brand and other-tenant journals are excluded (read-only: SELECTs, a VALUES set and read-only counts on the demo database).
-- Part 1: the filter expression of the `jbal` and `rows_journal` CTEs of rill/models/wallets_operations.yaml on synthetic journals.
with journals(id, tenant_id, brand_id, source_event_id, bad) as (values
  ('j-demo-ok',        'de0de0de-0000-4000-8000-000000000001', 'demo-brand',  null, false),
  ('j-demo-bad',       'de0de0de-0000-4000-8000-000000000001', 'demo-brand',  null, true),   -- demo, bad, orphan: becomes a row
  ('j-otherbrand-bad', 'de0de0de-0000-4000-8000-000000000001', 'other-brand', null, true),   -- same tenant, another brand: must be excluded
  ('j-othertenant-bad','115ae229-4868-4726-8fbc-94c0b551750f', 'demo-brand',  null, true))   -- another tenant: must be excluded
select id, 'row in the dashboard' as result from journals j
where j.tenant_id = 'de0de0de-0000-4000-8000-000000000001' and j.brand_id = 'demo-brand' and j.bad and j.source_event_id is null;

-- Part 2: the real demo database, read-only. Journals and postings by tenant and brand (every demo-tenant row must carry brand demo-brand), and the real predicate
-- (unequal totals or no postings, no event) over ALL tenants and brands: no bad journal exists anywhere, so the orphan path is empty.
select 'ledger_journals' as source, tenant_id, brand_id, count(*) from ledger_journals group by 2, 3
union all select 'ledger_postings', tenant_id, brand_id, count(*) from ledger_postings group by 2, 3
union all select 'transaction_events', tenant_id, brand_id, count(*) from transaction_events group by 2, 3
union all select 'wallet_operation_results', tenant_id, brand_id, count(*) from wallet_operation_results group by 2, 3
union all select 'wallets', tenant_id, brand_id, count(*) from wallets group by 2, 3 order by 1, 2, 3;

select 'bad journals, all tenants and brands' as what, count(*) from (
  select j.id from ledger_journals j left join ledger_postings p on p.journal_id = j.id group by j.id
  having coalesce(sum(case when p.side = 'debit' then p.amount else 0 end), 0) <> coalesce(sum(case when p.side = 'credit' then p.amount else 0 end), 0) or count(p.id) = 0) b;
