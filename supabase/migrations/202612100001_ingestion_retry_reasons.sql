-- Keep retry behavior for distinct transient ingestion errors.
create or replace function public.change_document(p_id uuid, p_owner uuid, p_action text, p_size bigint)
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
    if d.status <> 'failed' or d.error_code not in ('ingestion_unavailable', 'processing_timeout', 'provider_unavailable') then
      return '{"error":"retry_unavailable"}';
    end if;
    update documents set status = 'queued', error_code = null where id = d.id returning * into d;
    update ingestion_runs set attempts = 0, next_attempt_at = now(), lease_id = null,
      lease_until = null, started_at = null, finished_at = null where document_id = d.id;
  end if;
  return jsonb_build_object('id', d.id, 'status', d.status);
end $$;

create or replace function public.queue_sample(p_id uuid, p_key text, p_title text, p_hash text, p_size bigint)
returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare d documents;
begin
  perform pg_advisory_xact_lock(hashtextextended(p_key, 41));
  insert into documents(id, sample_key, title, storage_path, sample_sha256, size_bytes, status)
  values(p_id, p_key, p_title, 'samples/logistica-v1/' || p_key, p_hash, p_size, 'queued')
  on conflict (sample_key) do nothing;
  select * into d from documents where sample_key = p_key for update;
  if d.sample_sha256 is distinct from p_hash then return '{"error":"sample_has_changed"}'; end if;
  if d.status = 'failed' and d.error_code in ('ingestion_unavailable', 'processing_timeout', 'provider_unavailable') then
    update documents set status = 'queued', error_code = null where id = d.id returning * into d;
    delete from ingestion_runs where document_id = d.id;
  end if;
  if d.status = 'queued' then
    insert into ingestion_runs(document_id) values(d.id) on conflict do nothing;
  end if;
  return jsonb_build_object('id', d.id, 'status', d.status);
end $$;

create or replace function public.finish_ingestion(p_id uuid, p_lease uuid, p_pages jsonb, p_error text)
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
  elsif p_error in ('ingestion_unavailable', 'processing_timeout', 'provider_unavailable') and r.attempts < 3 then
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
