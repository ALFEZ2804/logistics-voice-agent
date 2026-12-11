-- Sube la cuota de la demo publica: 3/hora por IP y 30/dia en total resultaban
-- insuficientes incluso para probar el servicio (una IP compartida agota la cuota
-- en minutos). Nuevo nivel: 12/hora por IP (el mismo que la biblioteca privada)
-- y 100/dia en total como cortocircuito anti-abuso. Solo cambian los limites;
-- el cuerpo de reserve_call es identico al de 202612090002_document_operations.sql.
create or replace function public.reserve_call(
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
    hourly_limit := 12;
    hour_scope := 'sample:' || p_scope;
    perform pg_advisory_xact_lock(hashtextextended('public:total', 2));
    if (select count from call_quota_windows where scope = 'sample:total'
        and window_start = day_start) >= 100 then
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
