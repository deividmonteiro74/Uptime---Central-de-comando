"""Uptime - Smart TVs: abre a página de monitoramento, descobre se a TV está ligada, liga e desliga.

Samsung (Tizen, 2016 em diante): API de controle remoto pela rede, porta 8002.
LG (webOS): protocolo SSAP, porta 3001 (segura) ou 3000.

Na primeira vez, a TV mostra um aviso pedindo permissão: aceite com o controle
remoto. A autorização fica guardada na pasta tokens_tv (neste PC) e não é pedida de novo.
"""
import json, os, re, socket, subprocess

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


def estado(host, marca):
    """Devolve ("on" | "standby" | "off", mac ou None).
    standby = a TV responde na rede, mas a tela está apagada (Samsung 2018 em diante informa isso)."""
    if not host:
        return "off", None
    if marca != "lg":
        try:
            import requests
            info = requests.get(f"http://{host}:8001/api/v2/", timeout=3).json().get("device", {})
            mac = (info.get("wifiMac") or "").lower() or None
            ps = (info.get("PowerState") or "on").lower()
            return ("on" if ps == "on" else "standby"), mac
        except Exception:
            if marca == "samsung":
                return ("on" if _porta(host, 8002) else "off"), None
    if marca == "lg":
        return ("on" if _porta(host, 3001) or _porta(host, 3000) else "off"), None
    return ("on" if _ping(host) else "off"), None


# ---------------- o que está na frente da TV ----------------
def app_na_frente(host, marca):
    """"browser" se o navegador (com a página do painel) está na tela, "other" se é outro app ou entrada HDMI,
    None se a TV não informa. Samsung: pela API da porta 8001. LG: pela conexão autorizada (só se já autorizada)."""
    if not host:
        return None
    if marca != "lg":
        try:
            import requests
            r = requests.get(f"http://{host}:8001/api/v2/applications/org.tizen.browser", timeout=3)
            if r.status_code == 200:
                j = r.json()
                return "browser" if j.get("visible") else "other"
        except Exception:
            pass
        return None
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


def ligar(host, marca, mac):
    """Wake-on-LAN. A TV precisa estar com 'ligar pela rede / pelo celular' ativado."""
    st, _ = estado(host, marca)
    if st == "on":
        return "A TV já está ligada."
    if not mac:
        raise RuntimeError("Ainda não sei o endereço físico (MAC) desta TV. Ligue-a uma vez pelo controle "
                           "com o agente rodando: ele aprende sozinho e da próxima vez já liga pela central.")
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
            for _ in range(3):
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
    if marca == "samsung" and st == "standby":  # em espera: responde na rede e aceita o botão de ligar
        try:
            _samsung_tecla(host, "KEY_POWER")
        except Exception:
            pass
    return "Sinal de ligar enviado."


def desligar(host, marca, porta=None):
    if not host:
        raise RuntimeError("A TV está sem IP cadastrado.")
    if estado(host, marca)[0] != "on":  # o botão da Samsung liga e desliga: não apertar com a TV apagada
        return "A TV já está desligada."
    if marca == "samsung":
        _samsung_tecla(host, "KEY_POWER", porta)
        return "TV Samsung desligada."
    if marca == "lg":
        with _lg_cliente(host) as cliente:
            from pywebostv.controls import SystemControl
            SystemControl(cliente).power_off()
        return "TV LG desligada."
    raise RuntimeError("Para desligar pela central, escolha a marca da TV (Samsung ou LG) em Editar.")


def _samsung(host, url, porta=None):
    """Abre a página no navegador da TV. Tenta a porta 8002 e, se a TV não autorizar, a 8001."""
    from samsungtvws import SamsungTVWS
    portas = [porta] if porta in (8001, 8002) else [8002, 8001]
    ultimo = None
    for p in portas:
        tv = SamsungTVWS(host=host, port=p, token_file=_arquivo_token("samsung", host) + ".txt",
                         timeout=30, name="Uptime Central")
        try:
            tv.open_browser(url)
            return "Página aberta no navegador da TV Samsung."
        except Exception as e:
            ultimo = e
        finally:
            try:
                tv.close()
            except Exception:
                pass
    if _sem_autorizacao(ultimo):
        raise RuntimeError(AVISO_SAMSUNG)
    raise RuntimeError(f"Não consegui falar com a TV Samsung ({type(ultimo).__name__}: {ultimo}). "
                       "Se for a primeira vez, aceite o aviso que aparece na TV e tente de novo.")


AVISO_SAMSUNG = ("A TV Samsung ainda não autorizou a central. Clique de novo olhando para a TV: vai aparecer um aviso "
                 "pedindo para permitir o 'Uptime Central'; aceite com o controle em até 30 segundos. Se o aviso não "
                 "aparecer: Configurações › Geral › Gerenciador de dispositivos externos › Gerenciador de conexão de "
                 "dispositivos › Notificação de acesso: 'Somente na primeira vez', e confira se 'Uptime Central' está "
                 "como Permitido na lista de dispositivos.")


def _sem_autorizacao(e):
    t = str(e)
    return "timeOut" in t or "unauthorized" in t.lower() or type(e).__name__ == "UnauthorizedError"


def _samsung_tecla(host, tecla, porta=None):
    """Aperta uma tecla do controle pela rede. Tenta a porta segura (8002) e, se a TV não autorizar, a 8001,
    que alguns modelos usam para o controle pela rede."""
    from samsungtvws import SamsungTVWS
    portas = [porta] if porta in (8001, 8002) else [8002, 8001]
    ultimo = None
    for p in portas:
        tv = SamsungTVWS(host=host, port=p, token_file=_arquivo_token("samsung", host) + ".txt",
                         timeout=30, name="Uptime Central")
        try:
            tv.send_key(tecla)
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
