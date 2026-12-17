-- Uptime - Central de Controle · esquema do Supabase (v6)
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

-- Tipos aceitos: vnc (foto da tela), pc (só IP; prévia da página, se houver), tv
alter table public.devices drop constraint if exists devices_kind_check;
alter table public.devices add constraint devices_kind_check check (kind in ('vnc','pc','tv'));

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
-- click / type / key = controle remoto do computador com VNC (só administradores)
alter table public.commands add column if not exists payload jsonb;
alter table public.commands drop constraint if exists commands_action_check;
alter table public.commands add constraint commands_action_check
  check (action in ('screenshot','check','open_tv','click','type','key'));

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
create policy commands_insert on public.commands for insert to authenticated
  with check (created_by = auth.uid()
              and (action in ('screenshot','check','open_tv') or public.is_admin()));  -- controlar: só admin

-- ============ Permissões da API (exigidas em projetos novos do Supabase) ============
-- quem pode ver ou mudar o quê continua definido pelas regras do schema.sql.

grant usage on schema public to authenticated, service_role;

-- usuários logados (o site)
grant select, update                 on table public.profiles to authenticated;
grant select, insert, update, delete on table public.devices  to authenticated;
grant select, insert                 on table public.commands to authenticated;
grant execute on function public.is_admin() to authenticated;

-- o agente (Secret key)
grant all on table public.profiles, public.devices, public.commands to service_role;
grant execute on function public.is_admin() to service_role;

-- visitantes sem login (anon) não recebem nada de propósito.

-- ============ Senhas pela central (trancadas só para o agente) ============
-- O navegador tranca a senha com a chave pública do agente; só o agente (no PC da empresa) abre.
-- O agente guarda no cofre local e apaga a linha da caixa de entrada na hora.
alter table public.devices add column if not exists has_vnc boolean not null default false;
alter table public.devices add column if not exists has_login boolean not null default false;

create table if not exists public.agent_keys (
  id int primary key default 1 check (id = 1),
  public_key text,
  default_login_at timestamptz,
  updated_at timestamptz default now()
);
create table if not exists public.secret_inbox (
  id uuid primary key default gen_random_uuid(),
  device_id uuid references public.devices(id) on delete cascade,  -- vazio = login padrão
  kind text not null check (kind in ('vnc','plataforma')),
  ciphertext text,                                                  -- vazio = apagar
  created_by uuid default auth.uid(),
  created_at timestamptz default now()
);
alter table public.agent_keys   enable row level security;
alter table public.secret_inbox enable row level security;
drop policy if exists agent_keys_read on public.agent_keys;
create policy agent_keys_read on public.agent_keys for select to authenticated using (true);
drop policy if exists secret_inbox_insert on public.secret_inbox;
create policy secret_inbox_insert on public.secret_inbox for insert to authenticated
  with check (created_by = auth.uid() and public.is_admin());   -- ninguém lê pela central; só admin escreve
grant select on table public.agent_keys to authenticated;
grant insert on table public.secret_inbox to authenticated;
grant all on table public.agent_keys, public.secret_inbox to service_role;

-- ============ Modo ao vivo ============
-- Enquanto alguém olha um computador com VNC, a central renova este aviso; o agente captura a cada 3 s.
create table if not exists public.live_watch (
  device_id uuid primary key references public.devices(id) on delete cascade,
  until timestamptz not null,
  by_user uuid default auth.uid()
);
alter table public.live_watch enable row level security;
drop policy if exists live_watch_all on public.live_watch;
create policy live_watch_all on public.live_watch for all to authenticated using (true) with check (true);
grant select, insert, update, delete on table public.live_watch to authenticated;
grant all on table public.live_watch to service_role;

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



-- ============ Painéis: TV, monitores e tela de referência ============
alter table public.devices add column if not exists tv_address text;          -- IP da TV ligada neste computador
alter table public.devices add column if not exists tv_brand   text;          -- samsung | lg | (vazio = outra)
alter table public.devices add column if not exists tv_mac     text;          -- aprendido sozinho pelo agente (para ligar a TV)
alter table public.devices add column if not exists tv_status  text;          -- on | standby | off
alter table public.devices add column if not exists monitors   smallint not null default 1;
alter table public.devices add column if not exists ref_hash   text;          -- miniatura da "tela certa", em cinza
alter table public.devices add column if not exists screen_ok  boolean;       -- null = sem tela de referência

-- ============ Comandos novos ============
-- tv_on / tv_off = ligar e desligar a TV · set_ref / clear_ref = tela de referência
alter table public.commands drop constraint if exists commands_action_check;
alter table public.commands add constraint commands_action_check
  check (action in ('screenshot','check','open_tv','click','type','key','tv_on','tv_off','set_ref','clear_ref'));
drop policy if exists commands_insert on public.commands;
create policy commands_insert on public.commands for insert to authenticated
  with check (created_by = auth.uid()
              and (action in ('screenshot','check','open_tv') or public.is_admin()));

-- ============ Histórico de cada painel ============
create table if not exists public.device_events (
  id bigint generated always as identity primary key,
  device_id uuid not null references public.devices(id) on delete cascade,
  at timestamptz not null default now(),
  kind text not null,      -- pc_on, pc_off, tv_on, tv_off, tv_standby, screen_odd, screen_ok, screen_change, error, action
  detail text
);
create index if not exists device_events_device_at on public.device_events (device_id, at desc);
alter table public.device_events enable row level security;
drop policy if exists device_events_read on public.device_events;
create policy device_events_read on public.device_events for select to authenticated using (true);
grant select on table public.device_events to authenticated;
grant all on table public.device_events to service_role;
-- Só o agente escreve no histórico (a chave secreta dele ignora o RLS).

do $$
begin
  if not exists (select 1 from pg_publication_tables
                 where pubname = 'supabase_realtime' and schemaname = 'public' and tablename = 'device_events') then
    alter publication supabase_realtime add table public.device_events;
  end if;
end $$;

-- ============ Controle em tempo real ============
-- Com a janela Controlar aberta, a central marca "fast" e o agente manda a tela pelo Realtime,
-- várias vezes por segundo, sem passar pelo Storage.
alter table public.live_watch add column if not exists fast boolean not null default false;

-- Só administradores recebem as telas do canal "tela:<id do painel>".
drop policy if exists tela_ao_vivo_admin on realtime.messages;
create policy tela_ao_vivo_admin on realtime.messages for select to authenticated
  using (realtime.topic() like 'tela:%' and realtime.messages.extension = 'broadcast' and public.is_admin());

-- ============ Horário automático das TVs ============
-- Uma linha só (id = 1). Dias no padrão ISO: 1 = segunda ... 7 = domingo.
create table if not exists public.settings (
  id int primary key default 1 check (id = 1),
  tv_auto boolean not null default false,
  tv_on_at text default '07:00',
  tv_off_at text default '19:00',
  tv_days text default '1,2,3,4,5',
  updated_at timestamptz default now()
);
alter table public.settings enable row level security;
drop policy if exists settings_read on public.settings;
create policy settings_read on public.settings for select to authenticated using (true);
drop policy if exists settings_write on public.settings;
create policy settings_write on public.settings for all to authenticated using (public.is_admin()) with check (public.is_admin());
grant select, insert, update on table public.settings to authenticated;
grant all on table public.settings to service_role;
insert into public.settings (id) values (1) on conflict (id) do nothing;

-- ============ Correção automática e segunda TV ============
alter table public.devices add column if not exists auto_fix   boolean not null default false; -- F5 / reabrir a página sozinho
alter table public.devices add column if not exists tv2_address text;
alter table public.devices add column if not exists tv2_brand   text;
alter table public.devices add column if not exists tv2_mac     text;
alter table public.devices add column if not exists tv2_status  text;
-- Atualização de 03/12: a central mostra a versão do agente e avisa quando ele se atualiza
-- (ou quando a atualização automática encontra um problema). Pode rodar mais de uma vez.
alter table public.agent_keys add column if not exists agent_version text;
alter table public.agent_keys add column if not exists agent_started_at timestamptz;
alter table public.agent_keys add column if not exists update_msg text;
alter table public.agent_keys add column if not exists update_checked_at timestamptz;
-- Atualização de 04/12: mural ao vivo. As miniaturas chegam pelo canal "mural" do Realtime assim que a
-- tela de cada painel muda. Qualquer usuário logado na central recebe. Pode rodar mais de uma vez.
drop policy if exists mural_ao_vivo on realtime.messages;
create policy mural_ao_vivo on realtime.messages for select to authenticated
  using (realtime.topic() = 'mural' and realtime.messages.extension = 'broadcast');
-- Atualização de 11/12: VNC direto dentro da central. O agente grava aqui o endereço atual do túnel
-- (muda a cada vez que o túnel abre) e a central lê para abrir o VNC. Pode rodar mais de uma vez.
alter table public.agent_keys add column if not exists vnc_url text;
alter table public.agent_keys add column if not exists vnc_url_at timestamptz;
-- Atualização de 11/12 (2): dias com horário diferente no horário automático das TVs
-- (feriados, eventos, sábado de plantão). Lista de {data, folga, on, off, nome}. Pode rodar mais de uma vez.
alter table public.settings add column if not exists tv_excecoes jsonb not null default '[]'::jsonb;

-- ============ atualizacao 17/12 ============
-- Uptime · atualização de 17/12: perfil Técnico e criação de usuários pela central.
-- Rode uma vez no Supabase (SQL Editor › New query › cole tudo › Run). Pode rodar de novo sem problema.

-- 1) Três perfis: admin (tudo), tecnico (controla VNC e liga/desliga TVs) e operator (só acompanha).
alter table public.profiles drop constraint if exists profiles_role_check;
alter table public.profiles add constraint profiles_role_check check (role in ('admin','tecnico','operator'));

create or replace function public.pode_controlar() returns boolean
language sql stable security definer set search_path = public as $$
  select exists (select 1 from public.profiles where id = auth.uid() and role in ('admin','tecnico'))
$$;
grant execute on function public.pode_controlar() to authenticated, service_role;

-- 2) Comandos: Operador só pede atualizar/verificar/abrir na TV; Técnico também controla o computador e
--    liga/desliga TVs; tela de referência continua só com Administrador.
drop policy if exists commands_insert on public.commands;
create policy commands_insert on public.commands for insert to authenticated
  with check (created_by = auth.uid()
              and (action in ('screenshot','check','open_tv')
                   or (action in ('click','type','key','tv_on','tv_off') and public.pode_controlar())
                   or public.is_admin()));

-- 3) Tela em tempo real do Controlar (canais "tela:<painel>"): Administrador e Técnico.
drop policy if exists tela_ao_vivo_admin on realtime.messages;
create policy tela_ao_vivo_admin on realtime.messages for select to authenticated
  using (realtime.topic() like 'tela:%' and realtime.messages.extension = 'broadcast' and public.pode_controlar());

-- 4) Pedidos de usuário novo: o Administrador manda e-mail, perfil e a senha provisória trancada com a chave do
--    agente; o agente cria a conta no Supabase, anota o resultado e apaga a senha.
create table if not exists public.user_requests (
  id uuid primary key default gen_random_uuid(),
  email text not null,
  role text not null check (role in ('admin','tecnico','operator')),
  ciphertext text,
  status text not null default 'pendente' check (status in ('pendente','feito','erro')),
  message text,
  created_by uuid default auth.uid(),
  created_at timestamptz default now()
);
alter table public.user_requests enable row level security;
drop policy if exists user_requests_insert on public.user_requests;
create policy user_requests_insert on public.user_requests for insert to authenticated
  with check (created_by = auth.uid() and public.is_admin());
drop policy if exists user_requests_read on public.user_requests;
create policy user_requests_read on public.user_requests for select to authenticated
  using (created_by = auth.uid() and public.is_admin());
grant select, insert on table public.user_requests to authenticated;
grant all on table public.user_requests to service_role;
