-- Búsqueda limitada al PDF ya autorizado para una llamada.
create function public.call_document_matches(
  p_id uuid, p_room text, p_document uuid, p_query text, p_page integer default null
)
returns table(id uuid, document_id uuid, title text, page integer, text text, sample_key text)
language sql stable security invoker
set search_path = public, extensions, pg_temp as $$
  with authorized as materialized (
    select d.id, d.title, d.sample_key
    from call_sessions s join documents d on d.id = any(s.document_ids)
    where s.id = p_id and s.room_name = p_room
      and s.claimed_at is not null and s.expires_at > now()
      and d.id = p_document and d.status = 'ready'
      and ((s.source = 'sample' and d.sample_key is not null)
        or (s.source = 'library' and d.owner_id = s.owner_id and d.expires_at > now()))
  ), terms as (
    select plainto_tsquery('simple', p_query) as full_query,
      (select to_tsquery('simple', string_agg(quote_literal(term), ' | '))
       from unnest(tsvector_to_array(to_tsvector('simple', p_query))) term
       where length(term) > 2 and term not in (
         'and','the','what','when','how','for','from','which','about','does',
         'los','las','del','por','para','una','que','con','dime','archivo','documento'
       )) as partial_query
  )
  select c.id, d.id, d.title, p.page_number, c.content, d.sample_key
  from authorized d join pages p on p.document_id = d.id
    join chunks c on c.page_id = p.id cross join terms t
  where (p_page is not null and p.page_number = p_page)
     or (p_page is null and (
       c.fts @@ t.full_query or c.fts @@ t.partial_query
     ))
  order by case when p_page is null then
    ts_rank_cd(c.fts, t.full_query) + coalesce(ts_rank_cd(c.fts, t.partial_query), 0)
    else 0 end desc, p.page_number, c.ordinal
  limit 5
$$;

revoke all on function public.call_document_matches(uuid, text, uuid, text, integer)
  from public, anon, authenticated;
grant execute on function public.call_document_matches(uuid, text, uuid, text, integer)
  to service_role;
