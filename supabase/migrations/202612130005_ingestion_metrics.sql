create function public.ingestion_metrics()
returns jsonb language sql stable security invoker set search_path = public, pg_temp as $$
  select jsonb_build_object(
    'pending_purge', count(*) filter (where status = 'deleting'),
    'waiting', count(*) filter (where status = 'queued'),
    'oldest_seconds', coalesce(extract(epoch from now() -
      min(updated_at) filter (where status = 'queued'))::integer, 0)
  ) from documents where status in ('deleting', 'queued')
$$;
revoke all on function public.ingestion_metrics() from public, anon, authenticated;
grant execute on function public.ingestion_metrics() to service_role;
notify pgrst, 'reload schema';
