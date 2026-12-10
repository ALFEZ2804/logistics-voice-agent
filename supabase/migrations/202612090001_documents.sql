create extension if not exists vector with schema extensions;

create type public.document_status as enum ('awaiting_upload', 'queued', 'processing', 'ready', 'failed', 'deleting');
create type public.call_source as enum ('sample', 'library');
create type public.study_mode as enum ('ask', 'tutor', 'exam');

create table public.documents (
  id uuid primary key,
  owner_id uuid references auth.users(id) on delete restrict,
  sample_key text unique,
  title text not null check (char_length(title) between 1 and 120),
  storage_path text not null unique,
  size_bytes bigint check (size_bytes is null or size_bytes between 1 and 10485760),
  upload_token_valid_until timestamptz,
  status public.document_status not null default 'awaiting_upload',
  error_code text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  expires_at timestamptz,
  constraint documents_one_owner check ((owner_id is null) <> (sample_key is null))
);

create table public.pages (
  id uuid primary key default gen_random_uuid(),
  document_id uuid not null references public.documents(id) on delete cascade,
  page_number integer not null check (page_number >= 1),
  unique (document_id, page_number)
);

create table public.chunks (
  id uuid primary key default gen_random_uuid(),
  page_id uuid not null references public.pages(id) on delete cascade,
  ordinal integer not null check (ordinal >= 1),
  content text not null,
  embedding extensions.vector(1536) not null,
  fts tsvector generated always as (to_tsvector('simple', content)) stored,
  unique (page_id, ordinal)
);

create table public.ingestion_runs (
  document_id uuid primary key references public.documents(id) on delete cascade,
  attempts integer not null default 0,
  next_attempt_at timestamptz not null default now(),
  lease_id uuid,
  lease_until timestamptz,
  started_at timestamptz,
  finished_at timestamptz
);

create table public.call_sessions (
  id uuid primary key,
  room_name text not null unique,
  identity text not null unique,
  source public.call_source not null,
  owner_id uuid references auth.users(id) on delete cascade,
  mode public.study_mode not null,
  language text not null check (language in ('es', 'en')),
  document_ids uuid[] not null,
  created_at timestamptz not null default now(),
  claim_by timestamptz not null,
  claimed_at timestamptz,
  expires_at timestamptz
);

create table public.call_quota_windows (
  scope text not null,
  window_start timestamptz not null,
  count integer not null default 0 check (count >= 0),
  primary key (scope, window_start)
);

create index chunks_fts_idx on public.chunks using gin (fts);
create index pages_document_id_idx on public.pages(document_id);
create index chunks_page_id_idx on public.chunks(page_id);
create index documents_owner_idx on public.documents(owner_id, created_at desc);
create index documents_sample_idx on public.documents(sample_key) where sample_key is not null;

alter table public.documents enable row level security;
alter table public.pages enable row level security;
alter table public.chunks enable row level security;
alter table public.ingestion_runs enable row level security;
alter table public.call_sessions enable row level security;
alter table public.call_quota_windows enable row level security;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('voice-documents', 'voice-documents', false, 10485760, array['application/pdf'])
on conflict (id) do update set public = false, file_size_limit = 10485760, allowed_mime_types = excluded.allowed_mime_types;

create or replace function public.touch_updated_at() returns trigger
language plpgsql set search_path = public as $$
begin new.updated_at = now(); return new; end; $$;

create trigger documents_touch_updated_at before update on public.documents
for each row execute function public.touch_updated_at();
