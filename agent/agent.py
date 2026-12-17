"""Uptime - Agente. Roda no PC da empresa (mesma rede dos painéis).

- Testa a conexão dos equipamentos (a cada CHECK_INTERVAL segundos).
- Captura a tela dos computadores VNC (a cada SHOT_INTERVAL segundos).
- Gera a prévia das TVs: abre a página de monitoramento, faz login sozinho e tira um print (PREVIEW_INTERVAL).
- Abre o monitoramento certo nas TVs Samsung e LG (pelo botão da central ou quando a TV liga).
- Descobre se cada TV está ligada, liga e desliga pela central.
- Guarda o histórico de cada painel (ligou, desligou, tela fora do normal...).
- Manda a tela em tempo real enquanto alguém controla um computador pela central.
- Executa os comandos que a central grava no Supabase.

As senhas ficam só neste PC, no cofre criptografado (cofre.dat)."""
import base64, hashlib, io, json, os, socket, threading, time, traceback
import warnings
# O VNC usa DES na senha (é o que o protocolo exige); esconde o aviso da biblioteca de criptografia sobre isso.
warnings.filterwarnings("ignore", message=".*TripleDES.*")
from concurrent.futures import ThreadPoolExecutor

import requests
from PIL import Image, ImageChops

import cofre  # também carrega o .env
import tvs


def _conexao_vnc_segura():
    """O vncdotool liga a rede dele na primeira conexão. Com várias conexões abrindo ao mesmo tempo (mural ao
    vivo, controle, capturas), duas podiam tentar ligar a rede juntas. A trava deixa só uma por vez nesse
    instante; a conexão em si continua em paralelo, porque o connect volta antes de falar com o VNC."""
    try:
        from vncdotool import api
    except Exception:
        return
    if getattr(api.connect, "_com_trava", False):
        return
    original, trava_conexao = api.connect, threading.Lock()

    def connect(*a, **k):
        with trava_conexao:
            return original(*a, **k)
    connect._com_trava = True
    api.connect = connect


_conexao_vnc_segura()

if not hasattr(tvs, "alvo"):  # agent.py novo com tvs.py antigo: segue funcionando, sem as funções novas de TV
    print("ATENÇÃO: o tvs.py desta pasta é de uma versão antiga. Troque pelo tvs.py novo para ver e ligar as TVs.",
          flush=True)
    tvs.alvo = lambda d: (d.get("address"), (d.get("brand") or "").lower(), None, d.get("port")) \
        if d["kind"] == "tv" else (None, "", None, None)
if not hasattr(tvs, "alvos"):
    tvs.alvos = lambda d: [("",) + tuple(tvs.alvo(d))] if tvs.alvo(d)[0] else []
    tvs.estado = lambda host, marca: ("on", None)
    tvs.mac_do_ip = lambda host: None

HERE = os.path.dirname(os.path.abspath(__file__))

try:
    URL = os.environ["SUPABASE_URL"].rstrip("/")
    KEY = os.environ["SUPABASE_SERVICE_KEY"]
except KeyError as e:
    raise SystemExit(f"Falta {e} no arquivo .env (copie o .env.example para .env e preencha).")
# Intervalos pensados para caber com folga no plano grátis do Supabase (5 GB de tráfego por mês)
def _intervalo(nome, novo, antigo):
    """Lê o intervalo do .env; o valor padrão antigo (copiado do .env.example) passa a valer o novo, mais rápido."""
    v = (os.environ.get(nome) or "").strip()
    try:
        return novo if not v or float(v) == antigo else float(v)
    except ValueError:
        return novo


CHECK_EVERY = int(_intervalo("CHECK_INTERVAL", 20, 30))        # testar a conexão de cada painel
SHOT_EVERY = int(_intervalo("SHOT_INTERVAL", 30, 90))          # capturar a tela dos VNC
VERSAO_AGENTE = "9.6"  # sobe junto com o versao.json a cada versão
PREVIEW_EVERY = int(os.environ.get("PREVIEW_INTERVAL", 180))   # prévia das TVs
COMMAND_EVERY = float(_intervalo("COMMAND_INTERVAL", 2, 4))   # procurar comandos da central
DEVICES_EVERY = int(os.environ.get("DEVICES_INTERVAL", 60))    # reler a lista de painéis
HEARTBEAT_EVERY = int(os.environ.get("HEARTBEAT_INTERVAL", 90))  # avisar "agente vivo" mesmo sem mudança
LIVE_EVERY = float(os.environ.get("LIVE_INTERVAL", 3))          # modo ao vivo: imagem nova a cada N s
FAST_EVERY = float(os.environ.get("FAST_INTERVAL", 0.5))        # janela Controlar aberta: tela pelo Realtime
HISTORY_DAYS = int(os.environ.get("HISTORY_DAYS", 60))
SITE_URL = os.environ.get("SITE_URL", "").strip().rstrip("/")     # endereço da central (Vercel): de lá vem a atualização
TRANSMISSAO = os.environ.get("TRANSMISSAO", "1") != "0"           # Controlar: tela contínua por uma 2ª conexão VNC          # quanto tempo o histórico de cada painel fica guardado
AUTO_OPEN_DELAY = int(os.environ.get("AUTO_OPEN_DELAY", 25))  # espera a TV terminar de ligar antes de abrir a página
# Chave nova (sb_secret_...) vai só no cabeçalho "apikey"; a antiga (service_role, eyJ...) também no Authorization.
H = {"apikey": KEY, **({"Authorization": f"Bearer {KEY}"} if KEY.startswith("eyJ") else {})}
TEMP = os.path.join(HERE, "temp")  # imagens de trabalho (só a última tela de cada painel; apagadas ao iniciar)
os.makedirs(TEMP, exist_ok=True)
TMP = os.path.join(TEMP, "tela.png")


def limpar_temporarios():
    """Apaga as imagens de trabalho: a pasta temp e os arquivos soltos das versões antigas (tmp_shot, tmp_rt_*)."""
    import glob
    for f in glob.glob(os.path.join(TEMP, "*")) + glob.glob(os.path.join(HERE, "tmp_rt_*")) + \
            glob.glob(os.path.join(HERE, "tmp_shot*")):
        try:
            os.remove(f)
        except OSError:
            pass

_plataforma = None
# Falhas de captura: o agente espera cada vez mais antes de tentar de novo sozinho
# (o WinVNC/UltraVNC bloqueia quem erra a senha várias vezes). Volta ao normal quando o cofre muda.
_falhas, _espera_ate = {}, {}


def _registrar_falha(d, t):
    n = _falhas.get(d["id"], 0) + 1
    _falhas[d["id"]] = n
    pausa = min(3600, 300 * 2 ** (n - 1))  # 5, 10, 20, 40 min... até 1 h
    _espera_ate[d["id"]] = t + pausa
    return pausa


def _registrar_sucesso(d):
    _falhas.pop(d["id"], None)
    _espera_ate.pop(d["id"], None)


def plataforma():
    global _plataforma
    if _plataforma is None:
        from plataforma import Plataforma
        _plataforma = Plataforma()
    return _plataforma


LOG_FILE = os.path.join(HERE, "agente.log")


def log(msg):
    linha = f"{time.strftime('%H:%M:%S')} {msg}"
    print(linha, flush=True)
    try:  # também em agente.log (útil quando o agente roda minimizado ao ligar o PC)
        if os.path.exists(LOG_FILE) and os.path.getsize(LOG_FILE) > 2_000_000:
            os.replace(LOG_FILE, LOG_FILE + ".1")
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%d/%m ") + linha + "\n")
    except OSError:
        pass


def rest(method, path, **kw):
    r = requests.request(method, f"{URL}/rest/v1/{path}",
                         headers={**H, "Content-Type": "application/json"}, timeout=20, **kw)
    r.raise_for_status()
    return r.json() if r.text else None


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def tcp_ok(host, port):
    try:
        socket.create_connection((host, port), timeout=3).close()
        return True
    except OSError:
        return False


# ---------------- histórico de cada painel ----------------
_ultimo_evento = {}  # (id, tipo) -> (texto, hora) para não repetir o mesmo aviso


def evento(d, tipo, texto, repetir_apos=0):
    """Grava uma linha no histórico do painel. repetir_apos: segundos mínimos entre avisos iguais."""
    chave = (d["id"], tipo)
    ant = _ultimo_evento.get(chave)
    if ant and repetir_apos and (ant[0] == texto or tipo in ("screen_change", "action")) and time.time() - ant[1] < repetir_apos:
        return
    _ultimo_evento[chave] = (texto, time.time())
    try:
        rest("POST", "device_events", json={"device_id": d["id"], "kind": tipo, "detail": texto[:300]})
    except Exception as e:
        log(f"[{d['name']}] não consegui gravar no histórico: {e}")


# ---------------- conexão ----------------
def ping_ok(host):
    """Ping do Windows (não precisa de administrador). Muitos PCs bloqueiam ping no firewall,
    por isso o agente também testa portas comuns de computador."""
    try:
        import subprocess
        flag = "-n" if os.name == "nt" else "-c"
        r = subprocess.run(["ping", flag, "1", "-w", "1000", host], capture_output=True, timeout=4,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0 and b"TTL=" in r.stdout.upper()
    except Exception:
        return False


PORTAS_PC = [445, 3389, 135, 5900, 139]  # compartilhamento, área de trabalho remota, RPC, VNC


def esta_online(d):
    if not d.get("address"):
        return False
    if d["kind"] == "pc":
        if d.get("port") and tcp_ok(d["address"], d["port"]):
            return True
        return ping_ok(d["address"]) or any(tcp_ok(d["address"], p) for p in PORTAS_PC)
    if d["kind"] == "vnc":
        return vnc_online(d)
    portas = tvs.portas_da_tv(d)
    if any(tcp_ok(d["address"], p) for p in portas):
        return True
    # Smart TV no Wi-Fi às vezes demora a atender: antes de dizer que caiu, tenta um ping
    return d["kind"] == "tv" and ping_ok(d["address"])


_porta_vnc_em = {}  # id -> (hora do último teste na porta do VNC, resultado)


def vnc_online(d):
    """Painel com VNC está no ar? O UltraVNC conta cada conexão aberta e fechada sem login como tentativa
    falha e, com várias, bloqueia o PC da empresa ("Your connection has been rejected"). Por isso:
    1) se já existe uma conexão VNC viva com o painel (mural, capturas ou controle da central), está no ar;
    2) senão, ping e portas do Windows (445, 135, 3389), que não incomodam o VNC;
    3) só se nada disso responder, testa a porta do VNC, no máximo a cada 5 min."""
    i = d["id"]
    m = _murais.get(i)
    if (m and m.is_alive() and not m.falhou) or i in _sessoes or i in _em_controle:
        return True
    if ping_ok(d["address"]) or any(tcp_ok(d["address"], p) for p in (445, 135, 3389)):
        return True
    ant = _porta_vnc_em.get(i)
    if ant and time.time() - ant[0] < 300:
        return ant[1]
    ok = tcp_ok(d["address"], int(d.get("port") or 5900))
    _porta_vnc_em[i] = (time.time(), ok)
    return ok


def tem_tv(d):
    return bool(tvs.alvos(d))


def nome_tv(d, campo):
    return "TV 2" if campo == "2" else ("TV" if not d.get("tv2_address") else "TV 1")


def verificar(d):
    """Teste completo de um painel: (computador/TV responde?, [(campo, estado da TV, MAC)])."""
    try:
        ok = esta_online(d)
    except Exception:
        ok = False
    res = []
    try:
        for campo, host, marca, mac, _ in tvs.alvos(d):
            try:
                st, mac_novo = tvs.estado(host, marca)
            except Exception:
                st, mac_novo = "off", None
            if st == "off" and mac:
                novo = tvs.procurar_por_mac(mac, host, marca)  # mudou de IP? (no máximo a cada 10 min)
                if novo:
                    st, mac_novo = tvs.estado(novo, marca)
                    if st != "off":
                        trocar_ip_tv(d, campo, host, novo, marca)
                        host = novo
            if st != "off" and not mac_novo and not mac:
                mac_novo = (tvs.mac_lg(host) if marca == "lg" else None) or \
                    (tvs.mac_do_ip(host) if tvs.mesma_rede(host) else None)  # ARP só vale na mesma rede
            res.append((campo, st, mac_novo))
            if d["kind"] == "tv" and d.get("monitor_url") and st == "on" and hasattr(tvs, "app_na_frente"):
                d["_app"] = tvs.app_na_frente(host, marca)  # o navegador com a página está na tela?
    except Exception:
        pass  # problema na parte da TV não pode parar o teste do computador
    return ok, res


def trocar_ip_tv(d, campo, antigo, novo, marca):
    """Grava o IP novo da TV (na central e no registro que o laço usa) e avisa no histórico."""
    chave = "address" if d["kind"] == "tv" else f"tv{campo}_address"
    tvs.copiar_autorizacao(marca, antigo, novo)
    rest("PATCH", f"devices?id=eq.{d['id']}", json={chave: novo})
    for x in {id(d): d, id(dev_vivo(d)): dev_vivo(d)}.values():
        x[chave] = novo
    evento(d, "action", f"A {nome_tv(d, campo)} mudou de IP na rede ({antigo} → {novo}). "
                        "A central já passou a usar o IP novo.")
    log(f"[{d['name']}] {nome_tv(d, campo)} mudou de IP: {antigo} -> {novo}")


_pendente = {}  # mudança para pior ainda não confirmada: chave -> (valor, quantas vezes seguidas)


def confirmar_queda(chave, valor, atual, vezes=2):
    """Só aceita uma piora (caiu, TV sumiu da rede) depois de vê-la `vezes` testes seguidos.
    Um tropeço do Wi-Fi ou um ping perdido não vira alerta. A melhora vale na hora."""
    if valor == atual or atual is None:
        _pendente.pop(chave, None)
        return valor, False
    v, n = _pendente.get(chave, (None, 0))
    n = n + 1 if v == valor else 1
    if n >= vezes:
        _pendente.pop(chave, None)
        return valor, False
    _pendente[chave] = (valor, n)
    return atual, True  # ainda não confirmou: mantém o estado anterior e testa de novo logo


TEXTO_TV = {"on": "ligada", "standby": "desligada (em espera)", "off": "desligada ou fora da rede"}


def registrar_tv(d, campo, st, mac):
    """Grava a mudança de estado de uma TV e o MAC aprendido. Devolve True se mudou."""
    mud, k_st, k_mac = {}, f"tv{campo}_status", f"tv{campo}_mac"
    if k_st not in d:
        return False  # banco sem a coluna (SQL ainda não rodado)
    if st and st != d.get(k_st):
        mud[k_st] = st
        if d.get(k_st):  # na primeira leitura não há "mudança" para contar
            evento(d, "tv_" + st, f"{nome_tv(d, campo)} {TEXTO_TV[st]}")
    if mac and mac != d.get(k_mac):
        mud[k_mac] = mac
    if mud:
        rest("PATCH", f"devices?id=eq.{d['id']}", json=mud)
        d.update(mud)
    return k_st in mud


def check(d):
    ok, tvres = verificar(d)
    rest("PATCH", f"devices?id=eq.{d['id']}", json={"status": "online" if ok else "offline", "last_seen": now()})
    for campo, st, mac in tvres:
        registrar_tv(d, campo, st, mac)
    return ok


# ---------------- imagens ----------------
_ultima_imagem = {}  # id -> assinatura da última miniatura enviada


def _jpeg(img, tamanho, qualidade):
    im = img.copy()
    im.thumbnail(tamanho)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=qualidade, optimize=True)
    return buf.getvalue()


def _subir(nome, dados):
    r = requests.post(f"{URL}/storage/v1/object/screens/{nome}",
                      headers={**H, "Content-Type": "image/jpeg", "x-upsert": "true", "cache-control": "3600"},
                      data=dados, timeout=30)
    r.raise_for_status()


def enviar_imagem(d, png_path):
    """Envia a miniatura (mural) e a imagem grande (painel e ampliar).
    Se a tela não mudou desde o último envio, não envia nada e devolve False."""
    img = Image.open(png_path).convert("RGB")
    largo = img.width / max(1, img.height) > 2.4  # dois monitores lado a lado: guarda mais largura
    mini = _jpeg(img, (960, 270) if largo else (480, 270), 55)
    assinatura = hashlib.md5(mini).hexdigest()
    if _ultima_imagem.get(d["id"]) == assinatura:
        return False
    _subir(f"{d['id']}_t.jpg", mini)
    _subir(f"{d['id']}.jpg", _jpeg(img, (2560, 720) if largo else (1280, 720), 60))
    _ultima_imagem[d["id"]] = assinatura
    return True


# ---------------- tela de referência e trocas de janela ----------------
_assinatura = {}  # id -> assinatura da última captura analisada


def assinatura(img):
    """A tela reduzida a 32x18 pontos em cinza: muda pouco com números, muito com outra janela."""
    return img.convert("L").resize((32, 18), Image.BILINEAR).tobytes()


def diferenca(a, b):
    if not a or not b or len(a) != len(b):
        return 0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


# Comparação com a tela de referência. Painéis com números e células coloridas mudam o tempo todo, então
# o agente aprende quais pontos da tela variam quando ela está normal e compara só os que ficam parados
# (cabeçalho, menu lateral, fundo). Uma janela diferente muda justamente esses pontos.
_faixa = {}      # id -> {"min": bytearray, "max": bytearray, "n": capturas aprendidas, "ref": ref_hash}
_estranha = {}   # id -> hora em que a tela começou a parecer diferente
_normal = {}     # id -> hora em que a tela voltou a parecer normal
ESTRANHA_POR = float(os.environ.get("ESTRANHA_POR", 75))  # segundos seguidos diferente antes de acusar


def _fora_do_normal(d, sig):
    """Devolve (diferente?, aprender?) comparando a captura com a referência e com a variação aprendida."""
    ref = bytes.fromhex(d["ref_hash"])
    if len(ref) != len(sig):
        return False, False
    f = _faixa.get(d["id"])
    if not f or f["ref"] != d["ref_hash"]:
        f = _faixa[d["id"]] = {"min": bytearray(ref), "max": bytearray(ref), "n": 0, "ref": d["ref_hash"]}
    if f["n"] < 12:  # ainda aprendendo (uns 6 min): só acusa mudança grande na tela inteira
        return diferenca(ref, sig) > 34, True
    parados = [i for i in range(len(sig)) if f["max"][i] - f["min"][i] <= 24]
    if len(parados) < len(sig) * 0.12:  # tela quase toda dinâmica: compara tudo, com folga maior
        return diferenca(ref, sig) > 40, True
    fora = [max(0, sig[i] - (f["max"][i] + 10), (f["min"][i] - 10) - sig[i]) for i in parados]
    media = sum(fora) / len(fora)
    longe = sum(1 for x in fora if x > 25) / len(fora)
    return (media > 12 or longe > 0.35), True


def analisar(d, img):
    """Compara a captura com a anterior (troca de janela) e com a tela de referência."""
    sig = assinatura(img)
    ant = _assinatura.get(d["id"])
    _assinatura[d["id"]] = sig
    if ant and diferenca(ant, sig) > 30:
        evento(d, "screen_change", "A tela mudou bastante (troca de janela ou de página)", repetir_apos=180)
    if not d.get("ref_hash"):
        return sig
    diferente, pode_aprender = _fora_do_normal(d, sig)
    agora = time.time()
    if diferente:
        _normal.pop(d["id"], None)
        desde = _estranha.setdefault(d["id"], agora)
        if d.get("screen_ok") is not False and agora - desde >= ESTRANHA_POR:
            d["screen_ok"] = False
            rest("PATCH", f"devices?id=eq.{d['id']}", json={"screen_ok": False})
            evento(d, "screen_odd", f"Tela diferente da tela de referência há mais de {int(ESTRANHA_POR)} s")
        return sig
    _estranha.pop(d["id"], None)
    if pode_aprender and d.get("screen_ok") is not False:  # aprende a variação normal só com a tela normal
        f = _faixa[d["id"]]
        for i, v in enumerate(sig):
            if v < f["min"][i]:
                f["min"][i] = v
            elif v > f["max"][i]:
                f["max"][i] = v
        f["n"] += 1
    antes = d.get("screen_ok")
    if antes is not True:
        desde = _normal.setdefault(d["id"], agora)
        if antes is None or agora - desde >= 20:
            d["screen_ok"] = True
            _normal.pop(d["id"], None)
            rest("PATCH", f"devices?id=eq.{d['id']}", json={"screen_ok": True})
            if antes is False:
                evento(d, "screen_ok", "Tela voltou ao normal")
    return sig


WAKE_BLACK = os.environ.get("WAKE_BLACK", "1") != "0"  # tela preta: aperta Shift para acordar o monitor
_acordou = {}  # id -> hora do último "acordar"


def tela_preta(path):
    """True se a captura veio praticamente toda preta (monitor apagado, proteção de tela)."""
    try:
        px = sorted(Image.open(path).convert("L").resize((96, 54)).tobytes())
        # 98% dos pontos quase pretos: o cursor do mouse ou um relógio pequeno não atrapalham a detecção
        return px[int(len(px) * 0.98)] < 28 and sum(px) / len(px) < 12
    except Exception:
        return False


_dorminhocos = {}  # id -> hora do último "Shift" para manter o monitor acordado


def manter_acordado(devs):
    """Computadores que já apareceram com a tela apagada recebem um Shift a cada 4 min, para o monitor não dormir."""
    for d in devs:
        ult = _dorminhocos.get(d["id"])
        if ult is None or time.time() - ult < 240 or d["kind"] != "vnc" or d.get("status") != "online":
            continue
        _dorminhocos[d["id"]] = time.time()
        try:
            with trava(d["id"]):
                _acordar(d)
        except Exception:
            pass


def _acordar(d):
    if d["id"] in _sessoes:
        sessao_vnc(d).keyPress("shift")
        return
    from vncdotool import api
    c = api.connect(f"{d['address']}::{d.get('port') or 5900}", password=cofre.senha_vnc(d["name"], d["id"]), timeout=15)
    try:
        c.keyPress("shift")
    finally:
        c.disconnect()


def esvaziar(c):
    """Descarta respostas atrasadas que ficaram na fila da conexão VNC (depois de uma espera que passou do tempo)."""
    while True:
        try:
            c.queue.get_nowait()
        except Exception:
            return


_tentou_inc = {}
_preto_incremental = set()  # painéis cujo VNC só manda a imagem quando recebe pedidos "do que mudou"


def _pedir_mudancas(c, vezes=4, espera=1.5):
    """Faz o que um VNC normal faz: pede só o que mudou, algumas vezes. Alguns servidores só começam a
    copiar a tela de verdade quando recebem esse tipo de pedido; até lá, mandam preto."""
    antigo = c.timeout
    try:
        c.timeout = espera
        for _ in range(vezes):
            esvaziar(c)
            try:
                c.captureScreen(TMP, incremental=True)
            except TimeoutError:
                pass
            if not tela_preta(TMP):
                return True
        return False
    finally:
        c.timeout = antigo
        esvaziar(c)


def capturar(c, d):
    """Captura a tela. Se vier preta: pede as mudanças como um VNC normal; se continuar preta, aperta Shift
    (não digita nada) para acordar o monitor e tenta de novo."""
    esvaziar(c)
    c.captureScreen(TMP)
    if not WAKE_BLACK or not tela_preta(TMP):
        return
    ja = d["id"] in _preto_incremental
    # Se já tentou há pouco e não adiantou, não gasta tempo de novo a cada ciclo.
    if ja or time.time() - _tentou_inc.get(d["id"], 0) >= 300:
        _tentou_inc[d["id"]] = time.time()
        try:
            veio = _pedir_mudancas(c, vezes=2 if ja else 4)
        except Exception:
            veio = False
        if veio:
            if not ja:
                _preto_incremental.add(d["id"])
                evento(d, "screen_change", "A tela vinha preta; o agente passou a pedir só as partes que mudam, como faz o visualizador do VNC",
                       repetir_apos=3600)
            return
    if time.time() - _acordou.get(d["id"], 0) <= 20:
        return
    _acordou[d["id"]] = time.time()
    _dorminhocos[d["id"]] = time.time()  # daqui em diante, mantém esse monitor acordado
    try:
        c.keyPress("shift")
        time.sleep(1.5)
        esvaziar(c)
        c.captureScreen(TMP)
        if tela_preta(TMP):
            _pedir_mudancas(c, vezes=2)
    except Exception:
        return
    if tela_preta(TMP):
        evento(d, "error", "A tela continua preta mesmo depois de acordar o monitor. Confira se o "
                           "computador está bloqueado ou com o monitor desligado.", repetir_apos=3600)
    else:
        evento(d, "screen_change", "A tela estava apagada; o agente acordou o monitor", repetir_apos=3600)


def shot_vnc(d):
    from vncdotool import api
    pw = cofre.senha_vnc(d["name"], d["id"])
    c = api.connect(f"{d['address']}::{d.get('port') or 5900}", password=pw, timeout=20)
    try:
        capturar(c, d)
    finally:
        c.disconnect()
    analisar(d, Image.open(TMP))
    mudou = enviar_imagem(d, TMP)
    rest("PATCH", f"devices?id=eq.{d['id']}",
         json={**({"shot_at": now()} if mudou else {}), "last_seen": now(), "status": "online"})
    return "ok" if mudou else "ok (a tela não mudou desde a última imagem)"


def preview_tv(d):
    if not d.get("monitor_url"):
        raise RuntimeError("Cadastre o endereço da página deste painel para gerar a prévia."
                           if d["kind"] == "pc" else "Cadastre o endereço do monitoramento desta TV para gerar a prévia.")
    try:
        res = plataforma().capturar(d["monitor_url"], TMP, d["name"], d["id"])  # usa o login próprio do painel, se houver
    except RuntimeError:
        raise
    except Exception:
        plataforma().fechar()  # navegador travado: reabre na próxima
        raise
    if enviar_imagem(d, TMP):
        rest("PATCH", f"devices?id=eq.{d['id']}", json={"shot_at": now()})  # prévia não muda o status da TV
        return res
    return "ok (a página não mudou desde a última prévia)"


# ---------------- modo ao vivo (conexão VNC aberta enquanto alguém olha) ----------------
_sessoes = {}  # id -> [cliente, último uso]
# Os comandos rodam numa linha de execução própria (para não esperar capturas e prévias demoradas).
# Uma conexão VNC só pode ser usada por um de cada vez: cada painel tem a sua trava.
_travas, _trava_geral = {}, threading.Lock()


def trava(dev_id):
    with _trava_geral:
        return _travas.setdefault(dev_id, threading.RLock())


def com_trava(f):
    def envolta(d, *a, **k):
        with trava(d["id"]):
            return f(d, *a, **k)
    envolta.__name__ = f.__name__
    return envolta


def sessao_vnc(d):
    s = _sessoes.get(d["id"])
    if s:
        s[1] = time.time()
        return s[0]
    from vncdotool import api
    c = api.connect(f"{d['address']}::{d.get('port') or 5900}", password=cofre.senha_vnc(d["name"], d["id"]), timeout=10)
    _sessoes[d["id"]] = [c, time.time()]
    return c


def fechar_sessao(dev_id):
    s = _sessoes.pop(dev_id, None)
    if s:
        try:
            s[0].disconnect()
        except Exception:
            pass


_tamanho = {}  # id -> (largura, altura) da tela, para converter o clique sem capturar de novo


@com_trava
def captura_ao_vivo(d):
    try:
        capturar(sessao_vnc(d), d)
    except Exception:
        fechar_sessao(d["id"])  # conexão caiu: reabre na próxima
        raise
    img = Image.open(TMP)
    _tamanho[d["id"]] = img.size
    analisar(d, img)
    if enviar_imagem(d, TMP):
        rest("PATCH", f"devices?id=eq.{d['id']}", json={"shot_at": now(), "last_seen": now(), "status": "online"})


# ---------------- tempo real (janela Controlar aberta) ----------------
# A tela vai pelo Realtime do Supabase (canal privado "tela:<id>"), sem passar pelo Storage.
# Se o Realtime recusar, o agente volta a usar o caminho normal (imagem a cada 3 s).
_rt = {"modo": None, "falhou_em": 0}
_ultimo_rapido = {}  # id -> marca da última tela enviada pelo Realtime
_rt_igual = {}  # id -> hora do último aviso pelo Realtime
_storage_rapido = {}  # id -> hora do último envio ao Storage durante o tempo real


def _jpeg_rapido(img):
    """JPEG que cabe no limite de 256 KB do Realtime (já contando o base64)."""
    largo = img.width / max(1, img.height) > 2.4
    for tam, q in (((3200, 900) if largo else (1600, 900), 60), ((3200, 900) if largo else (1600, 900), 45),
                   ((2560, 720) if largo else (1280, 720), 45), ((1920, 540) if largo else (960, 540), 40)):
        dados = _jpeg(img, tam, q)
        if len(dados) < 175_000:
            return dados
    return dados


def transmitir(d, img):
    """Manda a tela pelo Realtime. Devolve False se o Realtime não aceitou."""
    if _rt["modo"] == "nao" and time.time() - _rt["falhou_em"] < 300:
        return False
    dados = _jpeg_rapido(img)
    return enviar_rt(d, "frame", {"img": base64.b64encode(dados).decode(), "w": img.width, "h": img.height, "t": now()})


def enviar_rt(d, evento_rt, payload):
    if _rt["modo"] == "nao" and time.time() - _rt["falhou_em"] < 300:
        return False
    topico = f"tela:{d['id']}"
    tentativas = [_rt["modo"]] if _rt["modo"] in ("lote", "unica") else ["lote", "unica"]
    for modo in tentativas:
        try:
            if modo == "lote":
                r = requests.post(f"{URL}/realtime/v1/api/broadcast", headers={**H, "Content-Type": "application/json"},
                                  json={"messages": [{"topic": topico, "event": evento_rt, "payload": payload, "private": True}]},
                                  timeout=10)
            else:
                r = requests.post(f"{URL}/realtime/v1/api/broadcast/{topico}/events/{evento_rt}?private=true",
                                  headers={**H, "Content-Type": "application/json"}, json=payload, timeout=10)
            if r.status_code < 300:
                if _rt["modo"] != modo:
                    log("Tempo real ligado: a tela do Controlar vai direto pelo Realtime.")
                _rt["modo"] = modo
                return True
            erro = f"{r.status_code} {r.text[:120]}"
        except Exception as e:
            erro = str(e)
    if _rt["modo"] != "nao":
        log(f"O Realtime recusou a tela ({erro}). O Controlar continua com uma imagem a cada {LIVE_EVERY:g} s.")
    _rt.update(modo="nao", falhou_em=time.time())
    return False


# ---------------- transmissão contínua (janela Controlar aberta) ----------------
# Uma segunda conexão VNC fica pedindo só o que mudou na tela. O VNC responde assim que algo muda
# (um clique, uma tecla, um número), e a tela nova sai na hora pelo Realtime. Os cliques e as teclas
# continuam pela primeira conexão.
class Transmissao(threading.Thread):
    def __init__(self, d):
        super().__init__(daemon=True)
        self.d, self.parar, self.falhou, self.ativa_em = dict(d), False, None, time.time()
        self.arq = os.path.join(TEMP, f"ao_vivo_{d['id'][:8]}.bmp")  # BMP: grava e lê bem mais rápido que PNG
        self.ultima, self.inteira_em = None, 0

    def run(self):
        from vncdotool import api
        d = self.d
        try:
            c = api.connect(f"{d['address']}::{d.get('port') or 5900}", password=cofre.senha_vnc(d["name"], d["id"]), timeout=20)
        except Exception as e:
            self.falhou = str(e) or type(e).__name__
            return
        try:
            c.captureScreen(self.arq)  # tela inteira na primeira vez
            self.enviar(primeira=True)
            c.timeout = 1.0  # depois, espera até 1 s por uma mudança
            while not self.parar:
                # Uma espera que passou do tempo pode deixar uma resposta atrasada na fila; ela é descartada,
                # para nunca ler o arquivo enquanto a próxima tela ainda está sendo gravada.
                while True:
                    try:
                        c.queue.get_nowait()
                    except Exception:
                        break
                try:
                    c.captureScreen(self.arq, incremental=True)
                except TimeoutError:
                    if _rt["modo"] != "nao" and time.time() - _rt_igual.get(d["id"], 0) >= 1:
                        _rt_igual[d["id"]] = time.time()
                        enviar_rt(d, "same", {"t": now()})
                    continue
                self.enviar()
        except Exception as e:
            self.falhou = str(e) or type(e).__name__
            _vnc_recusado(d, self.falhou)
        finally:
            try:
                c.timeout = 5
                c.disconnect()
            except Exception:
                pass
            try:
                os.remove(self.arq)  # a última tela não fica guardada depois do controle
            except OSError:
                pass

    def enviar(self, primeira=False):
        """Manda a tela inteira de 10 em 10 s (ou quando muda muito); no resto, só o pedaço que mudou."""
        d = self.d
        img = None
        for _ in range(3):
            try:
                img = Image.open(self.arq).convert("RGB")
                break
            except OSError:  # arquivo ainda sendo gravado: tenta de novo num instante
                time.sleep(0.05)
        if img is None:
            return  # pula esta tela; a próxima mudança manda de novo
        _tamanho[d["id"]] = img.size
        ant, ok = self.ultima, True
        caixa = None if (ant is None or ant.size != img.size) else ImageChops.difference(ant, img).getbbox()
        inteira = primeira or ant is None or ant.size != img.size or time.time() - self.inteira_em >= 10
        if not inteira and caixa is None:
            return  # nada mudou de verdade
        if not inteira:
            x0, y0, x1, y1 = caixa
            x0, y0, x1, y1 = max(0, x0 - 4), max(0, y0 - 4), min(img.width, x1 + 4), min(img.height, y1 + 4)
            if (x1 - x0) * (y1 - y0) > 0.45 * img.width * img.height:
                inteira = True
            else:
                b = io.BytesIO()
                img.crop((x0, y0, x1, y1)).save(b, "JPEG", quality=70, optimize=False)
                if b.tell() > 170_000:
                    inteira = True
                else:
                    ok = enviar_rt(d, "patch", {"img": base64.b64encode(b.getvalue()).decode(), "x": x0, "y": y0,
                                                "W": img.width, "H": img.height, "t": now()})
        if inteira:
            ok = transmitir(d, img)
            if ok:
                self.inteira_em = time.time()
        if ok:
            self.ultima = img
            _rt_igual[d["id"]] = time.time()
        elif _rt["modo"] == "nao":
            self.parar = True  # sem Realtime não adianta: volta para o modo de imagem a cada 3 s
            self.falhou = "Realtime indisponível"
            return
        if time.time() - _storage_rapido.get(d["id"], 0) >= 10:  # o mural continua vendo a tela
            _storage_rapido[d["id"]] = time.time()
            try:
                if enviar_imagem(d, self.arq):
                    rest("PATCH", f"devices?id=eq.{d['id']}", json={"shot_at": now(), "last_seen": now(), "status": "online"})
            except Exception:
                pass


_transmissoes = {}  # id -> Transmissao
_transmissao_falhou = {}  # id -> hora (não tenta de novo por 5 min; usa o modo antigo)


def transmissao(d):
    """Garante a transmissão contínua deste painel. Devolve False se ela não está disponível (usa o modo antigo)."""
    t = _transmissoes.get(d["id"])
    if t and t.is_alive():
        return True
    if t and t.falhou:
        log(f"[{d['name']}] transmissão contínua indisponível ({t.falhou}); usando uma imagem a cada {FAST_EVERY:g} s.")
        evento(d, "error", f"Tempo real indisponível agora ({t.falhou}); a central mostra uma imagem a cada "
                           f"{LIVE_EVERY:g} s.", repetir_apos=3600)
        _transmissao_falhou[d["id"]] = time.time()
        _transmissoes.pop(d["id"], None)
    if time.time() - _transmissao_falhou.get(d["id"], 0) < 60 or _rt["modo"] == "nao":
        return False
    t = Transmissao(d)
    _transmissoes[d["id"]] = t
    t.start()
    return True


def parar_transmissoes(ids_rapidos):
    for dev_id, t in list(_transmissoes.items()):
        if dev_id not in ids_rapidos:
            t.parar = True
            _transmissoes.pop(dev_id, None)


# ---------------- mural ao vivo (central aberta) ----------------
# Com alguém olhando a central, cada computador com VNC ganha uma conexão própria que pede só o que muda,
# como um visualizador VNC. A miniatura nova sai pelo Realtime (canal "mural") assim que a tela muda,
# no máximo a cada MURAL_PASSO s por painel. A cada SHOT_EVERY s a mesma imagem vai para o Storage
# (histórico, tela de referência e quem não recebe o Realtime). Fechou a central: as conexões fecham.
MURAL_VIVO = os.environ.get("MURAL_VIVO", "1") != "0"
MURAL_PASSO = float(os.environ.get("MURAL_PASSO", 2))
_murais = {}           # id -> MuralVivo
_mural_falhou = {}     # id -> hora da falha (espera 2 min para tentar de novo)
_mural_rt = {"ok": None, "falhou_em": 0}


def enviar_mural(d, jpeg, w, h):
    if _mural_rt["ok"] is False and time.time() - _mural_rt["falhou_em"] < 300:
        return False
    try:
        r = requests.post(f"{URL}/realtime/v1/api/broadcast", headers={**H, "Content-Type": "application/json"},
                          json={"messages": [{"topic": "mural", "event": "mini", "private": True, "payload": {
                              "id": d["id"], "img": base64.b64encode(jpeg).decode(), "w": w, "h": h, "t": now()}}]},
                          timeout=10)
        ok, erro = r.status_code < 300, f"{r.status_code} {r.text[:120]}"
    except Exception as e:
        ok, erro = False, str(e)
    if ok and _mural_rt["ok"] is not True:
        log("Mural ao vivo ligado: as miniaturas vão pelo Realtime assim que a tela muda.")
    if not ok and _mural_rt["ok"] is not False:
        log(f"O Realtime recusou o mural ao vivo ({erro}). O mural segue com imagem do Storage a cada {SHOT_EVERY} s.")
        _mural_rt["falhou_em"] = time.time()
    _mural_rt["ok"] = ok
    return ok


class MuralVivo(threading.Thread):
    def __init__(self, d):
        super().__init__(daemon=True)
        self.d, self.parar, self.falhou = dict(d), False, None
        self.arq = os.path.join(TEMP, f"mural_{d['id'][:8]}.bmp")
        self.mini_ant, self.envio_em, self.storage_em, self.mudou = None, 0.0, 0.0, False
        # rapido: alguém com este painel aberto como administrador -> tempo real (tela inteira ou só o pedaço
        # que mudou) pelo canal do painel, pela mesma conexão. olhado: painel aberto -> Storage a cada LIVE_EVERY s.
        self.rapido, self.olhado = False, False
        self.tx = Transmissao(d)   # só reaproveita a lógica de envio; a linha de execução dela não é iniciada
        self.tx.arq = self.arq
        self.rt_em = 0.0

    def run(self):
        from vncdotool import api
        d = self.d
        try:
            c = api.connect(f"{d['address']}::{d.get('port') or 5900}", password=cofre.senha_vnc(d["name"], d["id"]), timeout=15)
        except Exception as e:
            self.falhou = str(e) or type(e).__name__
            _vnc_recusado(d, self.falhou)
            return
        try:
            c.captureScreen(self.arq)
            _vnc_ok(d["id"])
            self.processar(forcar=True)
            while not self.parar:
                c.timeout = 0.5 if self.rapido else 2.0
                esvaziar(c)
                mudou_agora = False
                try:
                    c.captureScreen(self.arq, incremental=True)  # volta assim que algo muda
                    self.mudou = mudou_agora = True
                except TimeoutError:
                    pass
                if self.parar:
                    break
                if self.rapido and _rt["modo"] != "nao" and (mudou_agora or time.time() - self.rt_em >= 10):
                    self.rt_em = time.time()
                    try:
                        self.tx.enviar(primeira=self.tx.ultima is None)
                    except Exception:
                        pass
                guardar = LIVE_EVERY if self.olhado else SHOT_EVERY
                if (self.mudou and time.time() - self.envio_em >= MURAL_PASSO) or time.time() - self.storage_em >= guardar:
                    self.processar()
                falta = MURAL_PASSO - (time.time() - self.envio_em)
                if self.mudou and falta > 0 and not self.rapido:
                    time.sleep(falta)  # limita a uma miniatura a cada MURAL_PASSO s
        except Exception as e:
            self.falhou = str(e) or type(e).__name__
        finally:
            try:
                c.timeout = 5
                c.disconnect()
            except Exception:
                pass
            try:
                os.remove(self.arq)
            except OSError:
                pass

    def processar(self, forcar=False):
        d = self.d
        img = None
        for _ in range(3):
            try:
                img = Image.open(self.arq).convert("RGB")
                break
            except OSError:
                time.sleep(0.05)
        if img is None:
            return
        self.mudou = False
        if tela_preta(self.arq):
            return  # tela apagada: o laço principal cuida de acordar o monitor
        largo = img.width / max(1, img.height) > 2.4
        mini = _jpeg(img, (960, 270) if largo else (480, 270), 62)
        if forcar or mini != self.mini_ant:
            self.envio_em = time.time()
            if enviar_mural(d, mini, img.width, img.height):
                self.mini_ant = mini
        if forcar or time.time() - self.storage_em >= (LIVE_EVERY if self.olhado else SHOT_EVERY):
            self.storage_em = time.time()
            try:
                vivo = dev_vivo(d)
                analisar(vivo, img)
                mudou = enviar_imagem(d, self.arq)
                rest("PATCH", f"devices?id=eq.{d['id']}",
                     json={**({"shot_at": now()} if mudou else {}), "last_seen": now(), "status": "online"})
            except Exception as e:
                log(f"[{d['name']}] mural ao vivo: não consegui guardar a imagem ({e})")


_vnc_pausa = {}     # id -> até quando não abrir conexões novas (o VNC recusou)
_vnc_recusas = {}   # id -> recusas seguidas (a pausa cresce: 2, 5, 10, 15 min)
PAUSAS_VNC = (120, 300, 600, 900)


def _vnc_recusado(d, motivo):
    """O UltraVNC recusa quem conecta demais ("Your connection has been rejected"). Insistir piora: cada
    tentativa durante o bloqueio pode estender o bloqueio. Então o agente para de conectar por um tempo
    que cresce a cada recusa seguida."""
    t = motivo.lower()
    if "rejected" in t or "refused" in t or "timeout while waiting" in t:
        n = _vnc_recusas.get(d["id"], 0)
        _vnc_recusas[d["id"]] = n + 1
        espera = PAUSAS_VNC[min(n, len(PAUSAS_VNC) - 1)]
        _vnc_pausa[d["id"]] = time.time() + espera
        log(f"[{d['name']}] o VNC do painel recusou a conexão (bloqueio do UltraVNC por excesso de conexões); "
            f"o agente fica {espera // 60} min sem conectar nele.")


def _vnc_ok(dev_id):
    _vnc_pausa.pop(dev_id, None)
    _vnc_recusas.pop(dev_id, None)


_em_controle = {}  # id -> quantas janelas "Controlar" (VNC direto da central) estão abertas neste painel


def vnc_em_pausa(dev_id):
    """True se o agente não deve abrir conexão VNC com este painel agora: o VNC pediu um tempo, ou a central
    está controlando o painel pelo VNC direto (uma conexão só por computador)."""
    return time.time() < _vnc_pausa.get(dev_id, 0) or dev_id in _em_controle


def liberar_para_central(d):
    """Antes do VNC direto da central entrar: fecha a conexão do mural ao vivo e a de capturas deste painel."""
    _em_controle[d["id"]] = _em_controle.get(d["id"], 0) + 1
    m = _murais.pop(d["id"], None)
    if m:
        m.parar = True
        m.join(4)
    t = trava(d["id"])
    if t.acquire(timeout=6):  # não segura o VNC direto se uma captura demorar: a sessão fecha mesmo assim
        try:
            fechar_sessao(d["id"])
        except Exception:
            pass
        finally:
            t.release()
    else:
        fechar_sessao(d["id"])


def devolver_da_central(d):
    n = _em_controle.get(d["id"], 0) - 1
    if n > 0:
        _em_controle[d["id"]] = n
    else:
        _em_controle.pop(d["id"], None)


def mural_ativo(dev_id):
    """True se o mural ao vivo deste painel está guardando as imagens (tela apagada não conta: aí o laço
    principal volta a capturar e acorda o monitor)."""
    m = _murais.get(dev_id)
    return bool(m and m.is_alive() and time.time() - m.storage_em < 2 * SHOT_EVERY + 10)


def mural_vivo(dev_id):
    m = _murais.get(dev_id)
    return m if (m and m.is_alive()) else None


def atualizar_mural(devs, aberta, rapidos=(), olhados=()):
    """Liga uma conexão de mural ao vivo para cada computador com VNC no ar enquanto a central está aberta.
    Essa conexão também faz o tempo real e as imagens do painel aberto: uma conexão só por computador."""
    querem = set()
    if MURAL_VIVO and aberta:
        querem = {d["id"] for d in devs if d["kind"] == "vnc" and d.get("enabled") and d.get("status") == "online"
                  and tem_senha(d)}
    for dev_id, m in list(_murais.items()):
        if dev_id not in querem or not m.is_alive():
            if not m.is_alive() and m.falhou:
                _mural_falhou[dev_id] = time.time()
                log(f"[{m.d['name']}] mural ao vivo indisponível ({m.falhou}).")
            m.parar = True
            _murais.pop(dev_id, None)
    for d in devs:
        if d["id"] in querem and d["id"] not in _murais and time.time() - _mural_falhou.get(d["id"], 0) > 120 \
                and not vnc_em_pausa(d["id"]):
            m = MuralVivo(d)
            _murais[d["id"]] = m
            m.start()
    for dev_id, m in _murais.items():
        m.rapido, m.olhado = dev_id in rapidos, dev_id in olhados


@com_trava
def captura_rapida(d):
    try:
        capturar(sessao_vnc(d), d)
    except Exception:
        fechar_sessao(d["id"])
        raise
    img = Image.open(TMP).convert("RGB")
    _tamanho[d["id"]] = img.size
    analisar(d, img)
    # qualquer mudança visível (um número, o cursor) manda uma tela nova
    marca = hashlib.md5(img.resize((240, 135)).tobytes()).hexdigest()
    if _ultimo_rapido.get(d["id"]) != marca:
        if transmitir(d, img):
            _ultimo_rapido[d["id"]] = marca
            _rt_igual[d["id"]] = time.time()
    elif time.time() - _rt_igual.get(d["id"], 0) >= 1:  # tela parada: só avisa que continua igual (quase sem tráfego)
        _rt_igual[d["id"]] = time.time()
        enviar_rt(d, "same", {"t": now()})
    # o mural e o painel lateral continuam vendo a tela: a cada 10 s, ou a cada 3 s se o Realtime falhou
    intervalo = LIVE_EVERY if _rt["modo"] == "nao" else 10
    if time.time() - _storage_rapido.get(d["id"], 0) >= intervalo:
        _storage_rapido[d["id"]] = time.time()
        if enviar_imagem(d, TMP):
            rest("PATCH", f"devices?id=eq.{d['id']}", json={"shot_at": now(), "last_seen": now(), "status": "online"})


_avisou_sem_senha = set()


def tem_senha(d):
    """Sem senha VNC a peça de VNC fica 20 s esperando antes de desistir; melhor nem tentar."""
    if cofre.senha_vnc(d["name"], d["id"]):
        _avisou_sem_senha.discard(d["id"])
        return True
    if d["id"] not in _avisou_sem_senha:
        _avisou_sem_senha.add(d["id"])
        log(f"[{d['name']}] sem senha VNC: cadastre pela central (Editar › Senha do VNC) para ver a tela.")
    return False


_assistidos_cache = {"t": 0, "linhas": []}


def assistidos(devs):
    """Computadores com VNC que alguém está olhando agora na central: [(painel, controlando?)]."""
    if time.time() - _assistidos_cache["t"] >= 1.5:
        _assistidos_cache["t"] = time.time()
        try:
            _assistidos_cache["linhas"] = rest("GET", f"live_watch?select=device_id,fast&until=gt.{now()}") or []
        except Exception:
            try:  # banco ainda sem a coluna "fast" (SQL de 01/12 não rodado)
                _assistidos_cache["linhas"] = [{**x, "fast": False} for x in
                                               rest("GET", f"live_watch?select=device_id&until=gt.{now()}") or []]
            except Exception:
                _assistidos_cache["linhas"] = []
    rapido = {x["device_id"]: bool(x.get("fast")) for x in _assistidos_cache["linhas"]}
    _previas_olhadas.clear()
    _previas_olhadas.update(d["id"] for d in devs if d["id"] in rapido and d["kind"] in ("tv", "pc"))
    return [(d, rapido[d["id"]]) for d in devs if d["id"] in rapido and d["kind"] == "vnc"]


_previas_olhadas = set()  # Smart TVs e PCs sem VNC abertos na central agora: prévia a cada PREVIA_OLHADA s
PREVIA_OLHADA = 25


_rapidos = set()  # ids com a janela Controlar aberta agora


# ---------------- controle remoto (computador com VNC) ----------------
TECLAS = {"enter", "esc", "tab", "bsp", "del", "f5", "f11", "alt-tab", "alt-f4", "super",
          "up", "down", "left", "right", "pgup", "pgdn", "home", "end", "ctrl-r"}


def _tecla_texto(c, ch):
    """Digita um caractere. Letras comuns e acentos do português vão direto;
    outros símbolos usam o código Unicode do VNC (registrado como um nome de tecla)."""
    code = ord(ch)
    if code <= 0xFF:
        c.keyPress(ch)
        return
    from vncdotool.client import KEYMAP
    nome = f"uni{code:x}"
    KEYMAP.setdefault(nome, 0x01000000 + code)
    c.keyPress(nome)


@com_trava
def controlar(d, acao, p):
    """Executa um clique, um texto ou uma tecla pelo VNC e devolve a tela nova."""
    if d["kind"] != "vnc":
        raise RuntimeError("O controle só funciona em computadores com VNC.")
    from vncdotool import api
    if not cofre.senha_vnc(d["name"], d["id"]):  # sem senha o VNC fica 20 s esperando antes de recusar
        raise RuntimeError("Este computador ainda não tem a senha do VNC no PC da empresa (Editar › Senha do VNC).")
    p = p or {}
    reaproveitada = d["id"] in _sessoes or d["id"] in _rapidos  # Controlar aberto: conexão fica aberta
    c = sessao_vnc(d) if reaproveitada else api.connect(
        f"{d['address']}::{d.get('port') or 5900}", password=cofre.senha_vnc(d["name"], d["id"]), timeout=10)
    try:
        if acao == "click":
            if reaproveitada and d["id"] in _tamanho:
                w, h = _tamanho[d["id"]]
            else:
                c.captureScreen(TMP)  # para saber o tamanho real da tela
                w, h = Image.open(TMP).size
                _tamanho[d["id"]] = (w, h)
            x = int(max(0.0, min(1.0, float(p.get("x", 0)))) * (w - 1))
            y = int(max(0.0, min(1.0, float(p.get("y", 0)))) * (h - 1))
            botao = 3 if p.get("button") == "right" else 1
            c.mouseMove(x, y)
            time.sleep(0.05)
            c.mousePress(botao)
            if p.get("double"):
                time.sleep(0.08)
                c.mousePress(botao)
        elif acao == "type":
            texto = str(p.get("text", "")).replace("\r", "").replace("\n", "")[:500]
            for ch in texto:
                _tecla_texto(c, ch)
            if p.get("enter"):
                c.keyPress("enter")
        elif acao == "key":
            k = str(p.get("key", ""))
            if k not in TECLAS:
                raise RuntimeError("Tecla não permitida.")
            c.keyPress(k)
        if reaproveitada and d["id"] in _rapidos:
            return "ok"  # a tela nova vai pelo tempo real logo em seguida
        time.sleep(1.0 if reaproveitada else 1.2)  # tempo para a tela reagir
        c.captureScreen(TMP)
    except Exception:
        if reaproveitada:
            fechar_sessao(d["id"])
        raise
    finally:
        if not reaproveitada:
            c.disconnect()
    mudou = enviar_imagem(d, TMP)
    rest("PATCH", f"devices?id=eq.{d['id']}",
         json={**({"shot_at": now()} if mudou else {}), "last_seen": now(), "status": "online"})
    return "ok" if mudou else "ok (a tela não mudou)"


_ultimo_controle = 0.0
_olhando = {"t": 0.0}  # última vez que alguém estava com a central aberta olhando um painel


def shot(d):
    return shot_vnc(d) if d["kind"] == "vnc" else preview_tv(d)  # tv e pc: prévia da página


def abrir_tv(d):
    if d["kind"] != "tv":
        raise RuntimeError("Este painel não é uma Smart TV.")
    return tvs.abrir(d, d.get("monitor_url"))


def ligar_tv(d):
    lista = tvs.alvos(d)
    if not lista:
        raise RuntimeError("Cadastre o IP da TV deste painel em Editar.")
    partes = []
    for campo, host, marca, mac, _ in lista:
        if not mac:
            mac = (tvs.mac_lg(host) if marca == "lg" else None) or (tvs.mac_do_ip(host) if tvs.mesma_rede(host) else None)
            if mac:
                rest("PATCH", f"devices?id=eq.{d['id']}", json={f"tv{campo}_mac": mac})
                d[f"tv{campo}_mac"] = mac
        try:
            res = tvs.ligar(host, marca, mac)
            if not res.startswith("A TV já") and not tvs.mesma_rede(host):
                res += f" Atenção: a TV ({host}) está em outra faixa de rede que o PC da empresa; o sinal pode não chegar."
        except Exception as e:
            if len(lista) == 1:
                raise
            res = f"não deu certo ({e})"
        partes.append(res if len(lista) == 1 else f"{nome_tv(d, campo)}: {res}")
    if all(p.endswith("já está ligada.") for p in partes):
        return " ".join(partes)
    insistir_ligar(d)
    return " ".join(partes) + " O agente continua tentando por até 3 minutos e avisa no histórico se ela não ligar."


_insistindo = {}  # id do painel -> thread que está insistindo para a TV ligar
INSISTIR_POR = int(os.environ.get("INSISTIR_POR", 180))  # segundos tentando ligar a TV


def insistir_ligar(d):
    """Continua mandando o sinal de ligar (a cada 10 s) até a TV ligar ou o tempo acabar, sem travar o agente."""
    th = _insistindo.get(d["id"])
    if th and th.is_alive():
        return
    th = threading.Thread(target=_insistir, args=(dict(d),), daemon=True)
    _insistindo[d["id"]] = th
    th.start()


def dev_vivo(d):
    """O registro do painel que o laço principal usa (para a central e o laço verem a mesma situação)."""
    for x in _compart.get("devs_all") or []:
        if x["id"] == d["id"]:
            return x
    return d


def avisar_tv(d, campo, st, mac=None):
    """Grava na hora a situação nova da TV, sem esperar o próximo teste (a central muda em 1 a 2 s)."""
    try:
        registrar_tv(dev_vivo(d), campo, st, mac)
    except Exception as e:
        log(f"[{d['name']}] não consegui gravar a situação da TV: {e}")


def _insistir(d):
    """Depois do sinal de ligar: confere aos 3, 6 e 10 s e depois a cada 10 s. Nos primeiros 30 s repete o
    sinal a cada conferida (a placa Wi-Fi da TV às vezes perde os primeiros pacotes)."""
    inicio, faltam = time.time(), [a for a in tvs.alvos(d)]
    esperas = iter([3, 3, 4])
    while faltam and time.time() - inicio < INSISTIR_POR:
        time.sleep(next(esperas, 10))
        resto = []
        for campo, host, marca, mac, porta in faltam:
            try:
                st, m = tvs.estado(host, marca)
                mac = mac or m
                if st == "on":
                    avisar_tv(d, campo, "on", m)
                    continue
                resto.append((campo, host, marca, mac, porta))
                if mac or st == "standby":
                    tvs.ligar(host, marca, mac, st)
            except Exception as e:
                log(f"[{d['name']}] insistindo para ligar {nome_tv(d, campo)}: {e}")
        faltam = resto
    if not faltam:
        log(f"[{d['name']}] TV ligou ({int(time.time() - inicio)} s).")
        return
    for campo, host, marca, mac, _ in faltam:
        try:
            evento(d, "error", f"{nome_tv(d, campo)} não ligou depois de {INSISTIR_POR // 60} minutos tentando. "
                               + tvs.por_que_nao_ligou(host, marca, mac), repetir_apos=600)
        except Exception:
            pass


def desligar_tv(d):
    lista = tvs.alvos(d)
    if not lista:
        raise RuntimeError("Cadastre o IP da TV deste painel em Editar.")
    partes = []
    for campo, host, marca, _, porta in lista:
        try:
            res = tvs.desligar(host, marca, porta)
            if "já está" not in res:
                try:
                    avisar_tv(d, campo, tvs.estado(host, marca)[0])
                except Exception:
                    pass
        except Exception as e:
            if len(lista) == 1:
                raise
            res = f"não deu certo ({e})"
        partes.append(res if len(lista) == 1 else f"{nome_tv(d, campo)}: {res}")
    return " ".join(partes)


@com_trava
def marcar_referencia(d):
    if d["kind"] != "vnc":
        raise RuntimeError("A tela de referência é só para computadores com VNC.")
    if d["id"] in _sessoes:
        sessao_vnc(d).captureScreen(TMP)
    else:
        shot_vnc(d)
    sig = assinatura(Image.open(TMP))
    rest("PATCH", f"devices?id=eq.{d['id']}", json={"ref_hash": sig.hex(), "screen_ok": True})
    d.update(ref_hash=sig.hex(), screen_ok=True)
    return "Tela de referência marcada."


# ---------------- atualização automática do agente ----------------
# A central publica agent/versao.json com o código (sha256) de cada arquivo. Se algum mudou, o agente baixa,
# confere o código, troca os arquivos e reinicia sozinho (o INICIAR_AGENTE.bat abre de novo na hora).
ARQUIVOS_AGENTE = ("agent.py", "tvs.py", "cofre.py", "plataforma.py", "ponte.py", "requirements.txt")
_atualizacao = {"t": time.time() - 240, "avisou": False, "erro": None, "ok": False}  # 1ª conferência 1 min depois de abrir


def _aviso_atualizacao(msg):
    _atualizacao["erro_agora"] = msg  # vai para a central também
    if _atualizacao["erro"] != msg:  # o mesmo problema só aparece uma vez
        _atualizacao["erro"] = msg
        log(msg)


def _sha(caminho):
    try:
        with open(caminho, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return None


def atualizar_agente():
    """Confere a cada 5 min se há versão nova na central. Devolve True se trocou arquivos (é preciso reiniciar).
    O resultado vai para a central (agent_keys.update_msg), que mostra o aviso para quem estiver olhando."""
    if time.time() - _atualizacao["t"] < 300:
        return False
    _atualizacao["t"] = time.time()
    _atualizacao["erro_agora"] = None
    try:
        return _atualizar_agente()
    finally:
        publicar_estado_agente(_atualizacao.get("erro_agora"))


def publicar_estado_agente(msg=None, inicio=False):
    """Conta para a central a versão deste agente e o resultado da última conferência de atualização."""
    dados = {"agent_version": VERSAO_AGENTE, "update_msg": msg, "update_checked_at": now()}
    if inicio:
        dados["agent_started_at"] = now()
    try:
        rest("PATCH", "agent_keys?id=eq.1", json=dados)
    except Exception as e:
        if not _atualizacao.get("avisou_sql"):
            _atualizacao["avisou_sql"] = True
            log(f"A central ainda não mostra a versão do agente (rode o supabase/atualizacao_03-12.sql): {e}")


def publicar_tunel(url):
    """Grava os caminhos até a ponte do VNC (JSON: túnel, IPs na rede da empresa, portas)."""
    try:
        rest("PATCH", "agent_keys?id=eq.1", json={"vnc_url": url, "vnc_url_at": now()})
    except Exception as e:
        log(f"Não consegui gravar o endereço do VNC na central (rode o supabase/atualizacao_11-12.sql): {e}")


def ligar_vnc_na_central():
    """VNC de verdade dentro da central: ponte local + túnel rápido da Cloudflare (ver ponte.py)."""
    if os.environ.get("VNC_NAVEGADOR", "1") == "0":
        return
    try:
        import ponte
    except ImportError:
        log("VNC na central: o arquivo ponte.py ainda não chegou; ele vem na próxima atualização automática.")
        return

    def evento_seguro(d, tipo, msg):
        threading.Thread(target=evento, args=(d, tipo, msg), daemon=True).start()
    ponte.iniciar(URL, H, lambda: _compart.get("devs_all") or [], lambda d: cofre.senha_vnc(d["name"], d["id"]),
                  log, evento_seguro, publicar_tunel, liberar_para_central, devolver_da_central)


def _atualizar_agente():
    if not SITE_URL:
        if not _atualizacao["avisou"]:
            _atualizacao["avisou"] = True
            log("Dica: coloque SITE_URL=https://endereço-da-central no .env para o agente se atualizar sozinho.")
        _atualizacao["erro_agora"] = "Falta o SITE_URL no .env do PC da empresa; sem ele o agente não se atualiza sozinho."
        return False
    if not (SITE_URL.startswith("https://") or SITE_URL.startswith("http://127.0.0.1")):
        _aviso_atualizacao(f"Atualização: o SITE_URL do .env precisa começar com https:// (está: {SITE_URL}).")
        return False
    url = f"{SITE_URL}/agent/versao.json"
    try:
        r = requests.get(url, params={"t": int(time.time())}, timeout=20)
        if r.status_code != 200:
            _aviso_atualizacao(f"Atualização: {url} respondeu {r.status_code}. Confira se a pasta agent (com o versao.json) "
                               "está no GitHub e se o SITE_URL é o endereço da central.")
            return False
        info = r.json()
    except ValueError:
        _aviso_atualizacao(f"Atualização: {url} não devolveu o versao.json (confira o SITE_URL no .env).")
        return False
    except Exception as e:
        _aviso_atualizacao(f"Atualização: não consegui abrir {url} ({type(e).__name__}).")
        return False
    novos = {}
    for nome, sha in (info.get("arquivos") or {}).items():
        if nome not in ARQUIVOS_AGENTE or _sha(os.path.join(HERE, nome)) == sha:
            continue
        try:
            dados = requests.get(f"{SITE_URL}/agent/{nome}", params={"t": int(time.time())}, timeout=30).content
        except Exception:
            return False
        if hashlib.sha256(dados).hexdigest() != sha:
            log(f"Atualização: {nome} chegou diferente do esperado; tento de novo mais tarde.")
            return False
        novos[nome] = dados
    if not novos:
        if not _atualizacao["ok"]:
            _atualizacao["ok"] = True
            log(f"Atualização automática ligada: o agente já está na versão mais nova ({info.get('versao', '?')}).")
        _atualizacao["erro"] = None
        return False
    for nome, dados in novos.items():
        destino = os.path.join(HERE, nome)
        with open(destino + ".novo", "wb") as f:
            f.write(dados)
        if os.path.exists(destino):
            os.replace(destino, destino + ".anterior")  # guarda a versão anterior, por segurança
        os.replace(destino + ".novo", destino)
    log(f"Agente atualizado para a versão {info.get('versao', '?')} ({', '.join(novos)}). Reiniciando...")
    _atualizacao["erro_agora"] = None
    return True


# ---------------- Smart TV: a página continua na tela? ----------------
_reaberta = {}  # id -> hora da última reabertura automática


_sem_confianca, _tentativas_pag = {}, {}


def conferir_pagina_tv(d):
    """Para a Smart TV, screen_ok indica se o navegador com a página está na tela (null = a TV não informa).
    Com "Abrir a página sozinho" marcado, reabre a página quando a TV sai dela (no máximo a cada 5 min)."""
    app = d.pop("_app", None)
    if d["kind"] != "tv" or "screen_ok" not in d:
        return
    novo = None if (app is None or d.get("tv_status") != "on") else (app == "browser")
    if time.time() < _sem_confianca.get(d["id"], 0):
        novo = None  # esta TV diz que a página não está na tela mesmo logo depois de abri-la: não acusa
    if novo is False and d.get("screen_ok") is not False:
        # só acusa depois de ver duas vezes seguidas (dá tempo de a página abrir quando a TV acaba de ligar)
        _, ainda = confirmar_queda((d["id"], "pagina"), False, True)
        if ainda:
            novo = d.get("screen_ok")
    elif novo is not False:
        _pendente.pop((d["id"], "pagina"), None)
    if novo != d.get("screen_ok"):
        if novo is False:
            evento(d, "screen_odd", "A TV saiu da página do painel (outro app ou entrada HDMI na tela)")
        elif novo is True and d.get("screen_ok") is False:
            evento(d, "screen_ok", "A TV voltou para a página do painel")
        d["screen_ok"] = novo
        rest("PATCH", f"devices?id=eq.{d['id']}", json={"screen_ok": novo})
    if novo is False and d.get("auto_open") and time.time() - _reaberta.get(d["id"], 0) > 300:
        _reaberta[d["id"]] = time.time()
        _tentativas_pag.setdefault(d["id"], []).append(time.time())
        recentes = [x for x in _tentativas_pag[d["id"]] if time.time() - x < 1200]
        _tentativas_pag[d["id"]] = recentes
        if len(recentes) >= 3:  # reabriu 3 vezes em 20 min e a TV continua dizendo que saiu: ela não informa direito
            _sem_confianca[d["id"]] = time.time() + 6 * 3600
            _tentativas_pag.pop(d["id"], None)
            d["screen_ok"] = None
            rest("PATCH", f"devices?id=eq.{d['id']}", json={"screen_ok": None})
            evento(d, "action", "A TV continua dizendo que saiu da página mesmo logo depois de a página ser aberta. "
                                "A central vai parar de acusar \"TV fora da página\" para ela pelas próximas 6 horas.")
            return
        try:
            abrir_tv(d)
            evento(d, "action", "Correção automática: reabriu a página na TV")
        except Exception as e:
            evento(d, "error", f"Correção automática não conseguiu reabrir a página na TV: {e}", repetir_apos=3600)


# ---------------- correção automática da tela ----------------
# Painel com "Corrigir sozinho" ligado e tela diferente da referência:
# 1 min depois aperta F5; 3 min depois reabre a página do painel (se cadastrada); 6 min depois desiste e avisa.
_cura = {}  # id -> {"desde": hora, "passo": 0..3}


@com_trava
def _teclas_vnc(d, acao):
    if d["id"] in _sessoes:
        acao(sessao_vnc(d))
        return
    from vncdotool import api
    c = api.connect(f"{d['address']}::{d.get('port') or 5900}", password=cofre.senha_vnc(d["name"], d["id"]), timeout=20)
    try:
        acao(c)
    finally:
        c.disconnect()


def corrigir_telas(devs):
    for d in devs:
        precisa = d.get("auto_fix") and d["kind"] == "vnc" and d.get("screen_ok") is False and d.get("status") == "online"
        if not precisa:
            if d["id"] in _cura and d.get("screen_ok") is True:
                evento(d, "action", "Correção automática resolveu: a tela voltou ao normal")
            _cura.pop(d["id"], None)
            continue
        c = _cura.setdefault(d["id"], {"desde": time.time(), "passo": 0})
        passou = time.time() - c["desde"]
        try:
            if c["passo"] == 0 and passou >= 60:
                c["passo"] = 1
                _teclas_vnc(d, lambda v: v.keyPress("f5"))
                evento(d, "action", "Correção automática: apertou F5 para recarregar a página")
            elif c["passo"] == 1 and passou >= 180:
                c["passo"] = 2
                url = d.get("monitor_url")
                if url and url.lower().startswith(("http://", "https://")):
                    def reabrir(v):
                        v.keyPress("super-r")
                        time.sleep(1.0)
                        for ch in url:
                            _tecla_texto(v, ch)
                        v.keyPress("enter")
                    _teclas_vnc(d, reabrir)
                    evento(d, "action", "Correção automática: reabriu a página do painel")
                else:
                    _teclas_vnc(d, lambda v: v.keyPress("f5"))
                    evento(d, "action", "Correção automática: apertou F5 de novo (cadastre a página do painel para ela poder reabrir)")
            elif c["passo"] == 2 and passou >= 360:
                c["passo"] = 3
                evento(d, "error", "Correção automática não resolveu. Abra o Controlar para ver o que aconteceu.")
        except Exception as e:
            evento(d, "error", f"Correção automática não conseguiu mexer no computador: {e}", repetir_apos=3600)


# ---------------- horário automático das TVs ----------------
_horario = {"t": 0, "cfg": None, "feito": {}}
_religar = {}  # id -> [tentativas, hora da próxima]


def plano_do_dia(cfg, data_iso, dia_semana):
    """Horários de hoje (TVs › Horário automático): data específica > toda semana neste dia > horário normal.
    Devolve {"on": "HH:MM", "off": "HH:MM"}, ou {} se as TVs não ligam hoje."""
    excs = cfg.get("tv_excecoes") or []
    # uma data específica vale mais que uma regra de toda semana, que vale mais que o horário normal
    for ex in [e for e in excs if e.get("data") == data_iso] + [e for e in excs if e.get("semana") == dia_semana]:
        return {} if ex.get("folga") else {"on": ex.get("on"), "off": ex.get("off")}
    dias = {int(x) for x in (cfg.get("tv_days") or "").split(",") if x.strip().isdigit()}
    return {"on": cfg.get("tv_on_at"), "off": cfg.get("tv_off_at")} if dia_semana in dias else {}


def horario_automatico(devs):
    """Liga e desliga todas as TVs no horário marcado na central (TVs › Horário automático)."""
    if time.time() - _horario["t"] >= 60:
        _horario["t"] = time.time()
        try:
            linhas = rest("GET", "settings?id=eq.1&select=*") or []
            _horario["cfg"] = linhas[0] if linhas else None
        except Exception:
            _horario["cfg"] = None
    cfg = _horario["cfg"]
    if cfg and cfg.get("tv_auto"):
        agora = time.localtime()
        hoje, minuto = time.strftime("%Y-%m-%d", agora), agora.tm_hour * 60 + agora.tm_min
        plano = plano_do_dia(cfg, hoje, agora.tm_wday + 1)  # {"on": "07:00", "off": "19:00"} ou {} (não liga hoje)
        for acao in ("on", "off"):
            try:
                h, m = map(int, (plano.get(acao) or "").split(":"))
            except ValueError:
                continue
            alvo = h * 60 + m
            if alvo <= minuto < alvo + 30 and _horario["feito"].get(acao) != hoje:
                _horario["feito"][acao] = hoje
                lista = [d for d in devs if tem_tv(d)]
                if lista:
                    log(f"Horário automático: {'ligando' if acao == 'on' else 'desligando'} {len(lista)} TV(s).")
                for d in lista:
                    try:
                        res = (ligar_tv if acao == "on" else desligar_tv)(d)
                        if "já está" not in res:
                            evento(d, "action", "Horário automático mandou ligar a TV" if acao == "on"
                                   else "TV desligada pelo horário automático")
                        if acao == "on":
                            _religar[d["id"]] = [1, time.time() + 120]
                        else:
                            _religar.pop(d["id"], None)
                    except Exception as e:
                        evento(d, "error", f"O horário automático não conseguiu {'ligar' if acao == 'on' else 'desligar'} "
                                           f"a TV: {e}", repetir_apos=3600)
    # quem não ligou na primeira vez ganha mais duas tentativas, de 2 em 2 minutos
    for d in devs:
        r = _religar.get(d["id"])
        if not r or time.time() < r[1]:
            continue
        if all(d.get(f"tv{c}_status") == "on" for c, *_ in tvs.alvos(d)):
            _religar.pop(d["id"])
        elif r[0] >= 3:
            _religar.pop(d["id"])
            evento(d, "error", "A TV não ligou pelo horário automático depois de 3 tentativas")
        else:
            r[0] += 1
            r[1] = time.time() + 120
            try:
                ligar_tv(d)
            except Exception:
                pass


_pessoas = {}  # id do usuário -> nome curto (parte do e-mail antes do @)


def quem(c):
    return _pessoas.get(c.get("created_by") or "", "")


ACOES = {"tv_on": "Mandou ligar a TV", "tv_off": "Mandou desligar a TV", "open_tv": "Abriu a página na TV",
         "set_ref": "Marcou a tela de referência", "clear_ref": "Removeu a tela de referência"}


# ---------------- senhas cadastradas pela central ----------------
# O navegador tranca a senha com a chave pública deste agente (RSA-OAEP, SHA-256).
# A chave privada fica dentro do cofre (protegido pelo Windows) e nunca sai deste PC.
def chave_do_agente():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    d = cofre.ler()
    pem = d.get("agente_chave")
    if not pem:
        k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                              serialization.NoEncryption()).decode()
        d["agente_chave"] = pem
        cofre.gravar(d)
    return serialization.load_pem_private_key(pem.encode(), password=None)


def publicar_chave(k):
    from cryptography.hazmat.primitives import serialization
    pub = base64.b64encode(k.public_key().public_bytes(serialization.Encoding.DER,
                                                        serialization.PublicFormat.SubjectPublicKeyInfo)).decode()
    r = requests.post(f"{URL}/rest/v1/agent_keys",
                      headers={**H, "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates"},
                      json={"id": 1, "public_key": pub, "updated_at": now()}, timeout=20)
    r.raise_for_status()


def abrir_segredo(k, texto):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    claro = k.decrypt(base64.b64decode(texto), padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                                            algorithm=hashes.SHA256(), label=None))
    return json.loads(claro.decode("utf-8"))


def processar_caixa(k, devs_all):
    """Guarda no cofre as senhas que a central mandou e apaga da caixa de entrada."""
    itens = rest("GET", "secret_inbox?select=id,device_id,kind,ciphertext&order=created_at&limit=50") or []
    if not itens:
        return 0
    d = cofre.ler()
    nomes = {x["id"]: x["name"] for x in devs_all}
    feitos = 0
    for it in itens:
        dev = it.get("device_id")
        try:
            dados = abrir_segredo(k, it["ciphertext"]) if it.get("ciphertext") else None
            if it["kind"] == "vnc" and dev:
                if dados:
                    d["equipamentos_id"][dev] = {"nome": nomes.get(dev, ""), "vnc_password": dados["senha"]}
                else:
                    d["equipamentos_id"].pop(dev, None)
                rest("PATCH", f"devices?id=eq.{dev}", json={"has_vnc": bool(dados)})
                log(f"[{nomes.get(dev, dev)}] senha VNC {'recebida da central' if dados else 'apagada pela central'}.")
            elif it["kind"] == "plataforma" and dev:
                if dados:
                    d["paineis_id"][dev] = {"nome": nomes.get(dev, ""), "usuario": dados["usuario"], "senha": dados["senha"]}
                else:
                    d["paineis_id"].pop(dev, None)
                rest("PATCH", f"devices?id=eq.{dev}", json={"has_login": bool(dados)})
                log(f"[{nomes.get(dev, dev)}] login próprio da plataforma {'recebido' if dados else 'apagado'}.")
            elif it["kind"] == "plataforma":
                if dados:
                    d["plataformas"]["*"] = {"usuario": dados["usuario"], "senha": dados["senha"]}
                    rest("PATCH", "agent_keys?id=eq.1", json={"default_login_at": now()})
                    log("Login padrão da plataforma recebido da central.")
            feitos += 1
        except Exception as e:
            log(f"Não consegui abrir uma senha enviada pela central ({type(e).__name__}). "
                "Cadastre de novo pela central. Se acontecer sempre, o agente pode ter sido reinstalado.")
        rest("DELETE", f"secret_inbox?id=eq.{it['id']}")
    if feitos:
        cofre.gravar(d)
    return feitos


_usuarios_sem_tabela = [0.0]  # até quando não procurar pedidos (o SQL de 17/12 ainda não foi rodado)
PERFIS = {"admin": "administrador", "tecnico": "técnico", "operator": "operador"}


def processar_usuarios(k):
    """Cria as contas pedidas pela central (Usuários e perfis › Criar um usuário). A senha provisória chega
    trancada com a chave do agente; ela é usada uma vez no Supabase e apagada do pedido."""
    if time.time() < _usuarios_sem_tabela[0]:
        return 0
    r = requests.get(f"{URL}/rest/v1/user_requests?status=eq.pendente&select=id,email,role,ciphertext&order=created_at&limit=10",
                     headers=H, timeout=20)
    if r.status_code in (400, 404):  # tabela ainda não existe
        _usuarios_sem_tabela[0] = time.time() + 600
        return 0
    r.raise_for_status()
    feitos = 0
    for it in r.json():
        email, role = it["email"].strip().lower(), it["role"]
        try:
            senha = abrir_segredo(k, it["ciphertext"])["senha"] if it.get("ciphertext") else None
            if not senha:
                raise ValueError("o pedido chegou sem a senha.")
            c = requests.post(f"{URL}/auth/v1/admin/users", headers={**H, "Content-Type": "application/json"}, timeout=20,
                              json={"email": email, "password": senha, "email_confirm": True})
            if c.status_code >= 300:
                try:
                    corpo = c.json()
                except ValueError:
                    corpo = {}
                txt = corpo.get("msg") or corpo.get("message") or corpo.get("error_description") or c.text[:160]
                if corpo.get("error_code") == "email_exists" or "already" in str(txt).lower():
                    txt = "já existe um usuário com este e-mail. Mude o perfil dele na lista acima."
                elif corpo.get("error_code") == "weak_password" or "password" in str(txt).lower():
                    txt = f"o Supabase recusou a senha ({txt}). Use uma senha mais forte."
                raise ValueError(txt)
            uid = c.json()["id"]
            requests.post(f"{URL}/rest/v1/profiles", timeout=20,
                          headers={**H, "Content-Type": "application/json", "Prefer": "resolution=merge-duplicates"},
                          json={"id": uid, "email": email, "role": role}).raise_for_status()
            rest("PATCH", f"user_requests?id=eq.{it['id']}",
                 json={"status": "feito", "ciphertext": None, "message": f"Criado como {PERFIS.get(role, role)}."})
            log(f"Usuário novo criado pela central: {email} ({PERFIS.get(role, role)}).")
            feitos += 1
        except Exception as e:
            msg = str(e) if isinstance(e, ValueError) else f"erro no PC da empresa ({type(e).__name__})."
            rest("PATCH", f"user_requests?id=eq.{it['id']}", json={"status": "erro", "ciphertext": None, "message": msg})
            log(f"Não consegui criar o usuário {email}: {msg}")
    return feitos


def sincronizar_indicadores(devs_all):
    """Mostra na central se cada equipamento tem senha no cofre (inclusive as guardadas direto no PC)."""
    for x in devs_all:
        tem_vnc = bool(cofre.senha_vnc(x["name"], x["id"])) if x["kind"] == "vnc" else False
        d = cofre.ler()
        tem_login = x["id"] in d["paineis_id"] or bool(cofre._por_nome(d["paineis"], x["name"]))
        mud = {}
        if bool(x.get("has_vnc")) != tem_vnc:
            mud["has_vnc"] = tem_vnc
        if bool(x.get("has_login")) != tem_login:
            mud["has_login"] = tem_login
        if mud:
            rest("PATCH", f"devices?id=eq.{x['id']}", json=mud)
            x.update(mud)


# ---------------- comandos da central ----------------
_compart = {"devs_all": [], "recarregar": None}


def laco_comandos():
    """Procura comandos da central sem esperar o resto do agente: 4 vezes por segundo durante o controle."""
    while True:
        try:
            if _compart["recarregar"]:
                novo = run_commands(_compart["devs_all"], _compart["recarregar"])
                if novo is not _compart["devs_all"]:  # apareceu painel novo: a lista foi relida
                    _compart["devs_all"], _compart["recarregou"] = novo, True
        except Exception as e:
            log(f"Comandos da central: {e}")
            time.sleep(3)
        rapido = _rapidos or time.time() - _ultimo_controle < 90
        olhando = time.time() - _olhando["t"] < 30
        time.sleep(0.25 if rapido else 0.5 if olhando else 1.5)


# Prévias de página usam o navegador escondido (Playwright), que só pode ser usado pela linha principal do agente.
# Esses pedidos entram numa fila e o laço principal executa logo em seguida.
_fila_principal, _na_fila = [], set()


def precisa_linha_principal(c, d):
    return c["action"] == "screenshot" and d and d["kind"] in ("tv", "pc") \
        and threading.current_thread() is not threading.main_thread()


def run_commands(devs_all, recarregar):
    pend = rest("GET", "commands?status=eq.pending&select=id,device_id,action,payload,created_by&order=created_at&limit=20") or []
    if not pend:
        return devs_all
    by_id = {d["id"]: d for d in devs_all}
    if any(c["device_id"] not in by_id for c in pend):  # equipamento novo: relê a lista
        devs_all = recarregar()
        by_id = {d["id"]: d for d in devs_all}
    for c in pend:
        d = by_id.get(c["device_id"])
        if precisa_linha_principal(c, d):
            if c["id"] not in _na_fila:
                _na_fila.add(c["id"])
                _fila_principal.append((c, d))
            continue
        executar_comando(c, d)
    return devs_all


def executar_fila_principal():
    while _fila_principal:
        c, d = _fila_principal.pop(0)
        try:
            executar_comando(c, d)
        finally:
            _na_fila.discard(c["id"])


def executar_comando(c, d):
    global _ultimo_controle
    try:
        if not d:
            raise RuntimeError("Painel não encontrado.")
        if not d["enabled"]:
            raise RuntimeError("Painel desabilitado.")
        if c["action"] == "check":
            res = "Conexão OK." if check(d) else "Sem conexão."
            for campo, host, marca, mac, _ in tvs.alvos(d):  # com TV: grava um diagnóstico completo no histórico
                try:
                    diag = tvs.diagnostico(host, marca, mac)
                    evento(d, "action", f"Diagnóstico da {nome_tv(d, campo)}: {diag}")
                    res += f" {nome_tv(d, campo)}: diagnóstico gravado no histórico."
                except Exception as e:
                    res += f" Não consegui diagnosticar a {nome_tv(d, campo)}: {e}"
        elif c["action"] == "open_tv":
            res = abrir_tv(d)
        elif c["action"] == "tv_on":
            res = ligar_tv(d)
        elif c["action"] == "tv_off":
            res = desligar_tv(d)
        elif c["action"] == "set_ref":
            res = marcar_referencia(d)
        elif c["action"] == "clear_ref":
            rest("PATCH", f"devices?id=eq.{d['id']}", json={"ref_hash": None, "screen_ok": None})
            d.update(ref_hash=None, screen_ok=None)
            res = "Tela de referência removida."
        elif c["action"] in ("click", "type", "key"):
            _ultimo_controle = time.time()
            res = controlar(d, c["action"], c.get("payload"))
            _registrar_sucesso(d)
            evento(d, "action", f"Controle remoto{' por ' + quem(c) if quem(c) else ''}", repetir_apos=600)
        else:
            res = shot(d)
            _registrar_sucesso(d)
        rest("PATCH", f"commands?id=eq.{c['id']}", json={"status": "done", "result": str(res)[:300]})
        log(f"[{d['name']}] {c['action']}: {res}")
        if c["action"] in ACOES and "já está" not in str(res):  # "a TV já está desligada" não é ação feita
            evento(d, "action", ACOES[c["action"]] + (f" (por {quem(c)})" if quem(c) else ""))
    except Exception as e:
        msg = str(e) or type(e).__name__
        rest("PATCH", f"commands?id=eq.{c['id']}", json={"status": "error", "result": msg[:300]})
        log(f"[{d['name'] if d else c['device_id']}] {c['action']} falhou: {msg}")
        if d and c["action"] in ACOES:
            evento(d, "error", f"{ACOES[c['action']]}, mas falhou: {msg}")


def limpar_comandos_antigos():
    limite = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3 * 86400))
    rest("DELETE", f"commands?created_at=lt.{limite}")
    limite = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - HISTORY_DAYS * 86400))
    try:
        rest("DELETE", f"device_events?at=lt.{limite}")
    except Exception:
        pass


# ---------------- laço principal ----------------
def ja_rodando():
    """Impede dois agentes ao mesmo tempo (por exemplo, o automático e um aberto na mão)."""
    global _trava
    _trava = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        _trava.bind(("127.0.0.1", 47831))
        return False
    except OSError:
        return True


def silenciar_twisted():
    """O vncdotool usa o Twisted, que imprime "Unhandled error in Deferred" com traceback a cada conexão
    recusada. O agente já anota a falha no log dele; essas linhas só sujam a janela."""
    try:
        from twisted.logger import globalLogBeginner
        globalLogBeginner.beginLoggingTo([lambda evento: None], redirectStandardIO=False)
    except Exception:
        pass


def main():
    if ja_rodando():
        print("O agente já está rodando neste PC (talvez minimizado na barra de tarefas). Esta janela pode ser fechada.")
        raise SystemExit(3)
    log(f"Agente Uptime {VERSAO_AGENTE} iniciado. Ctrl+C para parar.")
    silenciar_twisted()
    limpar_temporarios()
    publicar_estado_agente(inicio=True)
    ligar_vnc_na_central()
    try:
        n = cofre.importar_legado()
        if n:
            log(f"{n} senha(s) do credenciais.json foram para o cofre criptografado e o arquivo aberto foi apagado.")
        d = cofre.ler()
        log(f"Cofre OK: {len(d['equipamentos'])} senha(s) VNC, {len(d['plataformas'])} login(s) de plataforma.")
    except Exception as e:
        log(f"ATENÇÃO, cofre: {e}")

    last_check, last_shot, status_ant, abrir_em, avisou, last_live = {}, {}, {}, {}, {}, {}
    ultima_limpeza = ultima_lista = 0
    devs_all = []
    pool = ThreadPoolExecutor(max_workers=8)
    campos = "id,name,kind,address,port,enabled,status,brand,monitor_url,auto_open,has_vnc,has_login"
    campos_novos = ",tv_address,tv_brand,tv_mac,tv_status,monitors,ref_hash,screen_ok"
    campos_v7 = ",auto_fix,tv2_address,tv2_brand,tv2_mac,tv2_status"
    avisou_sql = [False]

    def recarregar():
        try:
            for p in rest("GET", "profiles?select=id,email") or []:
                _pessoas[p["id"]] = (p.get("email") or "").split("@")[0]
        except Exception:
            pass
        for extra in (campos_novos + campos_v7, campos_novos):
            try:
                linhas = rest("GET", f"devices?select={campos}{extra}") or []
                if extra != campos_novos + campos_v7 and not avisou_sql[0]:
                    avisou_sql[0] = True
                    log("ATENÇÃO: rode de novo o supabase/atualizacao_01-12.sql (correção automática e segunda TV).")
                return linhas
            except requests.HTTPError:
                continue
        if True:
            if not avisou_sql[0]:
                avisou_sql[0] = True
                log("ATENÇÃO: rode o supabase/atualizacao_01-12.sql no Supabase para ligar TVs, histórico e tempo real.")
            return rest("GET", f"devices?select={campos}") or []

    chave, ultima_caixa = None, 0
    try:
        chave = chave_do_agente()
        publicar_chave(chave)
        log("Chave do agente publicada: as senhas já podem ser cadastradas pela central.")
    except Exception as e:
        log(f"ATENÇÃO: não consegui publicar a chave do agente ({e}). "
            "Confira se o SQL senhas_pela_central.sql foi rodado no Supabase.")

    def mtime_cofre():
        return os.path.getmtime(cofre.COFRE) if os.path.exists(cofre.COFRE) else 0

    cofre_mt = mtime_cofre()

    while True:
        try:
            t = time.time()
            if mtime_cofre() != cofre_mt:  # senha nova no cofre: tenta de novo na hora
                cofre_mt = mtime_cofre()
                _falhas.clear(); _espera_ate.clear(); last_shot.clear()
                log("Cofre atualizado: as capturas voltam a ser tentadas agora.")
            if _compart.get("recarregou"):  # o laço de comandos releu a lista (painel novo)
                devs_all, _compart["recarregou"] = _compart["devs_all"], False
            if t - ultima_lista >= DEVICES_EVERY or not devs_all:
                devs_all, ultima_lista = recarregar(), t
                try:
                    sincronizar_indicadores(devs_all)
                except Exception:
                    pass
            if chave and t - ultima_caixa >= 8:  # senhas novas vindas da central
                ultima_caixa = t
                try:
                    if processar_caixa(chave, devs_all):
                        devs_all, ultima_lista = recarregar(), t
                except Exception as e:
                    log(f"Caixa de senhas: {e}")
                try:
                    processar_usuarios(chave)
                except Exception as e:
                    log(f"Pedidos de usuário novo: {e}")
            # os comandos rodam no laco_comandos (linha própria); aqui só entrega a lista atualizada
            _compart["devs_all"], _compart["recarregar"] = devs_all, recarregar
            if not _compart.get("linha"):
                _compart["linha"] = threading.Thread(target=laco_comandos, daemon=True)
                _compart["linha"].start()
            devs = [d for d in devs_all if d["enabled"]]

            # 1) testes de conexão, em paralelo. Só grava no banco quando a situação muda
            #    ou quando passou o intervalo do "agente vivo" (economiza tráfego).
            vencidos = [d for d in devs if t - last_check.get(d["id"], 0) >= CHECK_EVERY]
            so_vivo = []
            for d, (ok, tvres) in zip(vencidos, list(pool.map(verificar, vencidos))):
                last_check[d["id"]] = t
                duvida = False
                if not ok and status_ant.get(d["id"]) is not False:
                    ok, duvida = confirmar_queda((d["id"], "pc"), False, status_ant.get(d["id"]))
                novo = "online" if ok else "offline"
                tv_antes = d.get("tv_status")
                for campo, tv_st, tv_mac in tvres:
                    if tv_st == "off" and d.get(f"tv{campo}_status") == "on":
                        tv_st, dv = confirmar_queda((d["id"], "tv" + campo), "off", "on")
                        duvida = duvida or dv
                    else:
                        _pendente.pop((d["id"], "tv" + campo), None)
                    registrar_tv(d, campo, tv_st, tv_mac)
                if duvida:
                    last_check[d["id"]] = t - CHECK_EVERY + 6  # confere de novo em 6 s
                try:
                    conferir_pagina_tv(d)
                except Exception as e:
                    log(f"[{d['name']}] conferir a página da TV: {e}")
                if "tv_status" in d:
                    # Smart TV saiu da espera (continua na rede, então o status não muda): abre a página
                    if d["kind"] == "tv" and tv_antes in ("standby", "off") and d.get("tv_status") == "on" \
                            and d.get("auto_open") and d.get("monitor_url") and not abrir_em.get(d["id"]):
                        abrir_em[d["id"]] = t + AUTO_OPEN_DELAY
                        log(f"[{d['name']}] ligou; abrindo o monitoramento em {AUTO_OPEN_DELAY} s.")
                if novo != d.get("status"):
                    if d.get("status") in ("online", "offline") and d["kind"] != "tv":  # a TV conta pelo estado dela
                        evento(d, "pc_on" if ok else "pc_off",
                               "Computador ligou (voltou a responder na rede)" if ok else "Computador desligou ou saiu da rede")
                    rest("PATCH", f"devices?id=eq.{d['id']}", json={"status": novo, "last_seen": now()})
                    d["status"], avisou[d["id"]] = novo, t
                elif t - avisou.get(d["id"], 0) >= HEARTBEAT_EVERY:
                    so_vivo.append(d["id"])
                    avisou[d["id"]] = t
                # TV acabou de ligar: agenda abrir o monitoramento
                if ok and status_ant.get(d["id"]) is False and d["kind"] == "tv" and d.get("auto_open") \
                        and d.get("monitor_url"):
                    abrir_em[d["id"]] = t + AUTO_OPEN_DELAY
                    log(f"[{d['name']}] ligou; abrindo o monitoramento em {AUTO_OPEN_DELAY} s.")
                status_ant[d["id"]] = ok
            if so_vivo:
                rest("PATCH", f"devices?id=in.({','.join(so_vivo)})", json={"last_seen": now()})

            # 1b) modo ao vivo: quem está sendo olhado ganha imagem nova a cada LIVE_EVERY s;
            #     quem está sendo controlado, pelo tempo real, a cada FAST_EVERY s (só quando a tela muda)
            vivos = [(d, rap) for d, rap in assistidos(devs) if status_ant.get(d["id"]) is not False and tem_senha(d)]
            vivos.sort(key=lambda x: not x[1])  # quem está controlando primeiro
            _rapidos.clear()
            _rapidos.update(d["id"] for d, rap in vivos if rap)
            if vivos:
                _olhando["t"] = time.time()  # central aberta: comandos e laço mais rápidos (sem parar as capturas)
            atualizar_mural(devs, bool(_assistidos_cache["linhas"]), _rapidos, {d["id"] for d, _ in vivos})
            com_mural = {d["id"] for d, _ in vivos if mural_vivo(d["id"])}
            parar_transmissoes(_rapidos - com_mural)  # o mural ao vivo já faz o tempo real desses
            for d, rap in vivos[:3]:
                if d["id"] in com_mural or vnc_em_pausa(d["id"]):
                    continue  # a conexão do mural ao vivo cuida da tela (ou o VNC pediu um tempo)
                if rap and TRANSMISSAO and transmissao(d):
                    continue  # a transmissão contínua cuida da tela
                passo = FAST_EVERY if rap else LIVE_EVERY
                if time.time() - last_live.get(d["id"], 0) >= passo and time.time() >= _espera_ate.get(d["id"], 0):
                    last_live[d["id"]] = time.time()
                    try:
                        captura_rapida(d) if rap else captura_ao_vivo(d)
                        _registrar_sucesso(d)
                    except Exception as e:
                        pausa = _registrar_falha(d, time.time())
                        log(f"[{d['name']}] ao vivo falhou: {e}. Nova tentativa em {pausa // 60} min.")
                        evento(d, "error", f"Não consegui ver a tela: {e}", repetir_apos=3600)
            ids_vivos = {d["id"] for d, _ in vivos}
            for dev_id, (_, uso) in list(_sessoes.items()):
                if dev_id not in ids_vivos and time.time() - uso > 30:
                    with trava(dev_id):
                        fechar_sessao(dev_id)  # ninguém olhando há 30 s: fecha a conexão VNC

            # 1b2) monitores que costumam apagar sozinhos
            if WAKE_BLACK:
                try:
                    manter_acordado(devs)
                except Exception:
                    pass

            # 1a) prévias pedidas pela central (precisam desta linha principal)
            try:
                executar_fila_principal()
            except Exception as e:
                log(f"Prévia pedida pela central: {e}")

            # 1b3) correção automática da tela
            try:
                corrigir_telas(devs)
            except Exception as e:
                log(f"Correção automática: {e}")

            # 1c) horário automático das TVs
            try:
                horario_automatico(devs)
            except Exception as e:
                log(f"Horário automático: {e}")

            # 2) abertura automática agendada
            for d in devs:
                if abrir_em.get(d["id"]) and t >= abrir_em[d["id"]]:
                    abrir_em.pop(d["id"])
                    try:
                        log(f"[{d['name']}] {abrir_tv(d)}")
                    except Exception as e:
                        log(f"[{d['name']}] abrir automaticamente falhou: {e}")

            # 3) uma captura por volta (a mais atrasada), para os botões da central responderem rápido
            def intervalo(d):
                if d["kind"] == "vnc":
                    return SHOT_EVERY
                return PREVIA_OLHADA if d["id"] in _previas_olhadas else PREVIEW_EVERY

            candidatos = [d for d in devs
                          if (d["kind"] == "vnc" and status_ant.get(d["id"]) and tem_senha(d))
                          or (d["kind"] in ("tv", "pc") and d.get("monitor_url"))]
            candidatos = [d for d in candidatos if t - last_shot.get(d["id"], 0) >= intervalo(d)
                          and t >= _espera_ate.get(d["id"], 0) and not mural_ativo(d["id"]) and not vnc_em_pausa(d["id"])]
            if candidatos and time.time() - _ultimo_controle < 30:
                # alguém está mexendo num PC agora: só as capturas rápidas de VNC (sem prévias de página, que demoram)
                candidatos = [d for d in candidatos if d["kind"] == "vnc" and t - last_shot.get(d["id"], 0) >= 2 * SHOT_EVERY]
            if candidatos:
                d = min(candidatos, key=lambda x: last_shot.get(x["id"], 0))
                last_shot[d["id"]] = t
                try:
                    shot(d)
                    _registrar_sucesso(d)
                except Exception as e:
                    pausa = _registrar_falha(d, t)
                    dica = ""
                    evento(d, "error", f"{'Não consegui ver a tela' if d['kind'] == 'vnc' else 'A prévia falhou'}: {e}",
                           repetir_apos=3600)
                    if "password required" in str(e).lower() or "authentication" in str(e).lower():
                        dica = " Cadastre a senha do VNC pela central (Editar › Senha do VNC)."
                    elif "rejected" in str(e).lower():
                        _vnc_recusado(d, str(e))
                        dica = " O UltraVNC do painel bloqueou o PC da empresa por excesso de conexões; ele libera sozinho em alguns minutos."
                    log(f"[{d['name']}] {'captura' if d['kind'] == 'vnc' else 'prévia'} falhou: {e}.{dica} "
                        f"Próxima tentativa automática em {pausa // 60} min.")

            if atualizar_agente():
                raise SystemExit(4)  # o INICIAR_AGENTE.bat abre a versão nova na hora

            if t - ultima_limpeza > 3600:
                ultima_limpeza = t
                limpar_comandos_antigos()
        except (KeyboardInterrupt, SystemExit):
            raise
        except Exception:
            traceback.print_exc()
            time.sleep(10)
        # controlando com tempo real: volta rápida; ao vivo ou controle: 1 s; fora disso, o intervalo normal
        time.sleep(0.2 if _rapidos else 0.5 if time.time() - _ultimo_controle < 90 or time.time() - _olhando["t"] < 30
                   else COMMAND_EVERY)


if __name__ == "__main__":
    try:
        main()
    finally:
        if _plataforma:
            _plataforma.fechar()
