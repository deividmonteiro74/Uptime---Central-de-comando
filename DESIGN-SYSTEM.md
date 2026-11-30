# Uptime – sistema visual (v5)

Referência para manter a central consistente quando alguém mexer nela. Todos os valores abaixo existem como variáveis CSS no topo do `index.html` (`:root`). Não use cor, tamanho ou tempo solto no código: use a variável.

## Conceito

A central é uma **sala de controle à noite**. A parede é azul profunda, as telas são objetos com moldura, a cor âmbar é a luz de aviso que pede ação, e o azul-claro é a cor dos dados circulando. A peça marcante é o espaço 3D: a rede na entrada e o mural de telas na central. Todo o resto fica sóbrio para não competir com ele.

## Cores

| Variável | Valor | Uso |
|---|---|---|
| `--night` | `#070c18` | Fundo base, o "escuro da sala" |
| `--deep` | `#0d1528` | Parede, topo dos gradientes |
| `--surface` | `#131d33` | Painéis, diálogos |
| `--raised` | `#1b2843` | Botões e campos sobre painéis |
| `--line` | `#26365a` | Bordas e divisões |
| `--ink` | `#e8eef7` | Texto principal |
| `--mute` | `#8e9bb3` | Texto secundário, rótulos |
| `--dim` | `#56637c` | Texto terciário, dicas |
| `--amber` | `#f4ab3d` | Marca, ação principal, seleção. Só uma ação principal por área. |
| `--signal` | `#7cc4ff` | Dados em movimento, links, informação |
| `--ok` | `#5ad596` | No ar |
| `--bad` | `#ff6b5e` | Sem conexão, erros |

Situação de um painel sempre aparece em **cor + texto** (nunca só cor): No ar, Sem conexão, Agente sem sinal, Aguardando, Desabilitado.

## Tipografia

Uma família só: **Archivo** (Google Fonts, variável em largura e peso). A personalidade vem da largura:

| Token | Tamanho | Largura / peso | Uso |
|---|---|---|---|
| `--t-display` | 44px (clamp) | 125% / 780 | Título da entrada |
| `--t-h1` | 30px (clamp) | 125% / 760 | Nome do painel selecionado |
| `--t-h2` | 20px | 125% / 720 | Títulos de diálogo |
| `--t-body` | 15px | 100% / 400 | Texto e botões |
| `--t-small` | 13px | 100% / 400 | Rótulos, legendas |
| `--t-micro` | 12px | 100% / 500 | Placas das telas, registro |

Números sempre com `font-variant-numeric: tabular-nums` (contadores, horários e milissegundos não "dançam"). Sem maiúsculas para rótulos, sem itálico de destaque.

## Espaçamento, raios, elevação, movimento

- **Espaço:** `--s-1` 4px, `--s-2` 8px, `--s-3` 12px, `--s-4` 16px, `--s-5` 24px, `--s-6` 32px, `--s-7` 48px
- **Raios por hierarquia:** `--r-control` 8px (botões, campos), `--r-panel` 12px (painéis), `--r-sheet` 18px (diálogos), telas usam 7px (moldura de monitor), `--r-pill` para o seletor Mural/Lista
- **Elevação:** `--e-1` (botão), `--e-2` (painel flutuante), `--e-3` (diálogo)
- **Movimento:** `--m-fast` 150ms (hover), `--m-base` 320ms (abrir/fechar), `--m-slow` 700ms (girar o mural), curva `--ease` = `cubic-bezier(.2,.8,.2,1)`
- Movimento automático só em dois momentos: a cena da entrada e as telas acendendo após o login. Com "reduzir movimento" ligado no sistema, os dois ficam parados.

## Componentes

| Componente | Variantes | Estados |
|---|---|---|
| Botão `.btn` | `primary` (âmbar, 1 por área), padrão, `quiet` (sem fundo), `danger` (só no hover) | hover, foco (contorno âmbar), desabilitado (50%, cursor de espera) |
| Lâmpada `.lamp` | `online`, `offline`, `stale` (tracejada), `disabled`, `unknown` | — |
| Tela `.scr` | VNC, TV | com imagem, sem imagem, sem conexão (última imagem em cinza), desabilitada (vidro apagado), selecionada (moldura âmbar, avança 34px) |
| Painel lateral `.panel` | — | vazio (nenhum painel), com seleção |
| Seletor `.seg` | Mural / Lista | `aria-pressed` |
| Diálogo `dialog` | cadastro, usuários, senha, ampliar | ESC fecha; foco no primeiro campo |
| Aviso `#toast` | — | aparece 4 s; `role=status` |
| Registro `.log` | — | últimas 6 ocorrências da sessão |

## Acessibilidade

- Contraste do texto principal e secundário sobre `--surface` acima de 4.5:1; `--dim` só para dicas não essenciais.
- Telas do mural são botões com nome e situação (`aria-label`). Setas ← → trocam de tela, Enter seleciona, Enter de novo amplia.
- Diálogos nativos (`<dialog>`), com foco preso e ESC.
- A cena da entrada é decorativa (`aria-hidden`); a leitura de conexão ao lado é texto real.
