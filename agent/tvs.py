"""Uptime - Smart TVs: abre a página de monitoramento, descobre se a TV está ligada, liga e desliga.

Samsung (Tizen, 2016 em diante): API de controle remoto pela rede, porta 8002.
LG (webOS): protocolo SSAP, porta 3001 (segura) ou 3000.

Na primeira vez, a TV mostra um aviso pedindo permissão: aceite com o controle
remoto. A autorização fica guardada na pasta tokens_tv (neste PC) e não é pedida de novo.
"""
import json, os, re, socket, subprocess, time

HERE = os.path.dirname(os.path.abspath(__file__))
TOKENS = os.path.join(HERE, "tokens_tv")

PORTAS = {"samsung": [8002, 8001], "lg": [3001, 3000]}


def portas_da_tv(d):
    if d.get("port"):
        return [d["port"]]
    return PORTAS.get((d.get("brand") or "").lower(), [8002, 8001, 3001, 3000])


def _arquivo_token(marca, host):
    os.makedirs(TOKENS, exist_ok=True)
    seguro = "".join(c if c.isalnum() or c in ".-" else "_" for c in host)
    return os.path.join(TOKENS, f"{marca}_{seguro}")


def alvo(d):
    """IP, marca, MAC e porta da TV de um painel: a própria Smart TV ou a TV ligada num computador."""
    if d["kind"] == "tv":
        return d.get("address"), (d.get("brand") or "").lower(), d.get("tv_mac"), d.get("port")
    return d.get("tv_address"), (d.get("tv_brand") or "").lower(), d.get("tv_mac"), None


def alvos(d):
    """Todas as TVs de um painel: [(campo, IP, marca, MAC, porta)]. campo "" = 1ª TV (tv_*), "2" = 2ª TV (tv2_*)."""
    if d["kind"] == "tv":
        return [("", d.get("address"), (d.get("brand") or "").lower(), d.get("tv_mac"), d.get("port"))] if d.get("address") else []
    out = []
    for campo in ("", "2"):
        host = d.get(f"tv{campo}_address")
        if host:
            out.append((campo, host, (d.get(f"tv{campo}_brand") or "").lower(), d.get(f"tv{campo}_mac"), None))
    return out


def abrir(d, url):
    host, marca, _, porta = alvo(d)
    if not host:
        raise RuntimeError("A TV está sem IP cadastrado.")
    if not url or not url.lower().startswith(("http://", "https://")):
        raise RuntimeError("Cadastre o endereço da página (com http:// ou https://) nesta TV.")
    if marca == "samsung":
        return _samsung(host, url, porta)
    if marca == "lg":
        return _lg(host, url)
    raise RuntimeError("Marca da TV não definida. Edite o painel e escolha Samsung ou LG.")


# ---------------- ligada ou desligada ----------------
def _porta(host, porta, t=2):
    try:
        socket.create_connection((host, porta), timeout=t).close()
        return True
    except OSError:
        return False


def _ping(host):
    flag = "-n" if os.name == "nt" else "-c"
    try:
        r = subprocess.run(["ping", flag, "1", "-w", "1000", host], capture_output=True, timeout=4,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return r.returncode == 0 and b"TTL=" in r.stdout.upper()
    except Exception:
        return False


def mac_do_ip(host):
    """MAC da TV pela tabela ARP do Windows (preenchida depois de qualquer contato com ela)."""
    try:
        cmd = ["arp", "-a", host] if os.name == "nt" else ["ip", "neigh", "show", host]
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=4,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        m = re.search(r"([0-9a-fA-F]{2}[-:]){5}[0-9a-fA-F]{2}", out)
        return m.group(0).replace("-", ":").lower() if m else None
    except Exception:
        return None


def mac_lg(host):
    """MAC da LG pela conexão autorizada (funciona mesmo com a TV em outra rede, onde a tabela ARP não ajuda)."""
    if not os.path.exists(_arquivo_token("lg", host) + ".json"):
        return None
    try:
        from pywebostv.controls import WebOSControlBase
        with _lg_cliente(host) as c:
            resp = WebOSControlBase(c).request("ssap://com.webos.service.connectionmanager/getinfo", {},
                                               block=True, timeout=10)
        p = (resp or {}).get("payload") or {}
        mac = (p.get("wifiInfo") or {}).get("macAddress") or (p.get("wiredInfo") or {}).get("macAddress")
        return mac.lower() if mac else None
    except Exception:
        return None


def _info_samsung(host, tentativas=2):
    """Dados da Samsung pela API da porta 8001. O Wi-Fi da TV às vezes demora a responder: tenta 2 vezes."""
    import requests
    for i in range(tentativas):
        try:
            return requests.get(f"http://{host}:8001/api/v2/", timeout=4 + 2 * i).json().get("device", {})
        except Exception:
            pass
    return None


def estado(host, marca):
    """Devolve ("on" | "standby" | "off", mac ou None).
    standby = a TV responde na rede, mas a tela está apagada (Samsung 2018 em diante informa isso)."""
    if not host:
        return "off", None
    if marca != "lg":
        info = _info_samsung(host)
        if info is not None:
            mac = (info.get("wifiMac") or "").lower() or None
            if (info.get("networkType") or "").lower() == "wired" and mesma_rede(host):
                mac = mac_do_ip(host) or mac  # TV no cabo: o wifiMac não serve para ligar pela rede
            ps = (info.get("PowerState") or "on").lower()
            return ("on" if ps == "on" else "standby"), mac
        if marca == "samsung":
            # a API não respondeu: se as portas da TV ainda atendem, ela está ligada na rede
            return ("on" if _porta(host, 8002, 4) or _porta(host, 8001, 4) else "off"), None
    if marca == "lg":
        return ("on" if _porta(host, 3001) or _porta(host, 3000) else "off"), None
    return ("on" if _ping(host) else "off"), None


# ---------------- TV que mudou de IP ----------------
# O roteador pode dar outro IP para a TV no Wi-Fi. Aí ela "some" no IP antigo e a central acusa
# "TV desligada" com a TV ligada. O MAC da placa de rede não muda: o agente procura a TV por ele.
_busca_em = {}  # MAC -> hora da última procura (no máximo uma a cada 10 min por TV)


def _mac_igual(a, b):
    norm = lambda m: (m or "").lower().replace("-", ":").strip()
    return bool(a and b) and norm(a) == norm(b)


def procurar_por_mac(mac, host_antigo, marca, forcar=False):
    """Procura na rede a TV com este MAC. Devolve o IP onde ela está agora, ou None."""
    if not mac:
        return None
    chave = mac.lower()
    if not forcar and time.time() - _busca_em.get(chave, 0) < 600:
        return None
    _busca_em[chave] = time.time()
    faixas = {ip.rsplit(".", 1)[0] for ip in redes_locais()}
    if host_antigo and host_antigo.count(".") == 3:
        faixas.add(host_antigo.rsplit(".", 1)[0])
    portas = (3000, 3001) if marca == "lg" else (8001,) if marca == "samsung" else (8001, 3000)
    ips = [f"{f}.{i}" for f in sorted(faixas) for i in range(1, 255) if f"{f}.{i}" != host_antigo]
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(64) as ex:
        respondem = [ip for ip, ok in zip(ips, ex.map(lambda ip: any(_porta(ip, p, 0.6) for p in portas), ips)) if ok]
    for ip in respondem:
        if marca != "lg":
            info = _info_samsung(ip, 1)
            if info and _mac_igual(info.get("wifiMac"), mac):
                return ip
        if mesma_rede(ip) and _mac_igual(mac_do_ip(ip), mac):
            return ip
    return None


def copiar_autorizacao(marca, antigo, novo):
    """A autorização da TV fica guardada pelo IP: copia para o IP novo, para não pedir de novo na TV."""
    import shutil
    for m in ([marca] if marca else ["samsung", "lg"]):
        for ext in (".txt", ".json"):
            a, b = _arquivo_token(m, antigo) + ext, _arquivo_token(m, novo) + ext
            if os.path.exists(a) and not os.path.exists(b):
                try:
                    shutil.copyfile(a, b)
                except OSError:
                    pass


def diagnostico(host, marca, mac_salvo=None):
    """Texto com tudo o que o agente consegue ver da TV, para descobrir por que ela não liga ou acusa erro."""
    partes = [f"IP {host}"]
    locais = sorted(redes_locais())
    partes.append(f"PC do agente em {', '.join(locais) or '?'} ({'mesma rede' if mesma_rede(host) else 'OUTRA rede'})")
    portas = [p for p in (8001, 8002, 9197, 3000, 3001) if _porta(host, p, 3)]
    partes.append("portas abertas: " + (", ".join(map(str, portas)) or "nenhuma"))
    if marca != "lg":
        info = _info_samsung(host, 3)
        if info is None:
            partes.append("API da Samsung (porta 8001) não respondeu")
        else:
            partes.append(f"modelo {info.get('modelName') or '?'}, estado {info.get('PowerState') or 'não informa'}, "
                          f"rede {info.get('networkType') or '?'}, MAC {info.get('wifiMac') or '?'}")
            if mac_salvo and info.get("wifiMac") and mac_salvo.lower() != info["wifiMac"].lower():
                partes.append(f"ATENÇÃO: MAC guardado ({mac_salvo}) é diferente do informado pela TV")
        vis = [(app, _info_app(host, app)) for app in NAVEGADORES_SAMSUNG]
        partes.append("navegadores: " + ", ".join(
            f"{'antigo' if a == 'org.tizen.browser' else 'Internet'} " +
            ("não instalado/não responde" if j is None else ("na tela" if j.get("visible") else "fora da tela"))
            for a, j in vis))
        partes.append("autorizada: " + ("sim" if os.path.exists(_arquivo_token("samsung", host) + ".txt") else "não"))
    else:
        partes.append("autorizada: " + ("sim" if os.path.exists(_arquivo_token("lg", host) + ".json") else "não"))
    if mesma_rede(host):
        arp = mac_do_ip(host)
        partes.append(f"MAC na tabela da rede: {arp or 'não aparece'}")
    partes.append(f"MAC guardado para ligar: {mac_salvo or 'nenhum'}")
    return "; ".join(partes) + "."


# ---------------- o que está na frente da TV ----------------
def app_na_frente(host, marca):
    """"browser" se o navegador (com a página do painel) está na tela, "other" se é outro app ou entrada HDMI,
    None se a TV não informa. Samsung: pela API da porta 8001. LG: pela conexão autorizada (só se já autorizada)."""
    if not host:
        return None
    if marca != "lg":
        v = _navegador_visivel(host)
        if v:
            _nav_ja_visto.add(host)
        elif v is False and host not in _nav_ja_visto:
            # nunca vimos um navegador "na tela" nesta TV: ela pode usar outro aplicativo para a página,
            # e aí a resposta "não está na tela" não quer dizer nada. Não acusa.
            return None
        return None if v is None else ("browser" if v else "other")
    if not os.path.exists(_arquivo_token("lg", host) + ".json"):
        return None  # nunca autorizada: não fica pedindo autorização na tela da TV
    try:
        from pywebostv.controls import WebOSControlBase
        with _lg_cliente(host) as c:
            resp = WebOSControlBase(c).request("ssap://com.webos.applicationManager/getForegroundAppInfo", {},
                                               block=True, timeout=10)
        app = ((resp or {}).get("payload") or {}).get("appId") or ""
        return ("browser" if "browser" in app else "other") if app else None
    except Exception:
        return None


# ---------------- ligar e desligar ----------------
def redes_locais():
    """IPs deste PC (cabo e Wi-Fi)."""
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return {ip for ip in ips if not ip.startswith("127.")}


def mesma_rede(host):
    """True se a TV está na mesma faixa (x.x.x.*) de alguma placa de rede deste PC."""
    if not host or host.count(".") != 3:
        return True
    faixa = host.rsplit(".", 1)[0]
    locais = redes_locais()
    return not locais or any(ip.rsplit(".", 1)[0] == faixa for ip in locais)


def enviar_wol(host, mac, vezes=3):
    """Manda o "pacote mágico" (Wake-on-LAN) por todas as placas de rede deste PC, para vários destinos."""
    limpo = mac.replace(":", "").replace("-", "")
    pacote = b"\xff" * 6 + bytes.fromhex(limpo) * 16
    destinos = {"255.255.255.255"}
    if host and host.count(".") == 3:
        destinos.add(host.rsplit(".", 1)[0] + ".255")
        destinos.add(".".join(host.split(".")[:2]) + ".255.255")  # redes com máscara 255.255.0.0
        destinos.add(host)
    # manda por cada placa de rede (cabo e Wi-Fi), para chegar mesmo com o PC em duas redes
    for origem in [None] + sorted(redes_locais()):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            if origem:
                s.bind((origem, 0))
            for _ in range(vezes):
                for dst in destinos:
                    for porta in (9, 7):
                        try:
                            s.sendto(pacote, (dst, porta))
                        except OSError:
                            pass
        except OSError:
            pass
        finally:
            s.close()


_tecla_ligar = {}  # host -> hora do último botão de ligar apertado


def ligar(host, marca, mac, st=None):
    """Wake-on-LAN (a TV precisa estar com 'ligar pela rede / pelo celular' ativado). Samsung em espera
    que ainda responde na rede também recebe o botão de ligar, mas no máximo uma vez a cada 25 s:
    o mesmo botão desliga, e apertar de novo enquanto ela está acendendo a apagaria."""
    if st is None:
        st, _ = estado(host, marca)
    if st == "on":
        return "A TV já está ligada."
    if not mac and not (marca == "samsung" and st == "standby"):
        raise RuntimeError("Ainda não sei o endereço físico (MAC) desta TV. Ligue-a uma vez pelo controle "
                           "com o agente rodando: ele aprende sozinho e da próxima vez já liga pela central.")
    if mac:
        enviar_wol(host, mac)
    if marca == "samsung" and st == "standby" and time.time() - _tecla_ligar.get(host, 0) >= 25:
        _tecla_ligar[host] = time.time()
        try:
            _samsung_tecla(host, "KEY_POWER")
        except Exception:
            pass
    return "Sinal de ligar enviado."


def por_que_nao_ligou(host, marca, mac):
    """Explicação provável para uma TV que não ligou."""
    if not mac:
        return ("O agente ainda não sabe o endereço físico (MAC) dela: ligue-a uma vez pelo controle com o agente "
                "rodando, e da próxima vez ela liga pela central.")
    if not mesma_rede(host):
        locais = ", ".join(sorted(redes_locais())) or "?"
        return (f"A TV ({host}) está em outra rede que o PC do agente ({locais}), e o sinal de ligar costuma não passar "
                "de uma rede para outra quando a TV está apagada há mais tempo. Conecte o Wi-Fi do PC do agente na mesma rede das TVs (sem tirar o cabo).")
    opcao = {"samsung": "'Ligar com dispositivo móvel' (Configurações › Geral › Rede › Configurações especialista)",
             "lg": "'Ligar via Wi-Fi' (Configurações › Geral › Dispositivos)"}.get(
        marca, "de ligar pela rede / pelo celular")
    return f"Confira na TV se a opção {opcao} está ativada e se ela está na tomada."


def _esperar_desligar(host, marca, segundos):
    fim = time.time() + segundos
    while time.time() < fim:
        time.sleep(2)
        if estado(host, marca)[0] != "on":
            return True
    return False


def desligar(host, marca, porta=None):
    """Desliga e confere. A Samsung usa o mesmo botão para ligar e desligar, então só aperta de novo
    se, depois de 20 s, a TV ainda disser que está ligada."""
    if not host:
        raise RuntimeError("A TV está sem IP cadastrado.")
    if estado(host, marca)[0] != "on":  # o botão da Samsung liga e desliga: não apertar com a TV apagada
        return "A TV já está desligada."
    if marca == "samsung":
        _samsung_tecla(host, "KEY_POWER", porta)
        if _esperar_desligar(host, marca, 20):
            return "TV Samsung desligada."
        _samsung_tecla(host, "KEY_POWER", porta)
        if _esperar_desligar(host, marca, 15):
            return "TV Samsung desligada (precisou de uma segunda tentativa)."
        raise RuntimeError("A TV recebeu o comando duas vezes e continua ligada. Confira se ela está "
                           "respondendo ao controle remoto.")
    if marca == "lg":
        with _lg_cliente(host) as cliente:
            from pywebostv.controls import SystemControl
            SystemControl(cliente).power_off()
        if _esperar_desligar(host, marca, 20):
            return "TV LG desligada."
        raise RuntimeError("A TV LG recebeu o comando e continua ligada.")
    raise RuntimeError("Para desligar pela central, escolha a marca da TV (Samsung ou LG) em Editar.")


# Navegador da Samsung: "org.tizen.browser" nas TVs até 2021; "Internet" (3201907018807) nas mais novas.
NAVEGADORES_SAMSUNG = ["org.tizen.browser", "3201907018807"]
_nav_ja_visto = set()  # TVs em que algum desses navegadores já apareceu na tela (a conferência vale para elas)
_nav_da_tv = {}


def _info_app(host, app):
    import requests
    try:
        r = requests.get(f"http://{host}:8001/api/v2/applications/{app}", timeout=3)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


def _navegador_samsung(host):
    """Qual navegador esta TV tem (None se ela não informa)."""
    if host not in _nav_da_tv:
        for app in NAVEGADORES_SAMSUNG:
            if _info_app(host, app) is not None:
                _nav_da_tv[host] = app
                break
        else:
            return None
    return _nav_da_tv[host]


def _navegador_visivel(host):
    """True se algum navegador está na tela, False se a TV responde e nenhum está, None se a TV não informa.
    Confere os dois navegadores: em algumas TVs o antigo ainda responde, mas quem abre a página é o novo."""
    respostas = [_info_app(host, app) for app in NAVEGADORES_SAMSUNG]
    validas = [j for j in respostas if j is not None]
    if not validas:
        return None
    return any(bool(j.get("visible")) for j in validas)


def _esperar_navegador(host, segundos=10):
    fim = time.time() + segundos
    while time.time() < fim:
        v = _navegador_visivel(host)
        if v is not False:
            return v
        time.sleep(1)
    return False


def _samsung_abrir_app(host, app, tipo, url, porta=None):
    from samsungtvws import SamsungTVWS
    portas = _ordem_portas(host, porta)
    ultimo = None
    for p in portas:
        tv = SamsungTVWS(host=host, port=p, token_file=_arquivo_token("samsung", host) + ".txt",
                         timeout=30, name="Uptime Central")
        try:
            tv.run_app(app, tipo, url)
            _porta_ok[host] = p
            time.sleep(1)  # dá tempo de a mensagem chegar antes de fechar a conexão
            return
        except Exception as e:
            ultimo = e
        finally:
            try:
                tv.close()
            except Exception:
                pass
    if _sem_autorizacao(ultimo):
        raise RuntimeError(AVISO_SAMSUNG)
    raise RuntimeError(f"Não consegui falar com a TV Samsung ({type(ultimo).__name__}: {ultimo}).")


def _samsung(host, url, porta=None):
    """Abre a página no navegador da TV e confere se ele apareceu na tela."""
    app = _navegador_samsung(host)
    tentativas = []
    for a in ([app] + [x for x in NAVEGADORES_SAMSUNG if x != app]) if app else NAVEGADORES_SAMSUNG:
        principal = "NATIVE_LAUNCH" if a == "org.tizen.browser" else "DEEP_LINK"
        outro = "DEEP_LINK" if principal == "NATIVE_LAUNCH" else "NATIVE_LAUNCH"
        tentativas += [(a, principal), (a, outro)]
    for a, tipo in tentativas:
        _samsung_abrir_app(host, a, tipo, url, porta)
        v = _esperar_navegador(host, 10)
        if v:
            _nav_ja_visto.add(host)
            return "Página aberta no navegador da TV Samsung."
        if v is None:
            return "Comando enviado. Esta TV não informa qual aplicativo está na tela; confira se a página abriu."
    raise RuntimeError("A TV recebeu o comando, mas o navegador não abriu. Abra uma vez o navegador da TV "
                       "pelo controle (ícone Internet) e tente de novo; se ainda assim não abrir, me mande o modelo da TV.")


AVISO_SAMSUNG = ("A TV Samsung ainda não autorizou a central. Clique de novo olhando para a TV: vai aparecer um aviso "
                 "pedindo para permitir o 'Uptime Central'; aceite com o controle em até 30 segundos. Se o aviso não "
                 "aparecer: Configurações › Geral › Gerenciador de dispositivos externos › Gerenciador de conexão de "
                 "dispositivos › Notificação de acesso: 'Somente na primeira vez', e confira se 'Uptime Central' está "
                 "como Permitido na lista de dispositivos.")


_porta_ok = {}  # porta que esta TV aceitou da última vez (tenta ela primeiro: a outra pode levar 30 s para recusar)


def _ordem_portas(host, porta=None):
    if porta in (8001, 8002):
        return [porta]
    boa = _porta_ok.get(host)
    return [boa, 16003 - boa] if boa else [8002, 8001]


def _sem_autorizacao(e):
    t = str(e)
    return "timeOut" in t or "unauthorized" in t.lower() or type(e).__name__ == "UnauthorizedError"


def _samsung_tecla(host, tecla, porta=None):
    """Aperta uma tecla do controle pela rede. Tenta a porta segura (8002) e, se a TV não autorizar, a 8001,
    que alguns modelos usam para o controle pela rede."""
    from samsungtvws import SamsungTVWS
    portas = _ordem_portas(host, porta)
    ultimo = None
    for p in portas:
        tv = SamsungTVWS(host=host, port=p, token_file=_arquivo_token("samsung", host) + ".txt",
                         timeout=30, name="Uptime Central")
        try:
            tv.send_key(tecla)
            _porta_ok[host] = p
            return
        except Exception as e:
            ultimo = e
        finally:
            try:
                tv.close()
            except Exception:
                pass
    if _sem_autorizacao(ultimo):
        raise RuntimeError(AVISO_SAMSUNG)
    raise RuntimeError(f"Não consegui falar com a TV Samsung ({type(ultimo).__name__}: {ultimo}).")


class _lg_cliente:
    """Conexão autorizada com uma TV LG (usa a autorização guardada em tokens_tv)."""
    def __init__(self, host):
        self.host = host

    def __enter__(self):
        from pywebostv import connection as cn
        arq = _arquivo_token("lg", self.host) + ".json"
        store = json.load(open(arq, encoding="utf-8")) if os.path.exists(arq) else {}
        ultimo = None
        for seguro in (True, False):
            c = cn.WebOSClient(self.host, secure=seguro)
            try:
                c.sock.settimeout(10)
                c.connect()
                c.sock.settimeout(None)
            except Exception as e:
                ultimo = e
                continue
            cn.REGISTRATION_PAYLOAD.pop("client-key", None)
            for st in c.register(store, timeout=60):
                if st == cn.WebOSClient.PROMPTED:
                    print(f"[TV LG {self.host}] Aceite o pedido de conexão na tela da TV (60 s).")
            with open(arq, "w", encoding="utf-8") as f:
                json.dump(store, f)
            self.c = c
            return c
        raise RuntimeError(f"Não consegui conectar na TV LG ({ultimo}). Confira se ela está ligada.")

    def __exit__(self, *a):
        try:
            self.c.close()
        except Exception:
            pass


def _lg(host, url):
    from pywebostv import connection as cn
    from pywebostv.controls import WebOSControlBase
    arq = _arquivo_token("lg", host) + ".json"
    store = json.load(open(arq, encoding="utf-8")) if os.path.exists(arq) else {}
    ultimo = None
    for seguro in (True, False):  # TVs novas só aceitam a porta segura 3001; as antigas usam 3000
        cliente = cn.WebOSClient(host, secure=seguro)
        try:
            cliente.sock.settimeout(10)
            cliente.connect()
            cliente.sock.settimeout(None)
        except Exception as e:
            ultimo = e
            continue
        try:
            cn.REGISTRATION_PAYLOAD.pop("client-key", None)  # não reaproveitar a chave de outra TV
            for st in cliente.register(store, timeout=60):
                if st == cn.WebOSClient.PROMPTED:
                    print(f"[TV LG {host}] Aceite o pedido de conexão na tela da TV (60 s).")
            with open(arq, "w", encoding="utf-8") as f:
                json.dump(store, f)
            resp = WebOSControlBase(cliente).request("ssap://system.launcher/open", {"target": url},
                                                     block=True, timeout=20)
            if resp.get("type") == "error" or resp.get("payload", {}).get("returnValue") is False:
                raise RuntimeError(f"A TV LG recusou abrir a página: {resp.get('error') or resp.get('payload')}")
            return "Página aberta no navegador da TV LG."
        except RuntimeError:
            raise
        except Exception as e:
            raise RuntimeError(f"A TV LG não autorizou a conexão ({e}). Aceite o aviso na TV e tente de novo.")
        finally:
            try:
                cliente.close()
            except Exception:
                pass
    raise RuntimeError(f"Não consegui conectar na TV LG ({ultimo}). Confira se ela está ligada e com "
                       "'LG Connect Apps' ativado nas configurações.")
