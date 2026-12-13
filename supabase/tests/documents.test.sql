begin;
create extension if not exists pgtap with schema extensions;
set local search_path = public, extensions, auth;

select plan(46);

select ok((select not public and file_size_limit = 10485760
           from storage.buckets where id = 'voice-documents'), 'private PDF bucket');
select ok(not exists (
    select from pg_tables
    where schemaname = 'public' and tablename in (
      'documents','pages','chunks','ingestion_runs','call_sessions','call_quota_windows'
    ) and not rowsecurity
), 'RLS on all application tables');
select ok(not exists (
    select from pg_tables t cross join (values ('anon'), ('authenticated')) v(role)
    where t.schemaname = 'public' and t.tablename in (
      'documents','pages','chunks','ingestion_runs','call_sessions','call_quota_windows'
    ) and has_table_privilege(v.role, format('public.%I', t.tablename), 'SELECT,INSERT,UPDATE,DELETE')
), 'no direct application-table grants');
select ok(not exists (
    select from pg_proc p join pg_namespace n on n.oid = p.pronamespace
    cross join (values ('anon'), ('authenticated')) v(role)
    where n.nspname = 'public' and p.proname in (
      'reserve_document','change_document','queue_sample','claim_ingestion','finish_ingestion',
      'cleanup_documents','reserve_call','claim_call','search_call_chunks',
      'call_document_catalog','call_document_matches'
    ) and has_function_privilege(v.role, p.oid, 'EXECUTE')
), 'all internal RPCs deny both browser roles');

insert into auth.users(id) values ('00000000-0000-0000-0000-000000000101'),
  ('00000000-0000-0000-0000-000000000102');
create temporary table fixture(name text primary key, id uuid);
insert into fixture values
  ('owner', '00000000-0000-0000-0000-000000000101'),
  ('other', '00000000-0000-0000-0000-000000000102'),
  ('doc', '00000000-0000-0000-0000-000000000111'),
  ('call', '00000000-0000-0000-0000-000000000112');
select is(reserve_document((select id from fixture where name='doc'),
  (select id from fixture where name='owner'), 'Expenses', 1200)->>'status',
  'awaiting_upload', 'owner reserves a document');
select is(reserve_document((select id from fixture where name='doc'),
  (select id from fixture where name='other'), 'Expenses', 1200)->>'error',
  'document_not_found', 'foreign id stays private');
select is(change_document((select id from fixture where name='doc'),
  (select id from fixture where name='owner'), 'complete', null)->>'error',
  'upload_missing', 'missing PDF is recoverable');
select is(change_document((select id from fixture where name='doc'),
  (select id from fixture where name='owner'), 'complete', 1200)->>'status',
  'queued', 'complete queues ingestion');
create temporary table first_lease as select claim_ingestion(array[
  (select id from fixture where name='doc')
]) as job;
select ok((select job is not null from first_lease), 'worker can lease queued document');
select ok(claim_ingestion(array[(select id from fixture where name='doc')]) is null,
  'a leased document cannot be claimed again');
update ingestion_runs set lease_until = now() - interval '1 second'
where document_id = (select id from fixture where name='doc');
create temporary table second_lease as select claim_ingestion(array[
  (select id from fixture where name='doc')
]) as job;
select ok((select a.job->>'lease_id' <> b.job->>'lease_id' from first_lease a, second_lease b),
  'expired lease is replaced');
select ok(not finish_ingestion((select id from fixture where name='doc'),
  (select (job->>'lease_id')::uuid from first_lease), '[]', null), 'stale lease cannot publish');
select ok(finish_ingestion((select id from fixture where name='doc'),
  (select (job->>'lease_id')::uuid from second_lease),
  jsonb_build_array(jsonb_build_object('page',1,'chunks','[]'::jsonb),
    jsonb_build_object('page',2,'chunks',jsonb_build_array(jsonb_build_object(
      'ordinal',1,'content','reembolso 10 dias',
      'embedding', array_fill(1::real, array[1536])::vector::text)))),
  null), 'valid lease publishes pages and chunks together');

select is(reserve_call((select id from fixture where name='call'),
  (select id from fixture where name='other'), 'library',
  array[(select id from fixture where name='doc')], 'ask','es','web-docs-sql',
  'sql-visitor','', '{}')->>'error', 'document_not_found', 'foreign selection is rejected');
select is(reserve_call((select id from fixture where name='call'),
  (select id from fixture where name='owner'), 'library', null, 'ask','es','web-docs-sql',
  'sql-visitor','', '{}')->>'call_id', (select id::text from fixture where name='call'),
  'full private library can be reserved');
select is((select count(*) from call_document_catalog((select id from fixture where name='call'),
  'web-docs-sql')), 0::bigint, 'unclaimed calls cannot read the catalog');
select is((select count(*) from call_document_matches((select id from fixture where name='call'),
  'web-docs-sql', (select id from fixture where name='doc'), 'reembolso', 2)),
  0::bigint, 'unclaimed calls cannot search a PDF');
select is((select identity from claim_call((select id from fixture where name='call'),
  'web-docs-sql')), 'sql-visitor', 'reservation binds the participant');
select is((select count(*) from call_document_catalog((select id from fixture where name='call'),
  'wrong-room')), 0::bigint, 'catalog rejects a mismatched room');
select is((select page from call_document_catalog((select id from fixture where name='call'),
  'web-docs-sql')), 2, 'catalog skips an empty first page and preserves the physical page');
select is((select count(*) from call_document_matches((select id from fixture where name='call'),
  'wrong-room', (select id from fixture where name='doc'), 'reembolso', 2)),
  0::bigint, 'document search rejects a mismatched room');
select is((select page from call_document_matches((select id from fixture where name='call'),
  'web-docs-sql', (select id from fixture where name='doc'), 'reembolso', 2)),
  2, 'document search reaches a requested page');
select is((select page from search_call_chunks((select id from fixture where name='call'),
  'web-docs-sql','reembolso',null)), 2, 'lexical retrieval preserves the physical page');
select ok(active_call_scope((select id from fixture where name='call'),
  'web-docs-sql') is not null, 'scope available during call');
select ok(active_call_scope((select id from fixture where name='call'),
  'other') is null, 'scope bound to correct room');
select ok(exists(select from selected_matches((select id from fixture where name='call'),
  'web-docs-sql',array[1],'',2)), 'scoped retrieval reaches page 2');
select is((select count(*) from claim_call((select id from fixture where name='call'),
  'web-docs-sql')), 0::bigint, 'a room is claimed only once');
update call_quota_windows set count = 12 where scope = (
  'library:' || (select id::text from fixture where name='owner'));
select is(reserve_call(gen_random_uuid(), (select id from fixture where name='owner'),
  'library', null, 'ask','es','web-docs-sql-limited','sql-visitor-limited','','{}')->>'error',
  'rate_limited', 'private quota stops another reservation');
update call_quota_windows set window_start = window_start - interval '1 hour' where scope = (
  'library:' || (select id::text from fixture where name='owner'));
select ok(reserve_call(gen_random_uuid(), (select id from fixture where name='owner'),
  'library', null, 'ask','es','web-docs-sql-next','sql-visitor-next','','{}') ? 'call_id',
  'the previous UTC hour does not block a reservation');
update documents set expires_at = now() - interval '1 second'
where id = (select id from fixture where name='doc');
select ok(active_call_scope((select id from fixture where name='call'),
  'web-docs-sql') is null, 'expiry revokes memory access');
select is((select count(*) from search_call_chunks((select id from fixture where name='call'),
  'web-docs-sql','reembolso',null)), 0::bigint, 'expired documents disappear before cleanup');
select is((select count(*) from call_document_catalog((select id from fixture where name='call'),
  'web-docs-sql')), 0::bigint, 'expired documents disappear from the catalog');
select lives_ok('select * from cleanup_documents()', 'cleanup can transition expired documents');
select is((select count(*) from pages where document_id = (select id from fixture where name='doc')),
  0::bigint, 'expiry cleanup removes indexed pages');

select is(reserve_document('00000000-0000-0000-0000-000000000113',
  (select id from fixture where name='owner'), 'Retry example', 1200)->>'status',
  'awaiting_upload', 'a second document can be reserved');
select is(change_document('00000000-0000-0000-0000-000000000113',
  (select id from fixture where name='owner'), 'complete', 1200)->>'status',
  'queued', 'second document enters ingestion queue');
create temporary table retry_lease as select claim_ingestion(array[
  '00000000-0000-0000-0000-000000000113'::uuid
]) as job;
select ok(finish_ingestion('00000000-0000-0000-0000-000000000113',
  (select (job->>'lease_id')::uuid from retry_lease), '[]', 'processing_timeout')
  , 'processing timeout records the failed attempt');
select ok((select status = 'queued' from documents
       where id = '00000000-0000-0000-0000-000000000113'),
  'processing timeout retains automatic retry');

update ingestion_runs set next_attempt_at=now()
  where document_id='00000000-0000-0000-0000-000000000113';
create temporary table abandoned as select claim_ingestion(array[
  '00000000-0000-0000-0000-000000000113'::uuid
]) as job;
update ingestion_runs set lease_until=now()-interval '1 second'
  where document_id='00000000-0000-0000-0000-000000000113';
create temporary table recovered as select claim_ingestion(array[
  '00000000-0000-0000-0000-000000000113'::uuid
]) as job;
select ok((select job->>'lease_id' from recovered) <> (select job->>'lease_id' from abandoned),
  'worker can recover an expired lease');
select ok(not finish_ingestion('00000000-0000-0000-0000-000000000113',
  (select (job->>'lease_id')::uuid from abandoned),'[]',null), 'late worker cannot publish');
select is(close_workspace((select id from fixture where name='owner'))->>'status',
  'deleting','workspace is revoked');
select ok(not finish_ingestion('00000000-0000-0000-0000-000000000113',
  (select (job->>'lease_id')::uuid from recovered),'[]',null), 'closure beats extraction');
select is(close_workspace((select id from fixture where name='owner'))->>'status',
  'deleting','repeat workspace deletion is safe');
select is(reserve_document(gen_random_uuid(), (select id from fixture where name='owner'),
  'late', 1200)->>'error','unauthorized','closed owner cannot reserve');
select is((select count(*) from call_sessions where owner_id =
  (select id from fixture where name='owner')),0::bigint,'calls revoked');
select is((select count(*) from documents where owner_id =
  (select id from fixture where name='owner') and status <> 'deleting'),0::bigint,'all retired');
select * from finish();
rollback;
