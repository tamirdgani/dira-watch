-- Shared marks (favourites, hidden, notes) for the dira-watch dashboard.
-- Paste into Supabase -> SQL Editor -> Run. Safe to run again.
-- The site is public, so the anon key is public too. Rows are reachable only with a household code,
-- sent by the browser in the "x-household" header. Codes live in dw_households, which the API cannot read.

create table if not exists public.dw_households (code text primary key check (length(code) >= 24));
alter table public.dw_households enable row level security;   -- no policies: not readable through the API

create table if not exists public.dw_marks (
  household  text not null references public.dw_households(code) on delete cascade,
  kind       text not null check (kind in ('fav','hidden','notes')),
  ad_id      text not null,
  value      text,
  deleted    boolean not null default false,
  updated_at timestamptz not null default now(),
  primary key (household, kind, ad_id)
);
create index if not exists dw_marks_since on public.dw_marks (household, updated_at);
alter table public.dw_marks enable row level security;

-- the caller's household, only if the code they sent is a real one
create or replace function public.dw_household() returns text
language sql stable security definer set search_path = public as $$
  select code from public.dw_households
  where code = coalesce(current_setting('request.headers', true)::json ->> 'x-household', '')
$$;
revoke all on function public.dw_household() from public;
grant execute on function public.dw_household() to anon, authenticated;

drop policy if exists dw_marks_rw on public.dw_marks;
create policy dw_marks_rw on public.dw_marks for all to anon
  using (household = public.dw_household())
  with check (household = public.dw_household());
grant select, insert, update on public.dw_marks to anon;

-- every write gets the server's clock, so devices with a wrong clock still sync in order
create or replace function public.dw_touch() returns trigger language plpgsql as $$
begin new.updated_at := now(); return new; end $$;
drop trigger if exists dw_marks_touch on public.dw_marks;
create trigger dw_marks_touch before insert or update on public.dw_marks
  for each row execute function public.dw_touch();

-- your household code (setup.local.sql has the real line; it is not committed)
-- insert into public.dw_households values ('<code>') on conflict do nothing;
