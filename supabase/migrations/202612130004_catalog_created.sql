-- Misma referencia ordinal que la biblioteca y active_call_scope.
create or replace function public.call_document_catalog(p_id uuid, p_room text)
returns table(id uuid, document_id uuid, title text, page integer, text text, sample_key text)
language sql stable security invoker
set search_path = public, pg_temp as $$
  with authorized as materialized (
    select d.id, d.title, d.sample_key, d.created_at
    from call_sessions s join documents d on d.id = any(s.document_ids)
    where s.id = p_id and s.room_name = p_room
      and s.claimed_at is not null and s.expires_at > now() and d.status = 'ready'
      and ((s.source = 'sample' and d.sample_key is not null)
        or (s.source = 'library' and d.owner_id = s.owner_id and d.expires_at > now()))
  ), sampled as (
    select first_chunk.id, d.id as document_id, d.title, d.created_at, p.page_number,
      left(first_chunk.content, 900) as excerpt, d.sample_key,
      row_number() over (partition by d.id order by p.page_number) as position,
      count(*) over (partition by d.id) as total
    from authorized d join pages p on p.document_id = d.id
    join lateral (
      select c.id, c.content from chunks c where c.page_id = p.id
      order by c.ordinal limit 1
    ) first_chunk on true
  )
  select s.id, s.document_id, s.title, s.page_number, s.excerpt, s.sample_key
  from sampled s
  where s.position in (1, (s.total + 1) / 2, s.total)
  order by s.created_at desc, s.document_id, s.page_number
$$;

revoke all on function public.call_document_catalog(uuid, text) from public, anon, authenticated;
grant execute on function public.call_document_catalog(uuid, text) to service_role;
