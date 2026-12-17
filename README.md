# Uptime – Central de controle (v9.0)

Central para acompanhar os painéis de monitoramento (computadores e Smart TVs) pelo PC ou pelo celular.

```
Navegador (Vercel / GitHub Pages)  ⇄  Supabase (login, banco, imagens)  ⇄  Agente (PC da empresa)  ⇄  VNC / TVs / plataforma
```

O agente fica no PC da empresa porque só ele enxerga os painéis na rede local. Ele só faz conexões de saída, então não precisa abrir porta no roteador nem usar VPN. As senhas são digitadas na central, mas viajam trancadas para o agente e ficam só nele, num cofre criptografado.

## O que tem nesta versão

| Recurso | Como funciona |
|---|---|
| Entrada animada | Cena 3D da rede da empresa: você, a nuvem, o agente e os painéis, com os dados circulando. Ao lado, a situação real da conexão com o servidor. Ao entrar, a câmera mergulha na rede e a sala acende. |
| Sala de painéis | O mural 3D ocupa a tela inteira e envolve quem olha. Arraste para ver os lados, clique numa tela para abrir o painel lateral com prévia, detalhes e ações; clique de novo para ampliar. Também há a visão em lista. |
| Controle remoto | Nos computadores com VNC, o administrador clica em **Controlar**: toca num ponto da tela para clicar, digita texto e usa teclas (Enter, Esc, F5, Alt+Tab…). Cada ação leva alguns segundos e a tela se atualiza sozinha. Operadores só veem. Exige rodar `supabase/controle_remoto.sql`. |
| Registro da sessão | O painel lateral lista o que aconteceu desde que você entrou: painel que caiu, que voltou, comandos enviados e o resultado. |
| Login, perfis, cadastro, troca de senha | O primeiro usuário vira Administrador. Perfis: Administrador (tudo), Técnico (controla o VNC e liga/desliga TVs, sem cadastrar nem excluir) e Operador (só acompanha). Novos usuários são criados pela central, em Usuários e perfis (precisa do `supabase/atualizacao_17-12.sql`). |
| Status em tempo real | O agente testa cada painel a cada 30 s. |
| Tela dos VNC | Captura a cada 90 s (a cada 3 s no modo ao vivo). Clique na imagem para ampliar. |
| **Login automático na plataforma** | O agente abre a página do monitoramento num navegador invisível (o Edge do Windows), percebe a tela de login, preenche usuário e senha sozinho e guarda a sessão. |
| **Prévia das TVs** | Print da página que cada TV deve mostrar, a cada 2 min. Aparece no cartão da TV. |
| **Abrir o monitoramento nas TVs** | Botão "Abrir na TV" (Samsung e LG), botão "Abrir monitoramento em todas as TVs" e a opção "Abrir sozinho quando a TV ligar". |
| **Senhas pela central** | A senha do VNC e o login da plataforma são digitados na própria central (Editar, ou Conta › Login padrão da plataforma). O navegador tranca a senha com a chave do agente; o Supabase só guarda texto embaralhado por alguns segundos, até o agente receber e apagar. Só administradores cadastram. |
| **Alerta no topo** | Painel sem conexão, com TV desligada ou com a tela fora do normal sai do mural e vai para a faixa **Precisa de atenção**, no topo, piscando em vermelho. **Ciente** para de piscar; o painel volta para o mural sozinho quando o problema acaba. O número de problemas também aparece no topo e na aba do navegador. |
| **Correção automática** | Em Editar de um computador com VNC: **Corrigir sozinho quando a tela sair do normal**. Com a tela de referência marcada, o agente aperta F5 depois de 1 minuto; se não resolver, reabre a página cadastrada; se ainda assim não resolver, avisa no histórico. |
| **Tempo no ar** | No painel lateral: quanto do dia, dos últimos 7 e 30 dias o painel ficou no ar, e quantas quedas teve. Na Lista, a coluna **No ar (7 dias)**. Conta a partir do primeiro registro do histórico. |
| **Smart TV fora da página** | Em Smart TVs sem computador, a central confere se o navegador com a página está na tela. Se alguém abrir outro aplicativo ou uma entrada HDMI, a TV vai para o topo com "TV fora da página" e, com "Abrir a página sozinho" marcado, o agente reabre a página (no máximo a cada 5 min). A tela da Smart TV em si não pode ser copiada pela rede: o que aparece é a prévia da página. |
| **Duas TVs por computador** | Em Editar: IP da 2ª TV. A central mostra TV 1 e TV 2 separadas, e Ligar/Desligar age nas duas. |
| **Agente que se atualiza sozinho** | Com `SITE_URL` no `.env`, o agente confere a cada 30 min a pasta `agent` publicada junto com a central e, se houver versão nova, troca os arquivos e reinicia. |
| **TV desligada** | Em cada computador dá para cadastrar o IP da TV ligada nele. A central mostra "TV desligada" quando o computador está ligado e a TV não, e liga ou desliga a TV pelo painel lateral ou por **TVs › Ligar todas as TVs**. Nas Smart TVs sem computador, mostra "TV desligada" quando ela está em espera. |
| **Histórico de cada painel** | No painel lateral: quando o computador ou a TV ligou e desligou, quando a tela mudou bastante (troca de janela), quando ficou diferente da tela de referência e o que cada pessoa fez pela central. Guardado por 60 dias. |
| **Tela de referência** | Em computador com VNC, **Marcar a tela atual como a certa**. Se a tela mudar (deslogou, outra janela por cima, erro), o painel fica "Tela fora do normal" e o histórico registra. |
| **Horário automático das TVs** | **TVs › Horário automático**: liga e desliga todas as TVs nos dias e horários escolhidos. Se uma TV não ligar, o agente tenta mais duas vezes, de 2 em 2 minutos, e anota no histórico. |
| **Dois monitores** | Em Editar › Monitores: 2. O painel lateral e o Controlar ganham as opções Monitor 1, Monitor 2 e Os dois. |
| **Tempo real** | Para administradores, o computador aberto no painel lateral e no Controlar recebe a tela no momento em que ela muda (selo verde "Tempo real"). Depois de um clique, vai só o pedaço da tela que mudou. O Controlar mostra quanto tempo a tela levou para responder. Os comandos rodam separados do resto do agente, então prévias e capturas demoradas não atrasam os cliques. Se o Realtime ou a segunda conexão VNC não funcionarem, volta para uma imagem a cada 3 s. No UltraVNC, deixe "Multi viewer connections" em **Keep existing connections**. |
| **Ao vivo** | Com um computador VNC aberto no painel lateral (ou no Controlar), a tela se atualiza a cada 3 segundos. Pausa sozinho com a aba em segundo plano ou depois de 10 min sem você mexer na página. Exige rodar `supabase/atualizacao_30-11.sql`. |
| **Cofre de senhas criptografado** | `cofre.dat`, protegido pelo próprio Windows. O `GERENCIAR_SENHAS.bat` continua existindo para conferir ou apagar senhas direto no PC, mas não é mais necessário no dia a dia. |
| Resposta dos comandos | Depois de clicar num botão, a central mostra o que o agente respondeu (ex.: "Página aberta no navegador da TV LG"). |

Não há limite de painéis: cadastre quantos tiver (7, 10 ou mais).

---

# Passo a passo

> **Já usa a v2?** Siga os passos 1 a 5 na ordem. Nada do que já está cadastrado é perdido.
> **Instalação do zero?** Siga também os itens marcados como *(só instalação nova)*.

## VNC direto na central (11/12)

O "Controlar" abre um VNC completo no navegador (noVNC): imagem contínua, mouse, teclado, rolagem e os dois monitores.

- O agente (8.8 ou mais novo) liga uma ponte no próprio PC e abre um túnel rápido da Cloudflare até ela. Na primeira vez ele baixa o `cloudflared.exe` (programa oficial da Cloudflare, uns 60 MB) para a pasta do agente. Não suba esse arquivo para o GitHub.
- O endereço do túnel muda a cada vez que ele abre. O agente grava o atual no Supabase e a central lê de lá.
- Só administradores logados entram. A ponte faz o login no VNC com a senha do cofre; a senha não sai do PC.
- Nenhuma porta é aberta no roteador.
- O túnel rápido da Cloudflare é gratuito e não precisa de conta nem domínio, mas a Cloudflare o indica para testes e não garante que ele fique no ar. Para uso definitivo (e para vender a central), registre um domínio e troque por um túnel fixo.
- Para desligar: `VNC_NAVEGADOR=0` no `.env`.
- Requer o SQL `supabase/atualizacao_11-12.sql`.

## Instalar em outro PC ou em outra empresa

**Outro PC da mesma empresa** (trocar o PC do agente, por exemplo):
1. Baixe a pasta `agent` do GitHub e copie para o PC novo. Não copie `.env`, `cofre.dat`, `agente.log` nem `tokens_tv` do PC antigo.
2. Dê duplo clique em **`INSTALAR.bat`**. Ele instala o Python (se faltar) e as bibliotecas, pede o endereço do Supabase, a secret key e o endereço da central, testa a ligação, faz o agente abrir com o Windows e já o inicia.
3. Feche o agente do PC antigo e rode lá o `NAO_LIGAR_COM_O_WINDOWS.bat`: **só um agente por central**.
4. Na central, cadastre de novo as senhas do VNC e o login da plataforma (o cofre só abre no PC onde foi criado).

**Outra empresa** (cada empresa com a sua central, sem ver os painéis da outra):
1. **Supabase**: crie um projeto novo, de preferência na conta da outra empresa (o plano grátis permite poucos projetos por conta). Rode o `supabase/schema.sql` e crie o usuário administrador (Passo 1).
2. **Central**: crie um repositório novo no GitHub com o `index.html`, a pasta `agent` e um `config.js` com a publishable key do Supabase **dessa** empresa, e publique na Vercel (Passo 2). Ela ganha um endereço próprio.
3. **PC dessa empresa**: copie a pasta `agent` e rode o `INSTALAR.bat`, informando o Supabase e o endereço da central **dessa** empresa.

Assim cada empresa tem banco, usuários, senhas e endereço separados, e as atualizações continuam chegando sozinhas a cada agente pelo GitHub de cada central.

## Atualização v7 (quem já usa a central)

1. **Supabase**: rode de novo o `supabase/atualizacao_01-12.sql` (ele ganhou a correção automática e a 2ª TV).
2. **GitHub**:
   - suba o `index.html` no lugar do antigo;
   - crie a pasta **`agent`** (Add file › Upload files, arrastando a pasta) com **só estes 6 arquivos**: `agent.py`, `tvs.py`, `cofre.py`, `plataforma.py`, `requirements.txt` e `versao.json`. **Nunca** suba `.env`, `cofre.dat`, `agente.log` ou a pasta `tokens_tv`.
3. **PC da empresa** (última vez trocando arquivos na mão):
   - troque `agent.py`, `tvs.py` e `INICIAR_AGENTE.bat`;
   - abra o `.env` no Bloco de Notas e acrescente uma linha com o endereço da central, por exemplo `SITE_URL=https://uptime-central.vercel.app`;
   - reinicie o agente.

Daqui para frente, quando sair versão nova do agente, basta subir a pasta `agent` no GitHub: em até 30 minutos o agente do PC da empresa se atualiza sozinho e mostra "Agente atualizado para a versão ...".

## Atualização de 01/12 (quem já usa a central)

1. **Supabase** › SQL Editor › New query › cole todo o `supabase/atualizacao_01-12.sql` › **Run**. Se você ainda não rodou o de 30/11, rode ele antes.
2. **GitHub**: na primeira vez, abra o `config.js`, cole sua publishable key no lugar de `COLE_AQUI_A_PUBLISHABLE_KEY` e suba o `config.js` junto com o `index.html`. Nas próximas atualizações, suba só o `index.html`, sem editar nada: a chave fica guardada no `config.js`.
3. **PC da empresa**: feche o agente, substitua `agent.py` e `tvs.py` (mantenha `.env` e `cofre.dat`) e abra o `INICIAR_AGENTE.bat`.
4. **Central**: em **Editar** de cada computador, preencha **IP da TV** e a marca. Se ele tiver dois monitores, escolha **Monitores: 2**.

### Agente abrindo sozinho com o Windows

Na pasta `agent`, dê duplo clique em **`LIGAR_COM_O_WINDOWS.bat`** uma vez. A partir daí, o agente abre sozinho (minimizado) sempre que esse usuário entrar no Windows. Se alguém abrir o `INICIAR_AGENTE.bat` de novo, a segunda janela fecha sozinha, porque só pode haver um agente rodando. Para desfazer: `NAO_LIGAR_COM_O_WINDOWS.bat`.

Para o agente não parar:
- no PC da empresa, Configurações › Sistema › Energia: **Suspender: Nunca**;
- se o PC reiniciar, alguém precisa entrar no usuário do Windows (ou configurar entrada automática nesse usuário).

O que o agente escreve na janela também fica no arquivo `agente.log`, na mesma pasta.

### Para ligar as TVs pela central

Ligar uma TV desligada pela rede (Wake-on-LAN) depende de três coisas:

- **Opção ligada na TV.** Samsung: Configurações › Geral › Rede › Configurações avançadas (ou Especialista) › **Ligar com celular / Power On with Mobile**. LG: Configurações › Geral › Dispositivos (ou Conexão) › **Ligar via Wi-Fi / Mobile TV On**. O nome muda um pouco conforme o modelo.
- **Mesma rede.** Wi-Fi ou cabo tanto faz: o que importa é a TV e o PC da empresa estarem na mesma faixa de IP (por exemplo, os dois em 192.168.30.x). O sinal de ligar não atravessa redes diferentes. Se o Wi-Fi das TVs for outra rede (192.168.50.x, rede de visitantes etc.), há três saídas:
  1. pedir para a TI colocar o Wi-Fi das TVs na mesma rede do PC da empresa;
  2. se o PC da empresa tiver Wi-Fi, conectá-lo também na rede das TVs, sem tirar o cabo; o agente manda o sinal pelas duas;
  3. pedir para a TI liberar o Wake-on-LAN entre as duas redes.

  Quando a TV está em outra faixa, o resultado de "Ligar TV" avisa.
- **IP fixo da TV** (reserva de DHCP no roteador).

O agente aprende sozinho o endereço físico (MAC) de cada TV enquanto ela está ligada. Por isso, deixe cada TV ligada uma vez com o agente rodando antes de tentar ligar pela central. Desligar funciona em Samsung e LG sem configuração extra (só a permissão do Passo 4).

### Segundo monitor

O VNC entrega para o agente só o que está configurado no próprio computador do painel. O UltraVNC, por padrão, manda só o monitor principal. Para mandar os dois, em cada computador com dois monitores:

1. Abra o arquivo `ultravnc.ini` no Bloco de Notas, como administrador. Ele fica na pasta do UltraVNC: `C:\Program Files\uvnc bvba\UltraVNC\` ou `C:\Program Files\UltraVNC\`.
2. Na parte `[admin]`, deixe assim (se as linhas não existirem, acrescente):
   ```
   primary=1
   secondary=1
   ```
3. Salve e reinicie o UltraVNC (ou o computador).

Depois disso, a central percebe sozinha que a imagem tem dois monitores e mostra **Monitor 1 / Monitor 2 / Os dois** no painel lateral e no Controlar.

## Atualização de 30/11

1. **Supabase** › SQL Editor › New query › cole todo o `supabase/atualizacao_30-11.sql` › **Run**. Pode rodar mais de uma vez sem problema.
2. **GitHub**: no `index.html` do ZIP, confira a `SUPABASE_ANON_KEY` (a publishable key) e suba o arquivo no lugar do antigo. A Vercel publica sozinha em 1 minuto.
3. **PC da empresa**: feche o agente, substitua `agent.py`, `cofre.py` e `plataforma.py` (mantenha `.env` e `cofre.dat`) e abra o `INICIAR_AGENTE.bat`. Deve aparecer `Chave do agente publicada: as senhas já podem ser cadastradas pela central.`
4. **Central**: Conta › **Login padrão da plataforma**; e, em cada computador, **Editar** › **Senha do VNC** (ou o link "Cadastrar senha do VNC" no painel lateral). Em poucos segundos a janela do agente mostra `senha VNC recebida da central`.

As senhas que já estavam no cofre continuam valendo.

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
   const SUPABASE_ANON_KEY = "COLE_AQUI_A_PUBLISHABLE_KEY";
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
4. Dê duplo clique em **`INICIAR_AGENTE.bat`**. Na primeira vez ele instala as bibliotecas (1 a 2 minutos). Deve aparecer:
   ```
   Agente Uptime iniciado. Ctrl+C para parar.
   Cofre OK: 0 senha(s) VNC, 0 login(s) de plataforma.
   Chave do agente publicada: as senhas já podem ser cadastradas pela central.
   ```
5. As senhas se cadastram **na central**, com o agente ligado:
   - **Conta › Login padrão da plataforma**: o usuário da plataforma de monitoramento, que vale para todos os painéis. Prefira um usuário só de visualização, não o administrador.
   - **Editar** num computador › **Senha do VNC**. O computador passa a mostrar a tela real, ao vivo, e pode ser controlado.
   - **Editar** numa TV ou computador › **Login próprio na plataforma**, quando aquele painel entra com outro usuário. Para voltar ao padrão, marque "Apagar o login próprio".

   O painel lateral mostra "Senha do VNC: Guardada no PC da empresa" quando deu certo. O `GERENCIAR_SENHAS.bat` continua servindo para conferir (opção 1) ou apagar (opção 4) direto no PC.
6. Para iniciar junto com o Windows: `Win + R` › digite `shell:startup` › Enter › cole ali um **atalho** do `INICIAR_AGENTE.bat`.

> O cofre só abre **neste PC e neste usuário do Windows**. Se trocar de PC ou de usuário, cadastre as senhas outra vez pela central. O agente precisa rodar no mesmo usuário que criou o cofre.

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

## Passo 5 · Cadastrar os painéis na central

Entre como Administrador e clique em **Novo painel** (ou em **Editar** num painel que já existe). Há dois tipos:

- **Computador**: um PC ligado a um monitor ou a uma TV. Com a **senha do VNC**, a central mostra a tela real (ao vivo quando você abre) e deixa controlar. Sem ela, mostra só se está ligado; nesse caso dá para abrir "Sem VNC? Mostrar a prévia pela página do painel".
- **Smart TV**: Samsung ou LG sem computador ligado nela.

| Campo | O que colocar |
|---|---|
| Nome do painel | Como você chama esse painel (ex.: "Recepção") |
| Marca da TV | Samsung ou LG (só Smart TV) |
| Endereço IP | O IP fixo do computador ou da TV (ex.: 192.168.1.50) |
| O que ele mostra | Um rótulo para você (ex.: "Indicadores da produção") |
| Senha do VNC / Porta do VNC | Só computador. A porta pode ficar vazia (usa 5900) |
| Página que a TV deve abrir | A página completa, com `https://` |
| Login da plataforma só para este painel | Só se esse painel entra com outro usuário. Vazio usa o login padrão (menu Conta) |
| Abrir a página sozinho quando a TV ligar | Marque se a TV deve abrir a página sempre que for ligada |

Clique em **Cadastrar** (ou **Salvar alterações**).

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
| "A plataforma pediu login, mas o cofre não tem usuário e senha dela" | Central › Conta › Login padrão da plataforma. |
| "A plataforma recusou o login" | Cadastre de novo em Conta › Login padrão da plataforma. Se estiverem certos, a tela de login é diferente do comum: me mande o print dela que eu ajusto os campos `PLATAFORMA_SEL_*` do `.env`. |
| A prévia mostra a tela de login, mas sem erro | A página não manda para o login sozinha. Coloque o endereço da tela de login em `PLATAFORMA_LOGIN_URL` no `.env`. |
| A prévia sai com gráficos vazios | Aumente `PREVIEW_WAIT` no `.env` (ex.: 12). |
| "A TV Samsung recusou a conexão" | Na TV: Gerenciador de conexão de dispositivos › permita o "Uptime Central" (ou apague-o da lista de negados) e clique em Abrir na TV de novo. |
| "Não consegui conectar na TV LG" | A TV está desligada ou com o LG Connect Apps desativado. |
| A TV abre a página, mas pede login | Faça login uma vez no navegador da própria TV (Passo 4). |
| "o agente ainda não publicou a chave dele" (ao salvar uma senha) | O agente no PC está desligado ou na versão antiga. Atualize `agent.py` e `cofre.py` e abra o `INICIAR_AGENTE.bat`. |
| "sem senha VNC: cadastre pela central" (na janela do agente) | Central › Editar no computador › Senha do VNC. |
| A imagem só aparece quando alguém abre o VNC naquele computador | O Windows apaga o monitor por economia de energia e o VNC passa a entregar tela preta. O agente agora aperta Shift sozinho quando a tela vem preta. Para resolver de vez, no computador do painel: Configurações › Sistema › Energia › **Desligar a tela: Nunca** e **Suspender: Nunca**; desative a proteção de tela e o bloqueio automático. |
| "Falta atualizar o banco" ao salvar um painel | Rode o `supabase/atualizacao_01-12.sql` no Supabase. |
| "Ainda não sei o endereço físico (MAC) desta TV" | Ligue a TV pelo controle com o agente rodando. Em até 1 minuto ele aprende e da próxima vez liga pela central. |
| "Sinal de ligar enviado", mas a TV não liga | Confira a opção de ligar pela rede na TV e se a TV está na mesma rede do PC da empresa (veja "Para ligar as TVs pela central"). |
| O Controlar mostra "Imagem a cada 3 s" em vez de "Tempo real" | O agente avisa na janela dele por que o Realtime recusou. Confira se rodou o `atualizacao_01-12.sql`. O controle continua funcionando, só mais devagar. |
| O selo "Ao vivo" não aparece | Só aparece em computador VNC com senha guardada e ligado. Se aparecer "Ao vivo pausado", toque nele. |
| "O Windows não conseguiu abrir o cofre" | O agente está rodando em outro usuário do Windows. Rode no mesmo usuário que criou o cofre, ou recadastre as senhas. |

## Consumo do plano grátis

Os intervalos padrão do agente (`.env.example`) foram escolhidos para caber com folga nos 5 GB de tráfego por mês do plano grátis do Supabase: o agente só grava quando algo muda, a central baixa miniaturas no mural e a imagem grande só da tela escolhida, e nada é baixado com a aba em segundo plano. O controle em tempo real manda uma imagem a cada mudança de tela (cerca de 50 a 150 KB cada), só enquanto a janela Controlar está aberta. O modo ao vivo é o que mais gasta: cada hora com um computador aberto na tela consome por volta de 100 a 200 MB (menos se a tela muda pouco). Por isso ele pausa sozinho. Para acompanhar, veja **Organization › Usage** no Supabase.

## Segurança

- **service_role key**: acesso total ao banco. Fica só no `.env` do agente. Na central vai apenas a anon key.
- **Senhas digitadas na central**: o navegador tranca cada senha com a chave pública do agente (RSA-OAEP 2048). A chave que abre está só no cofre do PC da empresa. Nem administradores conseguem ler a caixa de entrada pelo Supabase, e o agente apaga a linha assim que guarda.
- **Senhas dos painéis e da plataforma**: só no `cofre.dat`, criptografado pelo Windows (DPAPI). Copiado para outro PC, o arquivo não abre. Se preferir uma senha mestra, coloque `COFRE_MODO=senha` no `.env` antes de criar o cofre (aí a senha é pedida ao iniciar, ou fica em `COFRE_SENHA`).
- Arquivos que **nunca** vão para o GitHub (já estão no `.gitignore`): `.env`, `cofre.dat`, `credenciais.json`, `sessao_plataforma.json`, `tokens_tv/`.
- Prefira repositório **privado** no GitHub.

## Estrutura

```
DESIGN-SYSTEM.md        cores, fontes, espaçamentos e componentes da central (para manter o visual consistente)
marca/                  logo da Uptime: versões para fundo escuro, claro e transparente, e o ícone (SVG e PNG 512)
index.html              tela da central (publicada na Vercel / GitHub Pages)
supabase/schema.sql     banco: tabelas, permissões, bucket das imagens (pode rodar de novo)
agent/agent.py          agente: status, capturas, prévias, comandos
agent/cofre.py          cofre de senhas criptografado (+ menu)
agent/plataforma.py     login automático na plataforma e prévia das TVs
agent/tvs.py            TVs Samsung e LG: abrir a página, saber se está ligada, ligar e desligar
agent/INICIAR_AGENTE.bat     inicia o agente (reinicia sozinho se cair)
agent/GERENCIAR_SENHAS.bat   abre o menu do cofre
agent/.env.example      modelo do .env
```

## Limites conhecidos

- O agente não lê o texto da tela. "Tela fora do normal" compara a imagem com a tela de referência; "a tela mudou bastante" percebe trocas de janela grandes, não trocas pequenas dentro da mesma página.
- TVs comuns (sem rede) ligadas por HDMI não têm como informar se estão ligadas: só Smart TVs na rede.
- A prévia da TV é o print da página que a TV deveria mostrar, gerado no PC da empresa. Samsung e LG não permitem copiar a imagem da tela pela rede, então a prévia não prova que a TV está exibindo a página. O status Online/Sem conexão e o botão "Abrir na TV" cobrem essa parte.
- O login automático foi feito para telas de login comuns (usuário + senha + botão). Login com captcha ou código por SMS/aplicativo não tem como ser automatizado.
- Testado com simuladores de TV Samsung e LG, de plataforma com login e do Supabase. Ainda não foi testado nos seus equipamentos reais.
