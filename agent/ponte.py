"""Ponte VNC: deixa o VNC dentro da central (noVNC, no navegador) falar com o VNC dos painéis.

Caminho: navegador -> túnel da Cloudflare (endereço *.trycloudflare.com) -> esta ponte no PC da empresa
-> VNC do painel na rede interna. Nenhuma porta é aberta no roteador: é o PC que abre o túnel para fora.

Segurança:
- A ponte só aceita quem manda o login da central (o token do Supabase) e é administrador.
- A ponte faz o login no VNC com a senha do cofre; a senha nunca sai deste PC.
- O endereço do túnel muda a cada vez que ele abre; o agente grava o atual no Supabase
  (agent_keys.vnc_url) e a central lê de lá.
"""
import asyncio, ipaddress, json, os, re, socket, ssl, struct, subprocess, sys, threading, time
from urllib.parse import parse_qs, urlparse

import requests

PORTA = int(os.environ.get("PONTE_PORTA", 47900))          # só neste PC (127.0.0.1): túnel e navegador deste PC
PORTA_LAN = int(os.environ.get("PONTE_PORTA_REDE", 47901))  # rede da empresa, com HTTPS (certificado próprio)
CERT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vnc_rede_certificado.pem")
CHAVE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "vnc_rede_chave.pem")
HERE = os.path.dirname(os.path.abspath(__file__))
CLOUDFLARED = os.path.join(HERE, "cloudflared.exe" if os.name == "nt" else "cloudflared")
PID_TUNEL = os.path.join(HERE, "temp", "cloudflared.pid")
SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_cfg = {}            # url, headers, paineis(), senha(d), log(msg), evento(d, tipo, msg), publicar(url)
_logins = {}         # token -> (hora, (uid, email) ou None)
_estado = {"url": None, "tunel": None, "sessoes": 0, "aberta_em": 0, "lan": [], "respondeu": False}


# ---------------- VNC: senha (DES do jeito do VNC) ----------------
def _des(chave8, dados):
    try:
        from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
    except ImportError:
        from cryptography.hazmat.primitives.ciphers.algorithms import TripleDES
    from cryptography.hazmat.primitives.ciphers import Cipher, modes
    enc = Cipher(TripleDES(chave8 * 3), modes.ECB()).encryptor()
    return enc.update(dados) + enc.finalize()


def resposta_vnc(senha, desafio):
    chave = (senha or "").encode("latin-1", "replace")[:8].ljust(8, b"\0")
    chave = bytes(sum((128 >> i) if (k & (1 << i)) else 0 for i in range(8)) for k in chave)  # bits invertidos
    return _des(chave, desafio[:8]) + _des(chave, desafio[8:16])


# ---------------- quem está pedindo ----------------
def admin_do_token(token):
    """(id, e-mail) se o token é de um administrador logado na central; None se não."""
    if not token:
        return None
    c = _logins.get(token)
    if c and time.time() - c[0] < 60:
        return c[1]
    res = None
    try:
        r = requests.get(f"{_cfg['url']}/auth/v1/user", timeout=10,
                         headers={"apikey": _cfg["headers"]["apikey"], "Authorization": f"Bearer {token}"})
        if r.status_code == 200:
            u = r.json()
            p = requests.get(f"{_cfg['url']}/rest/v1/profiles?id=eq.{u['id']}&select=role", headers=_cfg["headers"],
                             timeout=10).json()
            if p and p[0].get("role") in ("admin", "tecnico"):  # Técnico também controla pelo VNC
                res = (u["id"], u.get("email") or "")
        else:
            _cfg["log"](f"VNC no navegador: o Supabase não confirmou o login da central (HTTP {r.status_code}).")
    except Exception as e:
        _cfg["log"](f"VNC no navegador: não consegui conferir o login da central ({e}).")
        return None  # erro de rede: não guarda a resposta, tenta de novo na próxima
    _logins[token] = (time.time(), res)
    return res


def _motivo_vnc(e, d):
    alvo = f"{d['address']}:{int(d.get('port') or 5900)}"
    if isinstance(e, asyncio.TimeoutError):
        return f"o PC da empresa não teve resposta do VNC em {alvo} (10 s)"
    if isinstance(e, ConnectionRefusedError):
        return f"{alvo} recusou a conexão: o UltraVNC não está aceitando conexões nessa porta"
    if isinstance(e, OSError):
        return f"o PC da empresa não alcançou {alvo} ({e.strerror or e})"
    if "rejected" in str(e).lower():
        return (f"o UltraVNC do painel ({alvo}) bloqueou o PC da empresa por excesso de conexões. "
                "Ele libera sozinho em alguns minutos; reiniciar o UltraVNC no painel libera na hora")
    if isinstance(e, asyncio.IncompleteReadError):
        return f"o VNC em {alvo} fechou a conexão logo no início (ele pode estar recusando mais de uma conexão ao mesmo tempo)"
    return str(e)


# ---------------- WebSocket <-> VNC ----------------
class _LeitorWs:
    """Lê bytes de um WebSocket como se fosse um fluxo (as mensagens não coincidem com o protocolo)."""
    def __init__(self, ws):
        self.ws, self.buf = ws, b""

    async def ler(self, n):
        while len(self.buf) < n:
            m = await self.ws.recv()
            self.buf += m if isinstance(m, bytes) else m.encode()
        out, self.buf = self.buf[:n], self.buf[n:]
        return out


async def _entrar_no_vnc(host, porta, senha):
    """Conecta no VNC do painel e faz o login. Devolve (reader, writer) prontos para o ClientInit."""
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, porta), 10)
    ver = await asyncio.wait_for(reader.readexactly(12), 10)
    if not ver.startswith(b"RFB "):
        raise RuntimeError("isso não parece um servidor VNC")
    menor = int(ver[8:11])
    proto = 8 if menor >= 8 else 7 if menor == 7 else 3
    writer.write(b"RFB 003.%03d\n" % proto)
    if proto == 3:
        tipos = [struct.unpack(">I", await reader.readexactly(4))[0]]
    else:
        n = (await reader.readexactly(1))[0]
        tipos = list(await reader.readexactly(n)) if n else [0]
    if tipos == [0]:
        tam = struct.unpack(">I", await reader.readexactly(4))[0]
        raise RuntimeError("o VNC recusou: " + (await reader.readexactly(tam)).decode("latin-1", "replace"))
    if 1 in tipos:
        if proto != 3:
            writer.write(b"\x01")
        precisa_resultado = proto == 8
    elif 2 in tipos:
        if proto != 3:
            writer.write(b"\x02")
        desafio = await reader.readexactly(16)
        writer.write(resposta_vnc(senha, desafio))
        precisa_resultado = True
    else:
        raise RuntimeError(f"o VNC pede um tipo de login que a ponte não conhece ({tipos})")
    await writer.drain()
    if precisa_resultado:
        ok = struct.unpack(">I", await reader.readexactly(4))[0]
        if ok != 0:
            motivo = ""
            if proto == 8:
                try:
                    tam = struct.unpack(">I", await reader.readexactly(4))[0]
                    motivo = (await reader.readexactly(tam)).decode("latin-1", "replace")
                except Exception:
                    pass
            raise RuntimeError("o VNC recusou a senha guardada" + (f" ({motivo})" if motivo else ""))
    return reader, writer


async def _recusar(ws, motivo):
    """Recusa pelo próprio protocolo VNC (zero tipos de segurança + motivo), para o noVNC mostrar o motivo."""
    try:
        await ws.send(b"RFB 003.008\n")
        await asyncio.wait_for(_LeitorWs(ws).ler(12), 10)
        m = motivo.encode("latin-1", "replace")
        await ws.send(b"\x00" + struct.pack(">I", len(m)) + m)
        await asyncio.sleep(1)
    except Exception:
        pass
    try:
        await ws.close()
    except Exception:
        pass


async def _atender(ws):
    pedido = getattr(ws, "request", None)
    caminho = pedido.path if pedido else ws.path
    cab = pedido.headers if pedido else ws.request_headers
    painel = (parse_qs(urlparse(caminho).query).get("painel") or [None])[0]
    protos = [p.strip() for p in (cab.get("Sec-WebSocket-Protocol") or "").split(",")]
    token = next((p[2:] for p in protos if p.startswith("t.")), None)
    quem = await asyncio.to_thread(admin_do_token, token)
    if not quem:
        await _recusar(ws, "A ponte não confirmou seu login (só Administrador e Técnico controlam). Saia e entre de novo na central.")
        return
    d = next((x for x in _cfg["paineis"]() if x["id"] == painel), None)
    if not d or d.get("kind") != "vnc" or not d.get("address"):
        await _recusar(ws, "O agente não achou este painel com VNC cadastrado (endereço vazio?).")
        return
    # uma conexão por computador: o agente solta a conexão do mural ao vivo deste painel antes (o UltraVNC
    # costuma recusar ou derrubar uma segunda conexão) e só a retoma quando o controle fecha
    liberar, devolver = _cfg.get("liberar") or (lambda d: None), _cfg.get("devolver") or (lambda d: None)
    await asyncio.to_thread(liberar, d)
    try:
        try:
            reader, writer = await _entrar_no_vnc(d["address"], int(d.get("port") or 5900), _cfg["senha"](d))
        except (asyncio.IncompleteReadError, ConnectionResetError, RuntimeError) as e:
            if "senha" in str(e):
                raise
            await asyncio.sleep(2)  # a conexão antiga pode estar terminando de fechar: tenta mais uma vez
            reader, writer = await _entrar_no_vnc(d["address"], int(d.get("port") or 5900), _cfg["senha"](d))
    except Exception as e:
        devolver(d)
        motivo = _motivo_vnc(e, d)
        _cfg["log"](f"[{d['name']}] VNC no navegador: {motivo}")
        try:
            _cfg["evento"](d, "action", f"VNC na central não abriu: {motivo}")
        except Exception:
            pass
        await _recusar(ws, motivo)
        return
    # para o navegador, a ponte é um VNC sem senha (a senha de verdade já foi usada acima)
    leitor = _LeitorWs(ws)
    try:
        await ws.send(b"RFB 003.008\n")
        await leitor.ler(12)
        await ws.send(b"\x01\x01")           # 1 tipo de segurança: nenhum
        await leitor.ler(1)
        await ws.send(b"\x00\x00\x00\x00")   # ok
    except Exception:
        writer.close()
        devolver(d)
        return
    _estado["sessoes"] += 1
    _cfg["evento"](d, "action", f"Controle pelo VNC da central{' por ' + quem[1] if quem[1] else ''}")
    _cfg["log"](f"[{d['name']}] VNC no navegador aberto por {quem[1] or quem[0]}")

    async def do_navegador():
        if leitor.buf:
            writer.write(leitor.buf)
        async for m in ws:
            writer.write(m if isinstance(m, bytes) else m.encode())
            await writer.drain()

    async def do_vnc():
        while True:
            dados = await reader.read(262144)
            if not dados:
                break
            await ws.send(dados)

    tarefas = [asyncio.create_task(do_navegador()), asyncio.create_task(do_vnc())]
    try:
        await asyncio.wait(tarefas, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tarefas:
            t.cancel()
        writer.close()
        try:
            await ws.close()
        except Exception:
            pass
        _estado["sessoes"] -= 1
        devolver(d)
        _cfg["log"](f"[{d['name']}] VNC no navegador fechado")


def _saude():
    return json.dumps({"ok": True, "sessoes": _estado["sessoes"]})


async def _servidor(host="127.0.0.1", porta=PORTA, contexto=None):
    try:
        from websockets.asyncio.server import serve

        def pedido_http(conexao, pedido):  # websockets 13+
            if pedido.path.startswith("/robots.txt"):
                return conexao.respond(200, "User-agent: *\nAllow: /saude\n")
            if pedido.path.startswith("/saude"):
                r = conexao.respond(200, _saude())
                r.headers["Access-Control-Allow-Origin"] = "*"
                r.headers["Cache-Control"] = "no-store"
                return r
    except ImportError:  # websockets antigo
        from websockets import serve

        async def pedido_http(caminho, cabecalhos):
            if caminho.startswith("/saude"):
                return 200, [("Access-Control-Allow-Origin", "*"), ("Cache-Control", "no-store")], _saude().encode()
    async with serve(_atender, host, porta, subprotocols=["binary"], max_size=None, process_request=pedido_http,
                     ping_interval=20, ping_timeout=40, compression=None, ssl=contexto):
        await asyncio.Future()


def _rodar_servidor():
    while True:
        try:
            asyncio.run(_servidor())
        except Exception as e:
            _cfg["log"](f"Ponte do VNC parou ({e}); reabrindo em 15 s.")
            time.sleep(15)


# ---------------- VNC pela rede da empresa (sem internet) ----------------
def _ips_lan():
    """IPs deste PC na rede da empresa (só endereços privados)."""
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        u.connect(("8.8.8.8", 80))  # não envia nada: só descobre qual placa de rede sai para fora
        ips.add(u.getsockname()[0])
        u.close()
    except OSError:
        pass
    bons = [i for i in ips if ipaddress.ip_address(i).is_private and not i.startswith(("127.", "169.254."))]
    return sorted(bons, key=lambda i: (not i.startswith("192.168."), i))


def _certificado(ips):
    """Certificado próprio para o HTTPS da ponte na rede. O navegador pede para confirmar uma vez."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    import datetime
    try:
        atual = x509.load_pem_x509_certificate(open(CERT, "rb").read())
        nomes = {str(x) for x in atual.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
                 .get_values_for_type(x509.IPAddress)}
        if set(ips) <= nomes and os.path.exists(CHAVE):
            return
    except Exception:
        pass
    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Uptime - VNC na rede da empresa")])
    agora = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(chave.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(agora - datetime.timedelta(days=1))
            .not_valid_after(agora + datetime.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")] +
                                                       [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]), False)
            .sign(chave, hashes.SHA256()))
    open(CHAVE, "wb").write(chave.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                                serialization.NoEncryption()))
    open(CERT, "wb").write(cert.public_bytes(serialization.Encoding.PEM))


def _rodar_servidor_lan():
    ips = _ips_lan()
    if not ips:
        _cfg["log"]("VNC pela rede da empresa: não achei o IP deste PC na rede.")
        return
    try:
        _certificado(ips)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(CERT, CHAVE)
    except Exception as e:
        _cfg["log"](f"VNC pela rede da empresa desligado: não consegui criar o certificado ({e}).")
        return
    _estado["lan"] = ips
    _publicar()
    _cfg["log"](f"VNC pela rede da empresa ligado: https://{ips[0]}:{PORTA_LAN} (sem passar pela internet).")
    while True:
        try:
            asyncio.run(_servidor("0.0.0.0", PORTA_LAN, ctx))
        except Exception as e:
            _cfg["log"](f"VNC pela rede da empresa parou ({e}); reabrindo em 30 s.")
            time.sleep(30)


def _publicar():
    """Grava na central os caminhos até esta ponte: túnel (internet), rede da empresa e este PC."""
    _cfg["publicar"](json.dumps({"tunel": _estado["url"], "lan": _estado["lan"], "porta_lan": PORTA_LAN,
                                 "porta_local": PORTA}))


# ---------------- túnel da Cloudflare ----------------
def _baixar_cloudflared():
    if os.name == "nt":
        nome = "cloudflared-windows-amd64.exe" if sys.maxsize > 2 ** 32 else "cloudflared-windows-386.exe"
    else:
        nome = "cloudflared-linux-amd64"
    url = f"https://github.com/cloudflare/cloudflared/releases/latest/download/{nome}"
    _cfg["log"]("Baixando o cloudflared (programa oficial da Cloudflare para o túnel, uns 60 MB)...")
    tmp = CLOUDFLARED + ".baixando"
    with requests.get(url, stream=True, timeout=60) as r:
        r.raise_for_status()
        with open(tmp, "wb") as f:
            for parte in r.iter_content(1 << 20):
                f.write(parte)
    os.replace(tmp, CLOUDFLARED)
    if os.name != "nt":
        os.chmod(CLOUDFLARED, 0o755)


def _matar_tunel_antigo():
    try:
        pid = int(open(PID_TUNEL).read().strip())
    except (OSError, ValueError):
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, creationflags=SEM_JANELA)
        else:
            os.kill(pid, 15)
    except Exception:
        pass


def parar_tunel():
    p = _estado.get("tunel")
    if p and p.poll() is None:
        try:
            p.terminate()
        except Exception:
            pass


PROTOCOLO_TUNEL = os.environ.get("TUNEL_PROTOCOLO", "http2")  # http2 passa em firewall de empresa; quic usa UDP 7844


def _rodar_tunel():
    """Abre o túnel rápido e só publica o endereço depois que a Cloudflare confirma a conexão
    ("Registered tunnel connection"). O endereço aparece antes disso, e publicar cedo demais deixava a central
    tentando um túnel que nunca chegou a ligar (por exemplo, com UDP bloqueado na rede da empresa)."""
    _matar_tunel_antigo()
    while True:
        try:
            if not os.path.exists(CLOUDFLARED):
                _baixar_cloudflared()
            p = subprocess.Popen([CLOUDFLARED, "tunnel", "--no-autoupdate", "--protocol", PROTOCOLO_TUNEL,
                                  "--url", f"http://127.0.0.1:{PORTA}"],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace",
                                 creationflags=SEM_JANELA)
            _estado["tunel"] = p
            os.makedirs(os.path.dirname(PID_TUNEL), exist_ok=True)
            open(PID_TUNEL, "w").write(str(p.pid))
            pendente, erros, aberto = None, 0, time.time()
            for linha in p.stdout:
                m = re.search(r"https://[a-z0-9-]+\.trycloudflare\.com", linha)
                if m:
                    pendente = m.group(0)
                if "Registered tunnel connection" in linha and pendente and pendente != _estado["url"]:
                    _estado["url"] = pendente
                    _estado["aberta_em"] = time.time()
                    _publicar()
                    _cfg["log"](f"VNC na central ligado (túnel {_estado['url']}, conexão confirmada pela Cloudflare).")
                    threading.Thread(target=_testar_de_fora, args=(_estado["url"],), daemon=True).start()
                elif " ERR " in linha and erros < 5:
                    erros += 1
                    _cfg["log"]("Túnel do VNC: " + linha.split(" ERR ", 1)[1].strip()[:220])
                if not _estado["url"] and time.time() - aberto > 90 and erros >= 5:
                    _cfg["log"]("O túnel do VNC não conseguiu se conectar à Cloudflare em 90 s; fechando para tentar de novo.")
                    p.terminate()
            p.wait()
            _cfg["log"]("O túnel do VNC fechou; reabrindo em 15 s.")
        except Exception as e:
            _cfg["log"](f"Túnel do VNC indisponível ({e}); tento de novo em 10 min.")
            time.sleep(585)
        _estado["url"] = None
        try:
            _publicar()
        except Exception:
            pass
        time.sleep(15)


def _testar_de_fora(url):
    """Testa o túnel do jeito que a central faz (pela internet), para o log dizer se ele funciona mesmo."""
    for espera in (20, 40, 60):
        time.sleep(espera)
        if _estado.get("url") != url:
            return
        try:
            r = requests.get(url + "/saude", timeout=20)
            if r.status_code == 200:
                _estado["respondeu"] = True
                _cfg["log"]("Túnel do VNC testado pela internet: respondendo. O Controlar da central já pode ser usado.")
                return
            erro = f"HTTP {r.status_code}"
        except Exception as e:
            erro = type(e).__name__
    _cfg["log"](f"Túnel do VNC testado pela internet: sem resposta ({erro}). A rede da empresa deve estar bloqueando "
                f"o *.trycloudflare.com. Dentro da empresa, o Controlar usa o VNC pela rede da empresa.")


def _vigiar_tunel():
    """O túnel rápido da Cloudflare às vezes fica de pé no PC mas para de responder lá fora.
    A cada 3 min o agente testa o próprio endereço; com 3 falhas seguidas, fecha o túnel e abre outro."""
    falhas = 0
    while True:
        time.sleep(180)
        url, p = _estado.get("url"), _estado.get("tunel")
        if not url or not p or p.poll() is not None or time.time() - _estado["aberta_em"] < 90:
            falhas = 0
            continue
        try:
            ok = requests.get(url + "/saude", timeout=20).status_code == 200
        except Exception:
            ok = False
        if ok:
            _estado["respondeu"] = True
        falhas = 0 if ok else falhas + 1
        if falhas >= 3 and _estado["respondeu"]:
            _cfg["log"](f"O túnel do VNC ({url}) parou de responder; abrindo um novo.")
            falhas = 0
            parar_tunel()


def iniciar(url, headers, paineis, senha, log, evento, publicar, liberar=None, devolver=None):
    """Liga a ponte (127.0.0.1:PONTE_PORTA) e o túnel. Cada um roda numa linha de execução própria."""
    import importlib.util
    if importlib.util.find_spec("websockets") is None:
        log("VNC na central desligado: falta a biblioteca websockets (o INICIAR_AGENTE.bat instala sozinho).")
        return False
    _cfg.update(url=url, headers=headers, paineis=paineis, senha=senha, log=log, evento=evento, publicar=publicar,
                liberar=liberar, devolver=devolver)
    threading.Thread(target=_rodar_servidor, daemon=True, name="ponte-vnc").start()
    threading.Thread(target=_rodar_tunel, daemon=True, name="tunel-vnc").start()
    threading.Thread(target=_vigiar_tunel, daemon=True, name="vigia-tunel").start()
    if os.environ.get("VNC_REDE", "1") != "0":
        threading.Thread(target=_rodar_servidor_lan, daemon=True, name="ponte-vnc-rede").start()
    import atexit
    atexit.register(parar_tunel)
    return True
