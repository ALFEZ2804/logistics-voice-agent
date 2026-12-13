create or replace function public.close_workspace(p_owner uuid)
returns jsonb language plpgsql security invoker set search_path = public, pg_temp as $$
begin
  perform pg_advisory_xact_lock(hashtextextended(p_owner::text, 0));
  insert into closed_workspaces values (p_owner) on conflict do nothing;
  -- Mismo orden de bloqueo que el borrado individual y su trigger.
  perform id from documents where owner_id = p_owner order by id for update;
  update documents set status = 'deleting' where owner_id = p_owner and status <> 'deleting';
  delete from call_sessions where owner_id = p_owner;
  delete from pages where document_id in (select id from documents where owner_id = p_owner);
  return '{"status":"deleting"}';
end $$;

create function public.selected_matches(
  p_id uuid, p_room text, p_positions integer[], p_query text, p_page integer default null
)
returns table(id uuid, document_id uuid, title text, page integer, text text, sample_key text)
language sql stable security invoker set search_path = public, pg_temp as $$
  with selected as (
    select d.id, row_number() over(order by d.created_at desc, d.id) as pos
    from call_sessions s join documents d on d.id = any(s.document_ids)
    where s.id=p_id and s.room_name=p_room and active_call_scope(p_id,p_room) is not null
  )
  select hit.* from selected d cross join lateral (
    select * from call_document_matches(p_id,p_room,d.id,p_query,p_page)
    limit case when cardinality(p_positions)>1 then 2 else 5 end
  ) hit where d.pos=any(p_positions)
  order by d.pos, hit.page
$$;
revoke all on function public.selected_matches(uuid,text,integer[],text,integer)
  from public, anon, authenticated;
grant execute on function public.selected_matches(uuid,text,integer[],text,integer) to service_role;
notify pgrst, 'reload schema';
