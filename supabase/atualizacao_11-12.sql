-- Atualização de 11/12: VNC direto dentro da central. O agente grava aqui o endereço atual do túnel
-- (muda a cada vez que o túnel abre) e a central lê para abrir o VNC. Pode rodar mais de uma vez.
alter table public.agent_keys add column if not exists vnc_url text;
alter table public.agent_keys add column if not exists vnc_url_at timestamptz;
