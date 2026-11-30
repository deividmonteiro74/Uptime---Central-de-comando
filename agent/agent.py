"""Uptime - Agente. Roda no PC da empresa (mesma rede dos painéis).

- Testa a conexão dos equipamentos (a cada CHECK_INTERVAL segundos).
- Captura a tela dos computadores VNC (a cada SHOT_INTERVAL segundos).
- Gera a prévia das TVs: abre a página de monitoramento, faz login sozinho e tira um print (PREVIEW_INTERVAL).
- Abre o monitoramento certo nas TVs Samsung e LG (pelo botão da central ou quando a TV liga).
- Executa os comandos que a central grava no Supabase.

As senhas ficam só neste PC, no cofre criptografado (cofre.dat)."""
import hashlib, io, os, socket, time, traceback
from concurrent.futures import ThreadPoolExecutor

import requests
from PIL import Image

import cofre  # também carrega o .env
import tvs

HERE = os.path.dirname(os.path.abspath(__file__))

try:
    URL = os.environ["SUPABASE_URL"].rstrip("/")
    KEY = os.environ["SUPABASE_SERVICE_KEY"]
except KeyError as e:
    raise SystemExit(f"Falta {e} no arquivo .env (copie o .env.example para .env e preencha).")
# Intervalos pensados para caber com folga no plano grátis do Supabase (5 GB de tráfego por mês)
CHECK_EVERY = int(os.environ.get("CHECK_INTERVAL", 30))        # testar a conexão de cada painel
SHOT_EVERY = int(os.environ.get("SHOT_INTERVAL", 90))          # capturar a tela dos VNC
PREVIEW_EVERY = int(os.environ.get("PREVIEW_INTERVAL", 180))   # prévia das TVs
COMMAND_EVERY = float(os.environ.get("COMMAND_INTERVAL", 4))   # procurar comandos da central
DEVICES_EVERY = int(os.environ.get("DEVICES_INTERVAL", 60))    # reler a lista de painéis
HEARTBEAT_EVERY = int(os.environ.get("HEARTBEAT_INTERVAL", 90))  # avisar "agente vivo" mesmo sem mudança
AUTO_OPEN_DELAY = int(os.environ.get("AUTO_OPEN_DELAY", 25))  # espera a TV terminar de ligar antes de abrir a página
H = {"apikey": KEY, "Authorization": f"Bearer {KEY}"}
TMP = os.path.join(HERE, "tmp_shot.png")

_plataforma = None


def plataforma():
    global _plataforma
    if _plataforma is None:
        from plataforma import Plataforma
        _plataforma = Plataforma()
    return _plataforma


def log(msg):
    print(time.strftime("%H:%M:%S"), msg, flush=True)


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


# ---------------- conexão ----------------
def esta_online(d):
    if not d.get("address"):
        return False
    portas = ([d["port"]] if d.get("port") else [5900]) if d["kind"] == "vnc" else tvs.portas_da_tv(d)
    return any(tcp_ok(d["address"], p) for p in portas)


def check(d):
    ok = esta_online(d)
    rest("PATCH", f"devices?id=eq.{d['id']}", json={"status": "online" if ok else "offline", "last_seen": now()})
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
    mini = _jpeg(img, (480, 270), 55)
    assinatura = hashlib.md5(mini).hexdigest()
    if _ultima_imagem.get(d["id"]) == assinatura:
        return False
    _subir(f"{d['id']}_t.jpg", mini)
    _subir(f"{d['id']}.jpg", _jpeg(img, (1280, 720), 60))
    _ultima_imagem[d["id"]] = assinatura
    return True


def shot_vnc(d):
    from vncdotool import api
    pw = cofre.senha_vnc(d["name"])
    c = api.connect(f"{d['address']}::{d.get('port') or 5900}", password=pw, timeout=20)
    try:
        c.captureScreen(TMP)
    finally:
        c.disconnect()
    mudou = enviar_imagem(d, TMP)
    rest("PATCH", f"devices?id=eq.{d['id']}",
         json={**({"shot_at": now()} if mudou else {}), "last_seen": now(), "status": "online"})
    return "ok" if mudou else "ok (a tela não mudou desde a última imagem)"


def preview_tv(d):
    if not d.get("monitor_url"):
        raise RuntimeError("Cadastre o endereço do monitoramento desta TV para gerar a prévia.")
    try:
        res = plataforma().capturar(d["monitor_url"], TMP)
    except RuntimeError:
        raise
    except Exception:
        plataforma().fechar()  # navegador travado: reabre na próxima
        raise
    if enviar_imagem(d, TMP):
        rest("PATCH", f"devices?id=eq.{d['id']}", json={"shot_at": now()})  # prévia não muda o status da TV
        return res
    return "ok (a página não mudou desde a última prévia)"


def shot(d):
    return shot_vnc(d) if d["kind"] == "vnc" else preview_tv(d)


def abrir_tv(d):
    if d["kind"] != "tv":
        raise RuntimeError("Este equipamento não é uma Smart TV.")
    return tvs.abrir(d, d.get("monitor_url"))


# ---------------- comandos da central ----------------
def run_commands(devs_all, recarregar):
    pend = rest("GET", "commands?status=eq.pending&select=id,device_id,action&order=created_at&limit=20") or []
    if not pend:
        return devs_all
    by_id = {d["id"]: d for d in devs_all}
    if any(c["device_id"] not in by_id for c in pend):  # equipamento novo: relê a lista
        devs_all = recarregar()
        by_id = {d["id"]: d for d in devs_all}
    for c in pend:
        d = by_id.get(c["device_id"])
        try:
            if not d:
                raise RuntimeError("Equipamento não encontrado.")
            if not d["enabled"]:
                raise RuntimeError("Equipamento desabilitado.")
            if c["action"] == "check":
                res = "Conexão OK." if check(d) else "Sem conexão."
            elif c["action"] == "open_tv":
                res = abrir_tv(d)
            else:
                res = shot(d)
            rest("PATCH", f"commands?id=eq.{c['id']}", json={"status": "done", "result": str(res)[:300]})
            log(f"[{d['name']}] {c['action']}: {res}")
        except Exception as e:
            msg = str(e) or type(e).__name__
            rest("PATCH", f"commands?id=eq.{c['id']}", json={"status": "error", "result": msg[:300]})
            log(f"[{d['name'] if d else c['device_id']}] {c['action']} falhou: {msg}")
    return devs_all


def limpar_comandos_antigos():
    limite = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3 * 86400))
    rest("DELETE", f"commands?created_at=lt.{limite}")


# ---------------- laço principal ----------------
def main():
    log("Agente Uptime iniciado. Ctrl+C para parar.")
    try:
        n = cofre.importar_legado()
        if n:
            log(f"{n} senha(s) do credenciais.json foram para o cofre criptografado e o arquivo aberto foi apagado.")
        d = cofre.ler()
        log(f"Cofre OK: {len(d['equipamentos'])} senha(s) VNC, {len(d['plataformas'])} login(s) de plataforma.")
    except Exception as e:
        log(f"ATENÇÃO, cofre: {e}")

    last_check, last_shot, status_ant, abrir_em, avisou = {}, {}, {}, {}, {}
    ultima_limpeza = ultima_lista = 0
    devs_all = []
    pool = ThreadPoolExecutor(max_workers=8)
    campos = "id,name,kind,address,port,enabled,status,brand,monitor_url,auto_open"

    def recarregar():
        return rest("GET", f"devices?select={campos}") or []

    while True:
        try:
            t = time.time()
            if t - ultima_lista >= DEVICES_EVERY or not devs_all:
                devs_all, ultima_lista = recarregar(), t
            devs_all = run_commands(devs_all, recarregar)
            devs = [d for d in devs_all if d["enabled"]]

            # 1) testes de conexão, em paralelo. Só grava no banco quando a situação muda
            #    ou quando passou o intervalo do "agente vivo" (economiza tráfego).
            vencidos = [d for d in devs if t - last_check.get(d["id"], 0) >= CHECK_EVERY]
            so_vivo = []
            for d, ok in zip(vencidos, list(pool.map(esta_online, vencidos))):
                last_check[d["id"]] = t
                novo = "online" if ok else "offline"
                if novo != d.get("status"):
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
                return SHOT_EVERY if d["kind"] == "vnc" else PREVIEW_EVERY

            candidatos = [d for d in devs
                          if (d["kind"] == "vnc" and status_ant.get(d["id"])) or (d["kind"] == "tv" and d.get("monitor_url"))]
            candidatos = [d for d in candidatos if t - last_shot.get(d["id"], 0) >= intervalo(d)]
            if candidatos:
                d = min(candidatos, key=lambda x: last_shot.get(x["id"], 0))
                last_shot[d["id"]] = t
                try:
                    shot(d)
                except Exception as e:
                    log(f"[{d['name']}] {'captura' if d['kind'] == 'vnc' else 'prévia'} falhou: {e}")

            if t - ultima_limpeza > 3600:
                ultima_limpeza = t
                limpar_comandos_antigos()
        except KeyboardInterrupt:
            raise
        except Exception:
            traceback.print_exc()
            time.sleep(10)
        time.sleep(COMMAND_EVERY)


if __name__ == "__main__":
    try:
        main()
    finally:
        if _plataforma:
            _plataforma.fechar()
