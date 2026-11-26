-- S5/T3/A02: proof of the de-duplication and journal logic of rill/models/wallets_operations.yaml on a SYNTHETIC set (VALUES), read-only (SELECT on the demo connector's database, no table is read or written).
-- The expressions of `flags` (one suspicious row per operation, reasons combined) and of `jbal` (bad journal = unequal totals or no postings; linked to an event, a command, or neither) are copied from the model.
with flags_all(id, prec, category, sub_category, cause, reason) as (values
  -- op 1: chain break AND negative balance AND locked above real: three new reasons on ONE operation
  ('op1', 2, 'suspicious', 'new', null, 'Event chain break: balance_before differs from the previous balance_after, no confirmed cause'),
  ('op1', 2, 'suspicious', 'new', null, 'Event with a negative balance'),
  ('op1', 2, 'suspicious', 'new', null, 'Wallet balance negative or locked balance above real balance'),
  -- op 2: a known cause (MNY-07) plus a new reason (unbalanced journal)
  ('op2', 2, 'suspicious', 'known cause', 'mny07_precision', 'MNY-07: amount has more decimals than the currency allows (wallet accepts them)'),
  ('op2', 2, 'suspicious', 'new', null, 'Journal with unequal debit and credit totals or without postings'),
  -- op 3: a reverse without journal: reversed AND known suspicious (two categories, one suspicious row)
  ('op3', 1, 'reversed', 'rollback', null, 'Provider rollback of a bet (reverse event, reference rollback)'),
  ('op3', 2, 'suspicious', 'known cause', 'reverse_without_journal', 'CBK-05/MNY-05: reverse event without a ledger journal'),
  -- op 4: a single known reason
  ('op4', 2, 'suspicious', 'known cause', 'bet_limit_change', 'Bet limit change: the balance columns hold limit values (INV-02/03 known cause)')),
flags as (
  select id, prec, category, sub_category, cause, reason from flags_all where category <> 'suspicious'
  union all
  select id, 2, 'suspicious', case when bool_or(sub_category = 'new') then 'new' else 'known cause' end, max(cause), string_agg(reason, '; ' order by reason)
  from flags_all where category = 'suspicious' group by id)
select id, category, sub_category, cause, reason from flags order by id, category;

-- journals: j1 balanced, linked to an event; j2 unequal totals, linked to an R2 command; j3 no postings, linked to nothing; j4 unequal totals, linked to an event
with journals(id, source_event_id, result_link) as (values ('j1','e1',null), ('j2',null,'r2cmd'), ('j3',null,null), ('j4','e4',null)),
postings(journal_id, side, amount) as (values ('j1','debit',10),('j1','credit',10),('j2','debit',10),('j2','credit',7),('j4','debit',5),('j4','credit',4)),
jbal as (
  select j.id, j.source_event_id, j.result_link,
         coalesce(sum(case when p.side = 'debit' then p.amount else 0 end), 0) <> coalesce(sum(case when p.side = 'credit' then p.amount else 0 end), 0) or count(p.journal_id) = 0 as bad
  from journals j left join postings p on p.journal_id = j.id group by j.id, j.source_event_id, j.result_link)
select id, bad, case when not bad then 'ok' when source_event_id is not null then 'flagged on its event' when result_link is not null then 'flagged on its R2 command' else 'own row (orphan journal)' end as where_it_is_flagged from jbal order by id;
