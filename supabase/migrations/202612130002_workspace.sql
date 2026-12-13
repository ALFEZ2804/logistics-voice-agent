create table public.workspace_limits (
  singleton boolean primary key default true check (singleton),
  retention_days integer not null default 30 check (retention_days between 1 and 365),
  uploads_daily integer not null default 100 check (uploads_daily >= 0),
  calls_daily integer not null default 100 check (calls_daily >= 0)
);
insert into public.workspace_limits default values;
create table public.closed_workspaces (
  owner_id uuid primary key references auth.users(id) on delete cascade
);
alter table public.workspace_limits enable row level security;
alter table public.closed_workspaces enable row level security;
revoke all on public.workspace_limits, public.closed_workspaces from public, anon, authenticated;
grant select on public.workspace_limits to service_role;
grant select, insert on public.closed_workspaces to service_role;

create function public.close_workspace(p_owner uuid)
returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
begin
  perform pg_advisory_xact_lock(hashtextextended(p_owner::text, 0));
  insert into closed_workspaces values (p_owner) on conflict do nothing;
  delete from call_sessions where owner_id = p_owner;
  update documents set status = 'deleting' where owner_id = p_owner and status <> 'deleting';
  delete from pages where document_id in (select id from documents where owner_id = p_owner);
  return '{"status":"deleting"}';
end $$;

create function public.workspace_retention() returns trigger
language plpgsql security invoker set search_path = public, pg_temp as $$
begin
  new.expires_at := now() + make_interval(days => (select retention_days from workspace_limits));
  return new;
end $$;
create trigger set_workspace_retention before update on public.documents
  for each row when (old.status = 'awaiting_upload' and new.status = 'queued')
  execute function public.workspace_retention();

-- Serializar las altas con el cierre del mismo propietario. El contador diario
-- solo aumenta si la reserva original tuvo éxito.
alter function public.reserve_document(uuid,uuid,text,bigint) rename to reserve_document_core;
alter function public.reserve_call(uuid,uuid,call_source,uuid[],study_mode,text,text,text,text,text[])
  rename to reserve_call_core;

create function public.reserve_document(p_id uuid, p_owner uuid, p_title text, p_size bigint)
returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare
  start_day timestamptz := date_trunc('day',now(),'UTC');
  result jsonb;
begin
  perform pg_advisory_xact_lock(hashtextextended(p_owner::text, 0));
  if exists(select from closed_workspaces where owner_id = p_owner) then
    return '{"error":"unauthorized"}';
  end if;
  if exists(select from documents where id = p_id) then
    return reserve_document_core(p_id,p_owner,p_title,p_size);
  end if;
  perform pg_advisory_xact_lock(hashtextextended('private:uploads', 2));
  if coalesce((select count from call_quota_windows where scope='private:uploads'
      and window_start=start_day),0) >= (select uploads_daily from workspace_limits) then
    return jsonb_build_object('error','rate_limited','retry_after',
      ceil(extract(epoch from start_day + interval '24 hours' - now()))::integer);
  end if;
  result := reserve_document_core(p_id,p_owner,p_title,p_size);
  if not (result ? 'error') then
    insert into call_quota_windows values('private:uploads',start_day,1)
      on conflict (scope,window_start) do update set count=call_quota_windows.count+1;
  end if;
  return result;
end $$;

create function public.reserve_call(
  p_id uuid, p_owner uuid, p_source call_source, p_ids uuid[], p_mode study_mode,
  p_language text, p_room text, p_identity text, p_scope text, p_sample_keys text[]
)
returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
declare
  start_day timestamptz := date_trunc('day',now(),'UTC');
  result jsonb;
begin
  if p_source = 'library' then
    perform pg_advisory_xact_lock(hashtextextended(p_owner::text, 0));
    if exists(select from closed_workspaces where owner_id = p_owner) then
      return '{"error":"unauthorized"}';
    end if;
    perform pg_advisory_xact_lock(hashtextextended('private:calls', 2));
    if coalesce((select count from call_quota_windows where scope='private:calls'
        and window_start=start_day),0) >= (select calls_daily from workspace_limits) then
      return jsonb_build_object('error','rate_limited','retry_after',
        ceil(extract(epoch from start_day + interval '24 hours' - now()))::integer);
    end if;
  end if;
  result := reserve_call_core(p_id,p_owner,p_source,p_ids,p_mode,p_language,p_room,
                              p_identity,p_scope,p_sample_keys);
  if p_source = 'library' and not (result ? 'error') then
    insert into call_quota_windows values('private:calls',start_day,1)
      on conflict (scope,window_start) do update set count=call_quota_windows.count+1;
  end if;
  return result;
end $$;
revoke all on function public.close_workspace(uuid), public.reserve_document(uuid,uuid,text,bigint),
  public.reserve_call(uuid,uuid,call_source,uuid[],study_mode,text,text,text,text,text[])
  from public, anon, authenticated;
grant execute on function public.close_workspace(uuid), public.reserve_document(uuid,uuid,text,bigint),
  public.reserve_call(uuid,uuid,call_source,uuid[],study_mode,text,text,text,text,text[])
  to service_role;
