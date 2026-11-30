# Uptime – Central de controle (v5)

Central para acompanhar os painéis de monitoramento (computadores VNC e Smart TVs) pelo PC ou pelo celular.

```
Navegador (Vercel / GitHub Pages)  ⇄  Supabase (login, banco, imagens)  ⇄  Agente (PC da empresa)  ⇄  VNC / TVs / plataforma
```

O agente fica no PC da empresa porque só ele enxerga os painéis na rede local. Ele só faz conexões de saída, então não precisa abrir porta no roteador nem usar VPN. As senhas ficam só nele, num cofre criptografado.

## O que tem nesta versão

| Recurso | Como funciona |
|---|---|
| Entrada animada | Cena 3D da rede da empresa: você, a nuvem, o agente e os painéis, com os dados circulando. Ao lado, a situação real da conexão com o servidor. Ao entrar, a câmera mergulha na rede e a sala acende. |
| Sala de painéis | O mural 3D ocupa a tela inteira e envolve quem olha. Arraste para ver os lados, clique numa tela para abrir o painel lateral com prévia, detalhes e ações; clique de novo para ampliar. Também há a visão em lista. |
| Registro da sessão | O painel lateral lista o que aconteceu desde que você entrou: painel que caiu, que voltou, comandos enviados e o resultado. |
| Login, perfis, cadastro, troca de senha | O primeiro usuário vira Administrador. Cadastro e troca de senha em janelas próprias. |
| Status em tempo real | O agente testa cada equipamento a cada 30 s. |
| Tela dos VNC | Captura a cada 60 s. Clique na imagem para ampliar. |
| **Login automático na plataforma** | O agente abre a página do monitoramento num navegador invisível (o Edge do Windows), percebe a tela de login, preenche usuário e senha sozinho e guarda a sessão. |
| **Prévia das TVs** | Print da página que cada TV deve mostrar, a cada 2 min. Aparece no cartão da TV. |
| **Abrir o monitoramento nas TVs** | Botão "Abrir na TV" (Samsung e LG), botão "Abrir monitoramento em todas as TVs" e a opção "Abrir sozinho quando a TV ligar". |
| **Cofre de senhas criptografado** | `cofre.dat`, protegido pelo próprio Windows. Gerenciado pelo `GERENCIAR_SENHAS.bat`. O antigo `credenciais.json` é importado e apagado sozinho. |
| Resposta dos comandos | Depois de clicar num botão, a central mostra o que o agente respondeu (ex.: "Página aberta no navegador da TV LG"). |

Não há limite de painéis: cadastre quantos tiver (7, 10 ou mais).

---

# Passo a passo

> **Já usa a v2?** Siga os passos 1 a 5 na ordem. Nada do que já está cadastrado é perdido.
> **Instalação do zero?** Siga também os itens marcados como *(só instalação nova)*.

## Passo 1 · Supabase (banco)

1. Entre em **supabase.com** e abra o seu projeto. *(Só instalação nova: clique em **New project**, dê um nome e uma senha ao banco e espere criar.)*
2. Menu da esquerda › **SQL Editor** › **New query**.
3. Abra o arquivo `supabase/schema.sql` no Bloco de Notas, copie **tudo**, cole no editor e clique em **Run**.
   - Pode rodar por cima da versão anterior: ele só acrescenta os campos novos das TVs e não apaga nada.
   - Deve aparecer **Success. No rows returned**.
4. *(Só instalação nova)* **Authentication › Users › Add user › Create new user**: crie o **seu** usuário primeiro, marque **Auto Confirm User**. Ele vira Administrador. Os próximos viram Operadores (você muda o perfil depois, pela central).
5. **Authentication › Sign In / Providers** (ou **Settings**): desligue **Allow new users to sign up**. Sem isso, qualquer pessoa com o endereço do projeto conseguiria criar uma conta sozinha. Os usuários passam a ser criados só por você, no item anterior.
6. **Project Settings › API** (ou **Data API / API Keys**): anote
   - **Project URL**
   - **anon public key** (vai na central)
   - **service_role key** (secreta, vai só no `.env` do agente)

## Passo 2 · GitHub (tela da central)

1. Abra o `index.html` desta pasta no Bloco de Notas.
2. Procure as linhas abaixo e troque pelos seus valores (os mesmos que você já usava na v2):
   ```js
   const SUPABASE_URL = "COLE_AQUI_A_URL_DO_PROJETO";
   const SUPABASE_ANON_KEY = "COLE_AQUI_A_ANON_KEY";
   ```
   Use a **anon key**. Nunca coloque a service_role aqui. Salve.
3. Entre no seu repositório em **github.com** › **Add file › Upload files**.
4. Arraste **o conteúdo desta pasta, vinda do ZIP** (`index.html`, `README.md`, `.gitignore`, pastas `agent` e `supabase`). Confirme a substituição dos arquivos antigos e clique em **Commit changes**.
   - Se o repositório ainda tiver o antigo `agent/credenciais.exemplo.json`, pode apagar (abra o arquivo › ícone da lixeira › Commit).

> ⚠️ **Nunca suba a pasta `agent` do PC da empresa.** Ela tem o `.env` (com a service_role), o `cofre.dat` e a sessão da plataforma. Pelo site do GitHub o `.gitignore` não protege: ele envia tudo o que você arrastar. Suba sempre a partir do ZIP.

5. **Vercel**: se o projeto já está ligado ao repositório, ela publica a nova versão sozinha em 1 minuto. *(Só instalação nova: vercel.com › **Add New › Project** › importe o repositório › **Deploy**. Depois, no Supabase, **Authentication › URL Configuration** › coloque o endereço da Vercel em **Site URL**.)*
6. Abra a central e aperte **Ctrl + F5** para carregar a versão nova.

## Passo 3 · PC da empresa (agente)

1. Feche a janela do agente que está rodando (se houver).
2. Na pasta `agent` do PC, **substitua** os arquivos pelos do ZIP (`agent.py`, `cofre.py`, `plataforma.py`, `tvs.py`, `requirements.txt`, `INICIAR_AGENTE.bat`, `GERENCIAR_SENHAS.bat`, `.env.example`).
   **Não apague** o seu `.env`. *(Só instalação nova: instale o Python 3.11 ou mais novo em python.org marcando **Add Python to PATH**; copie `.env.example` para `.env` e preencha `SUPABASE_URL` e `SUPABASE_SERVICE_KEY`.)*
3. *(Opcional)* Abra o `.env.example` e copie para o seu `.env` as linhas novas (`PREVIEW_INTERVAL`, `AUTO_OPEN_DELAY`, `PLATAFORMA_LOGIN_URL` etc.). Sem elas o agente usa os valores padrão.
4. Dê duplo clique em **`GERENCIAR_SENHAS.bat`**. Na primeira vez ele instala as bibliotecas (leva 1 a 2 minutos). No menu:
   - **Opção 5**: se existir o antigo `credenciais.json`, importa as senhas para o cofre e apaga o arquivo aberto (o agente também faz isso sozinho ao iniciar).
   - **Opção 2**: login da plataforma de monitoramento. Deixe o endereço vazio para valer para todas as páginas, ou informe o endereço (ex.: `monitor.suaempresa.com.br`) se tiver mais de uma plataforma.
   - **Opção 3**: senha VNC de cada computador, com o **mesmo nome** cadastrado na central.
   - **Opção 1**: confere o que está guardado (as senhas não aparecem).
5. Dê duplo clique em **`INICIAR_AGENTE.bat`**. Deve aparecer:
   ```
   Agente Uptime iniciado. Ctrl+C para parar.
   Cofre OK: 3 senha(s) VNC, 1 login(s) de plataforma.
   ```
6. Para iniciar junto com o Windows: `Win + R` › digite `shell:startup` › Enter › cole ali um **atalho** do `INICIAR_AGENTE.bat`.

> O cofre só abre **neste PC e neste usuário do Windows**. Se trocar de PC ou de usuário, rode o `GERENCIAR_SENHAS.bat` de novo e cadastre as senhas outra vez. O agente precisa rodar no mesmo usuário que criou o cofre.

## Passo 4 · Preparar as TVs (uma vez em cada TV)

**Em todas:**
- Ligue a TV na mesma rede do PC da empresa.
- Fixe o IP da TV no roteador (reserva de DHCP). Se o IP mudar, a central perde a TV.
- Abra a página do monitoramento uma vez no navegador da própria TV, faça login e marque "lembrar de mim". O agente não consegue digitar no navegador da TV. Se a plataforma tiver link de exibição sem login (modo quiosque ou link público de painel), prefira esse link.

**Samsung (Tizen, de 2016 em diante)**
- Configurações › Geral › **Gerenciador de dispositivos externos** › **Gerenciador de conexão de dispositivos** › Notificação de acesso: **Somente na primeira vez**.

**LG (webOS)**
- Configurações › Geral (ou Rede) › **LG Connect Apps**: ativado.

**Primeira conexão:** na central, clique em **Abrir na TV**. A TV mostra um aviso pedindo permissão para o "Uptime Central": aceite com o controle remoto em até 30 s (Samsung) ou 60 s (LG). A autorização fica guardada no PC (pasta `tokens_tv`) e não é pedida de novo.

## Passo 5 · Cadastrar as TVs na central

Entre como Administrador, desça até **Cadastrar equipamento** (ou clique em **Editar** numa TV que já existe):

| Campo | O que colocar |
|---|---|
| Tipo | Smart TV |
| Marca | Samsung ou LG |
| IP | O IP fixo da TV (ex.: 192.168.1.50) |
| Porta | Deixe vazio (o agente testa as portas certas de cada marca) |
| Nome do monitoramento | Um rótulo para você (ex.: "Linha 1") |
| Endereço do monitoramento | A página completa que essa TV deve mostrar, com `https://` |
| Abrir sozinho quando a TV ligar | Marque se quiser que a TV abra o monitoramento sempre que for ligada |

Clique em **Adicionar** (ou **Salvar alterações**).

## Conferência final

- [ ] Os cartões mostram **Online** e o resumo diz **Agente ativo**.
- [ ] **Testar conexão** responde "Conexão OK".
- [ ] **Atualizar tela** (VNC) traz a imagem do computador.
- [ ] **Atualizar prévia** (TV) traz o print da página, já logada.
- [ ] **Abrir na TV** abre a página certa na TV.
- [ ] Desligue e ligue uma TV com "Abrir sozinho" marcado: em cerca de 1 minuto ela abre o monitoramento.

---

## Problemas comuns

| Mensagem | O que fazer |
|---|---|
| "Agente sem sinal" | O agente não está rodando ou o PC está sem internet. Abra o `INICIAR_AGENTE.bat` e veja a mensagem na janela. |
| "A plataforma pediu login, mas o cofre não tem usuário e senha dela" | `GERENCIAR_SENHAS.bat` › opção 2. |
| "A plataforma recusou o login" | Confira usuário e senha (opção 2). Se estiverem certos, a tela de login é diferente do comum: me mande o print dela que eu ajusto os campos `PLATAFORMA_SEL_*` do `.env`. |
| A prévia mostra a tela de login, mas sem erro | A página não manda para o login sozinha. Coloque o endereço da tela de login em `PLATAFORMA_LOGIN_URL` no `.env`. |
| A prévia sai com gráficos vazios | Aumente `PREVIEW_WAIT` no `.env` (ex.: 12). |
| "A TV Samsung recusou a conexão" | Na TV: Gerenciador de conexão de dispositivos › permita o "Uptime Central" (ou apague-o da lista de negados) e clique em Abrir na TV de novo. |
| "Não consegui conectar na TV LG" | A TV está desligada ou com o LG Connect Apps desativado. |
| A TV abre a página, mas pede login | Faça login uma vez no navegador da própria TV (Passo 4). |
| "O Windows não conseguiu abrir o cofre" | O agente está rodando em outro usuário do Windows. Rode no mesmo usuário que criou o cofre, ou recadastre as senhas. |

## Consumo do plano grátis

Os intervalos padrão do agente (`.env.example`) foram escolhidos para caber com folga nos 5 GB de tráfego por mês do plano grátis do Supabase: o agente só grava quando algo muda, a central baixa miniaturas no mural e a imagem grande só da tela escolhida, e nada é baixado com a aba em segundo plano. Para acompanhar, veja **Organization › Usage** no Supabase.

## Segurança

- **service_role key**: acesso total ao banco. Fica só no `.env` do agente. Na central vai apenas a anon key.
- **Senhas dos painéis e da plataforma**: só no `cofre.dat`, criptografado pelo Windows (DPAPI). Copiado para outro PC, o arquivo não abre. Se preferir uma senha mestra, coloque `COFRE_MODO=senha` no `.env` antes de criar o cofre (aí a senha é pedida ao iniciar, ou fica em `COFRE_SENHA`).
- Arquivos que **nunca** vão para o GitHub (já estão no `.gitignore`): `.env`, `cofre.dat`, `credenciais.json`, `sessao_plataforma.json`, `tokens_tv/`.
- Prefira repositório **privado** no GitHub.

## Estrutura

```
DESIGN-SYSTEM.md        cores, fontes, espaçamentos e componentes da central (para manter o visual consistente)
index.html              tela da central (publicada na Vercel / GitHub Pages)
supabase/schema.sql     banco: tabelas, permissões, bucket das imagens (pode rodar de novo)
agent/agent.py          agente: status, capturas, prévias, comandos
agent/cofre.py          cofre de senhas criptografado (+ menu)
agent/plataforma.py     login automático na plataforma e prévia das TVs
agent/tvs.py            abrir o monitoramento nas TVs Samsung e LG
agent/INICIAR_AGENTE.bat     inicia o agente (reinicia sozinho se cair)
agent/GERENCIAR_SENHAS.bat   abre o menu do cofre
agent/.env.example      modelo do .env
```

## Limites conhecidos

- A prévia da TV é o print da página que a TV deveria mostrar, gerado no PC da empresa. Samsung e LG não permitem copiar a imagem da tela pela rede, então a prévia não prova que a TV está exibindo a página. O status Online/Sem conexão e o botão "Abrir na TV" cobrem essa parte.
- O login automático foi feito para telas de login comuns (usuário + senha + botão). Login com captcha ou código por SMS/aplicativo não tem como ser automatizado.
- Testado com simuladores de TV Samsung e LG, de plataforma com login e do Supabase. Ainda não foi testado nos seus equipamentos reais.
