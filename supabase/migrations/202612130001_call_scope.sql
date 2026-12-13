-- Un cambio de selección invalida la conversación completa, incluida su memoria.
create function public.active_call_scope(p_id uuid, p_room text)
returns jsonb language sql stable security invoker set search_path = public, pg_temp as $$
  select jsonb_build_object(
    'private', s.source = 'library',
    'remaining', extract(epoch from (least(s.expires_at, min(d.expires_at)) - now())),
    'titles', jsonb_agg(d.title order by d.created_at desc, d.id)
  )
  from call_sessions s join documents d on d.id = any(s.document_ids)
  where s.id = p_id and s.room_name = p_room and s.claimed_at is not null
    and s.expires_at > now() and d.status = 'ready'
    and ((s.source = 'sample' and d.sample_key is not null)
      or (s.source = 'library' and s.owner_id = d.owner_id and d.expires_at > now()))
  group by s.id having count(*) = cardinality(s.document_ids)
$$;
revoke all on function public.active_call_scope(uuid,text) from public, anon, authenticated;
grant execute on function public.active_call_scope(uuid,text) to service_role;

create function public.revoke_document_calls() returns trigger
language plpgsql security invoker set search_path = public, pg_temp as $$
begin
  delete from call_sessions where old.id = any(document_ids);
  return new;
end $$;
create trigger revoke_document_calls after update of status on public.documents
  for each row when (new.status = 'deleting' and old.status <> 'deleting')
  execute function public.revoke_document_calls();

create or replace function public.claim_call(p_id uuid, p_room text)
returns table(identity text, mode study_mode, language text)
language sql security invoker set search_path = public, pg_temp as $$
  update call_sessions s set claimed_at = now(), expires_at = least(
    now() + interval '240 seconds',
    (select min(d.expires_at) from documents d where d.id = any(s.document_ids))
  )
  where s.id = p_id and s.room_name = p_room and s.claim_by > now() and s.claimed_at is null
    and cardinality(s.document_ids) = (
      select count(*) from documents d where d.id = any(s.document_ids) and d.status = 'ready'
        and ((s.source = 'sample' and d.sample_key is not null)
          or (s.source = 'library' and d.owner_id = s.owner_id and d.expires_at > now())))
  returning s.identity, s.mode, s.language
$$;
