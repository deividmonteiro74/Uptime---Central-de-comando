-- Uptime - Central de Controle · esquema do Supabase (v3)
-- Cole tudo no SQL Editor do Supabase e clique em Run.
-- Pode rodar de novo por cima da versão anterior: só acrescenta o que falta e não apaga dados.

-- ============ Perfis (administrador / operador) ============
create table if not exists public.profiles (
  id uuid primary key references auth.users(id) on delete cascade,
  email text,
  role text not null default 'operator' check (role in ('admin','operator')),
  created_at timestamptz default now()
);

create or replace function public.is_admin() returns boolean
language sql security definer set search_path = public stable as $$
  select exists (select 1 from public.profiles where id = auth.uid() and role = 'admin')
$$;

-- O primeiro usuário criado vira administrador; os demais, operadores.
create or replace function public.handle_new_user() returns trigger
language plpgsql security definer set search_path = public as $$
begin
  insert into public.profiles (id, email, role)
  values (new.id, new.email,
          case when exists (select 1 from public.profiles) then 'operator' else 'admin' end)
  on conflict (id) do nothing;
  return new;
end $$;

drop trigger if exists on_auth_user_created on auth.users;
create trigger on_auth_user_created after insert on auth.users
  for each row execute function public.handle_new_user();

-- Usuários que já existiam antes do gatilho ganham perfil (o mais antigo vira admin se não houver nenhum).
insert into public.profiles (id, email, role)
select u.id, u.email,
       case when not exists (select 1 from public.profiles where role = 'admin')
             and u.id = (select id from auth.users order by created_at limit 1)
            then 'admin' else 'operator' end
from auth.users u
where not exists (select 1 from public.profiles p where p.id = u.id);

-- ============ Equipamentos ============
create table if not exists public.devices (
  id uuid primary key default gen_random_uuid(),
  name text not null,
  kind text not null check (kind in ('vnc','tv')),
  address text default '',
  port int,
  monitor_name text default '',
  enabled boolean not null default true,
  status text not null default 'unknown',
  last_seen timestamptz,
  shot_at timestamptz,
  created_at timestamptz default now()
);

-- Novos campos da v3 (TVs)
alter table public.devices add column if not exists brand text;                         -- 'samsung' | 'lg'
alter table public.devices add column if not exists monitor_url text default '';        -- página que a TV deve mostrar
alter table public.devices add column if not exists auto_open boolean not null default false; -- abrir sozinho quando a TV ligar

alter table public.devices drop constraint if exists devices_brand_check;
alter table public.devices add constraint devices_brand_check check (brand is null or brand in ('samsung','lg'));

-- ============ Comandos enviados ao agente ============
create table if not exists public.commands (
  id uuid primary key default gen_random_uuid(),
  device_id uuid not null references public.devices(id) on delete cascade,
  action text not null,
  status text not null default 'pending' check (status in ('pending','done','error')),
  result text,
  created_by uuid default auth.uid(),
  created_at timestamptz default now()
);

-- screenshot = atualizar tela (VNC) ou prévia (TV) · check = testar conexão · open_tv = abrir o monitoramento na TV
alter table public.commands drop constraint if exists commands_action_check;
alter table public.commands add constraint commands_action_check check (action in ('screenshot','check','open_tv'));

create index if not exists commands_pending_idx on public.commands (status, created_at);

-- ============ Segurança (RLS) ============
alter table public.profiles enable row level security;
alter table public.devices  enable row level security;
alter table public.commands enable row level security;

drop policy if exists profiles_read   on public.profiles;
drop policy if exists profiles_update on public.profiles;
create policy profiles_read   on public.profiles for select to authenticated using (true);
create policy profiles_update on public.profiles for update to authenticated using (public.is_admin());

drop policy if exists devices_read   on public.devices;
drop policy if exists devices_insert on public.devices;
drop policy if exists devices_update on public.devices;
drop policy if exists devices_delete on public.devices;
create policy devices_read   on public.devices for select to authenticated using (true);
create policy devices_insert on public.devices for insert to authenticated with check (public.is_admin());
create policy devices_update on public.devices for update to authenticated using (public.is_admin());
create policy devices_delete on public.devices for delete to authenticated using (public.is_admin());

drop policy if exists commands_read   on public.commands;
drop policy if exists commands_insert on public.commands;
create policy commands_read   on public.commands for select to authenticated using (true);
create policy commands_insert on public.commands for insert to authenticated with check (created_by = auth.uid());

-- O agente usa a service_role key, que ignora o RLS.

-- ============ Capturas de tela (bucket privado; só usuários logados leem) ============
insert into storage.buckets (id, name, public) values ('screens', 'screens', false)
  on conflict (id) do nothing;
drop policy if exists screens_read on storage.objects;
create policy screens_read on storage.objects for select to authenticated
  using (bucket_id = 'screens');

-- ============ Atualização em tempo real dos cartões ============
do $$
begin
  if not exists (select 1 from pg_publication_tables
                 where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'devices') then
    alter publication supabase_realtime add table public.devices;
  end if;
end $$;
