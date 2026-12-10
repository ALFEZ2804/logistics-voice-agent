-- The API is the only caller. These RPCs do not confer database privileges.
alter table public.documents add column sample_sha256 text;

create function public.reserve_document(p_id uuid, p_owner uuid, p_title text, p_size bigint)
returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare d documents;
begin
  perform pg_advisory_xact_lock(hashtextextended(p_owner::text, 0));
  select * into d from documents where id = p_id for update;
  if found then
    if d.owner_id is distinct from p_owner or d.status = 'deleting'
       or d.expires_at <= now() then return '{"error":"document_not_found"}'; end if;
    if d.title <> p_title or d.size_bytes <> p_size then
      return '{"error":"reservation_conflict"}';
    end if;
  else
    if (select count(*) from documents where owner_id = p_owner) >= 20 then
      return '{"error":"library_full"}';
    end if;
    insert into documents(id, owner_id, title, size_bytes, storage_path)
    values(p_id, p_owner, p_title, p_size, p_owner || '/' || p_id || '.pdf')
    on conflict (id) do nothing returning * into d;
    if not found then return '{"error":"document_not_found"}'; end if;
  end if;
  if d.status = 'awaiting_upload' then
    update documents set upload_token_valid_until = now() + interval '2 hours 1 minute'
    where id = d.id returning * into d;
  end if;
  return jsonb_build_object('id', d.id, 'status', d.status, 'storage_path', d.storage_path);
end $$;

create function public.change_document(p_id uuid, p_owner uuid, p_action text, p_size bigint)
returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare d documents;
begin
  select * into d from documents where id = p_id and owner_id = p_owner for update;
  if not found then return '{"error":"document_not_found"}'; end if;
  if p_action = 'delete' and d.status = 'deleting' then
    return jsonb_build_object('id', d.id, 'status', d.status);
  end if;
  if d.status = 'deleting' or d.expires_at <= now() then
    return '{"error":"document_not_found"}';
  end if;
  if p_action = 'delete' then
    update documents set status = 'deleting' where id = d.id returning * into d;
    delete from pages where document_id = d.id;
  elsif p_action = 'complete' and d.status = 'awaiting_upload' then
    if p_size is null then return '{"error":"upload_missing"}'; end if;
    if p_size <> d.size_bytes then return '{"error":"size_mismatch"}'; end if;
    update documents set status = 'queued', expires_at = now() + interval '30 days'
      where id = d.id returning * into d;
    insert into ingestion_runs(document_id) values(d.id);
  elsif p_action = 'retry' then
    if d.status <> 'failed' or d.error_code <> 'ingestion_unavailable' then
      return '{"error":"retry_unavailable"}';
    end if;
    update documents set status = 'queued', error_code = null where id = d.id returning * into d;
    update ingestion_runs set attempts = 0, next_attempt_at = now(), lease_id = null,
      lease_until = null, started_at = null, finished_at = null where document_id = d.id;
  end if;
  return jsonb_build_object('id', d.id, 'status', d.status);
end $$;

create function public.queue_sample(p_id uuid, p_key text, p_title text, p_hash text, p_size bigint)
returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare d documents;
begin
  perform pg_advisory_xact_lock(hashtextextended(p_key, 41));
  insert into documents(id, sample_key, title, storage_path, sample_sha256, size_bytes, status)
  values(p_id, p_key, p_title, 'samples/logistica-v1/' || p_key, p_hash, p_size, 'queued')
  on conflict (sample_key) do nothing;
  select * into d from documents where sample_key = p_key for update;
  if d.sample_sha256 is distinct from p_hash then return '{"error":"sample_has_changed"}'; end if;
  if d.status = 'failed' and d.error_code = 'ingestion_unavailable' then
    update documents set status = 'queued', error_code = null where id = d.id returning * into d;
    delete from ingestion_runs where document_id = d.id;
  end if;
  if d.status = 'queued' then
    insert into ingestion_runs(document_id) values(d.id) on conflict do nothing;
  end if;
  return jsonb_build_object('id', d.id, 'status', d.status);
end $$;

create function public.claim_ingestion(p_only uuid[])
returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare d documents; r ingestion_runs;
begin
  with exhausted as (
    select d0.id from documents d0 join ingestion_runs r0 on r0.document_id = d0.id
    where d0.status = 'processing' and r0.lease_until <= now() and r0.attempts >= 3
    for update of d0 skip locked
  )
  update documents set status = 'failed', error_code = 'ingestion_unavailable'
  where id in (select id from exhausted);
  select d0.* into d from documents d0 join ingestion_runs r0 on r0.document_id = d0.id
  where (p_only is null or d0.id = any(p_only))
    and (d0.expires_at is null or d0.expires_at > now()) and r0.attempts < 3
    and ((d0.status = 'queued' and r0.next_attempt_at <= now())
         or (d0.status = 'processing' and r0.lease_until <= now()))
  order by r0.next_attempt_at, d0.id limit 1 for update of d0 skip locked;
  if not found then return null; end if;
  update ingestion_runs set attempts = attempts + 1, lease_id = gen_random_uuid(),
    lease_until = now() + interval '120 seconds', started_at = now()
  where document_id = d.id returning * into r;
  update documents set status = 'processing' where id = d.id;
  return jsonb_build_object('id', d.id, 'storage_path', d.storage_path, 'lease_id', r.lease_id,
                            'size_bytes', d.size_bytes, 'sample_sha256', d.sample_sha256);
end $$;

create function public.finish_ingestion(p_id uuid, p_lease uuid, p_pages jsonb, p_error text)
returns boolean language plpgsql security invoker set search_path = public, extensions, pg_temp as $$
declare r ingestion_runs;
begin
  perform 1 from documents d where d.id = p_id and d.status = 'processing'
    and (d.expires_at is null or d.expires_at > now()) for update;
  if not found then return false; end if;
  select * into r from ingestion_runs where document_id = p_id and lease_id = p_lease
    and lease_until > now() for update;
  if not found then return false; end if;
  if p_error is null then
    insert into pages(document_id, page_number)
    select p_id, (page->>'page')::integer from jsonb_array_elements(p_pages) page;
    insert into chunks(page_id, ordinal, content, embedding)
    select p.id, c.ordinal, c.content, c.embedding::vector
    from jsonb_array_elements(p_pages) page
    join pages p on p.document_id = p_id and p.page_number = (page->>'page')::integer
    cross join lateral jsonb_to_recordset(page->'chunks')
      as c(ordinal integer, content text, embedding text);
    update documents set status = 'ready', error_code = null where id = p_id;
  elsif p_error = 'ingestion_unavailable' and r.attempts < 3 then
    update documents set status = 'queued', error_code = null where id = p_id;
    update ingestion_runs set next_attempt_at = now() +
      case r.attempts when 1 then interval '15 seconds' else interval '60 seconds' end
      where document_id = p_id;
  else
    update documents set status = 'failed', error_code = p_error where id = p_id;
  end if;
  update ingestion_runs set lease_until = null, lease_id = null, finished_at = now()
    where document_id = p_id;
  return true;
end $$;

create function public.cleanup_documents()
returns table(id uuid, storage_path text)
language plpgsql security invoker set search_path = public, pg_temp as $$
begin
  with expired as (
    update documents d set status = 'deleting'
    where d.owner_id is not null and d.status <> 'deleting'
      and (d.expires_at <= now() or (
          d.status = 'awaiting_upload' and
          coalesce(d.upload_token_valid_until, d.created_at)
            + interval '5 minutes' <= now()))
    returning d.id
  )
  delete from pages p where p.document_id in (select expired.id from expired);
  delete from call_sessions s where coalesce(s.expires_at, s.claim_by) <= now();
  delete from call_quota_windows w where w.window_start < now() - interval '48 hours';
  return query select d.id, d.storage_path from documents d where d.status = 'deleting'
    and coalesce(d.upload_token_valid_until, d.created_at) + interval '5 minutes' <= now()
    order by d.updated_at limit 100;
end $$;

create function public.reserve_call(
  p_id uuid, p_owner uuid, p_source call_source, p_ids uuid[], p_mode study_mode,
  p_language text, p_room text, p_identity text, p_scope text, p_sample_keys text[]
)
returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare
  selected uuid[];
  hour_start timestamptz := date_trunc('hour', now(), 'UTC');
  day_start timestamptz := date_trunc('day', now(), 'UTC');
  hour_scope text := 'library:' || p_owner;
  hourly_limit integer := 12;
  retry_seconds integer := 0;
begin
  if p_source = 'sample' then
    select array_agg(d.id order by d.sample_key) into selected from documents d
    where d.sample_key = any(p_sample_keys) and d.status = 'ready';
    if cardinality(coalesce(selected, '{}')) <> cardinality(p_sample_keys) then
      return '{"error":"sample_unavailable"}';
    end if;
    hourly_limit := 3;
    hour_scope := 'sample:' || p_scope;
    perform pg_advisory_xact_lock(hashtextextended('public:total', 2));
    if (select count from call_quota_windows where scope = 'sample:total'
        and window_start = day_start) >= 30 then
      retry_seconds := ceil(extract(epoch from day_start + interval '1 day' - now()));
    end if;
  else
    if p_ids is not null and exists (
      select from unnest(p_ids) wanted
      where not exists (select from documents d where d.id = wanted and d.owner_id = p_owner)
    ) then return '{"error":"document_not_found"}'; end if;
    select array_agg(d.id order by d.id) into selected from documents d
      where d.owner_id = p_owner and d.status = 'ready' and d.expires_at > now()
        and (p_ids is null or d.id = any(p_ids));
    if selected is null or (p_ids is not null and cardinality(selected) <> cardinality(p_ids)) then
      return '{"error":"documents_not_ready"}';
    end if;
  end if;
  perform pg_advisory_xact_lock(hashtextextended(hour_scope, 3));
  if (select count from call_quota_windows where scope = hour_scope
      and window_start = hour_start) >= hourly_limit then
    retry_seconds := greatest(retry_seconds,
      ceil(extract(epoch from hour_start + interval '1 hour' - now()))::integer);
  end if;
  if retry_seconds > 0 then
    return jsonb_build_object('error', 'rate_limited', 'retry_after', retry_seconds);
  end if;
  insert into call_quota_windows values(hour_scope, hour_start, 1)
  on conflict (scope, window_start) do update set count = call_quota_windows.count + 1;
  if p_source = 'sample' then
    insert into call_quota_windows values('sample:total', day_start, 1)
    on conflict (scope, window_start) do update set count = call_quota_windows.count + 1;
  end if;
  insert into call_sessions(id, room_name, identity, source, owner_id, mode, language,
                            document_ids, claim_by)
  values(p_id, p_room, p_identity, p_source, p_owner, p_mode, p_language,
         selected, now() + interval '60 seconds');
  return jsonb_build_object('call_id', p_id);
end $$;

create function public.claim_call(p_id uuid, p_room text)
returns table(identity text, mode study_mode, language text)
language sql security invoker set search_path = public, pg_temp as $$
  update call_sessions s set claimed_at = now(), expires_at = now() + interval '240 seconds'
  where s.id = p_id and s.room_name = p_room and s.claim_by > now() and s.claimed_at is null
  returning s.identity, s.mode, s.language
$$;

create function public.search_call_chunks(p_id uuid, p_room text, p_query text, p_embedding text)
returns table(id uuid, document_id uuid, title text, page integer, text text, sample_key text,
              lexical_score real, semantic_score double precision)
language sql stable security invoker set search_path = public, extensions, pg_temp as $$
with scope as materialized (
  select c.id, d.id as document_id, d.title, p.page_number, c.content, d.sample_key, c.fts,
    c.embedding
  from call_sessions s join documents d on d.id = any(s.document_ids)
  join pages p on p.document_id = d.id join chunks c on c.page_id = p.id
  where s.id = p_id and s.room_name = p_room and s.claimed_at is not null and s.expires_at > now()
    and d.status = 'ready' and (
      (s.source = 'sample' and d.sample_key is not null) or
      (s.source = 'library' and d.owner_id = s.owner_id and d.expires_at > now())
    )
), terms as (
  select plainto_tsquery('simple', p_query) as q,
    (select to_tsquery('simple', string_agg(quote_literal(term), ' | '))
      from unnest(tsvector_to_array(to_tsvector('simple', p_query))) term
      where length(term) > 2 and term not in (
        'and','the','what','when','how','for','from','which','about','does',
        'los','las','del','por','para','una','que','qué','con','hace','cuántos','cuál','dime'
      )
    ) as partial,
    array(select term[1] from regexp_matches(lower(p_query), '([[:alnum:]-]*[0-9][[:alnum:]-]*)', 'g') term)
    as codes
), lex_scores as (
  select scope.id, (2 * ts_rank_cd(scope.fts, terms.q)
    + coalesce(ts_rank_cd(scope.fts, terms.partial), 0)) as score, exists (
    select from unnest(terms.codes) code where strpos(lower(scope.content), code) > 0
  ) as literal, (scope.fts @@ terms.q or scope.fts @@ terms.partial) as matched
  from scope cross join terms
), lex as (
  select lex_scores.id, score, row_number() over(order by literal desc, score desc, lex_scores.id) as rank
  from lex_scores where literal or matched order by rank limit 12
), sem_scores as (
  select scope.id, 1 - (scope.embedding <=> p_embedding::vector) as score
  from scope where p_embedding is not null
), sem as (
  select sem_scores.id, score, row_number() over(order by score desc, sem_scores.id) as rank
  from sem_scores where score >= 0.4 order by rank limit 12
), fused as (
  select scope.*, coalesce(lex.score, 0) as lscore, coalesce(sem.score, 0) as sscore,
    coalesce(1.0 / (60 + lex.rank), 0) + coalesce(1.0 / (60 + sem.rank), 0) as combined
  from scope left join lex on lex.id = scope.id left join sem on sem.id = scope.id
  where lex.id is not null or sem.id is not null
), page_limited as (
  select fused.*, row_number() over(
    partition by fused.document_id, page_number order by combined desc, fused.id
  ) as page_rank from fused
)
select f.id, f.document_id, f.title, f.page_number, f.content, f.sample_key, f.lscore::real, f.sscore
from page_limited f where page_rank <= 2 order by combined desc, f.id limit 5
$$;

revoke all on public.documents, public.pages, public.chunks, public.ingestion_runs,
  public.call_sessions, public.call_quota_windows from public, anon, authenticated;
grant select, insert, update, delete on public.documents, public.pages, public.chunks,
  public.ingestion_runs, public.call_sessions, public.call_quota_windows to service_role;

do $$
declare routine record;
begin
  for routine in select p.oid::regprocedure as signature from pg_proc p
    join pg_namespace n on n.oid = p.pronamespace where n.nspname = 'public'
    and p.proname in ('touch_updated_at','reserve_document','change_document','queue_sample',
      'claim_ingestion','finish_ingestion','cleanup_documents','reserve_call','claim_call',
      'search_call_chunks')
  loop
    execute format('revoke all on function %s from public, anon, authenticated', routine.signature);
    execute format('grant execute on function %s to service_role', routine.signature);
  end loop;
end $$;
