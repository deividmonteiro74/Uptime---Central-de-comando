-- Atualização de 03/12: a central mostra a versão do agente e avisa quando ele se atualiza
-- (ou quando a atualização automática encontra um problema). Pode rodar mais de uma vez.
alter table public.agent_keys add column if not exists agent_version text;
alter table public.agent_keys add column if not exists agent_started_at timestamptz;
alter table public.agent_keys add column if not exists update_msg text;
alter table public.agent_keys add column if not exists update_checked_at timestamptz;
