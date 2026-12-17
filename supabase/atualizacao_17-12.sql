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
