"""Uptime - Abre a página de monitoramento no navegador das Smart TVs.

Samsung (Tizen, 2016 em diante): API de controle remoto pela rede, porta 8002.
LG (webOS): protocolo SSAP, porta 3001 (segura) ou 3000.

Na primeira vez, a TV mostra um aviso pedindo permissão: aceite com o controle
remoto. A autorização fica guardada na pasta tokens_tv (neste PC) e não é pedida de novo.
"""
import json, os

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


def abrir(d, url):
    if not d.get("address"):
        raise RuntimeError("A TV está sem IP cadastrado.")
    if not url or not url.lower().startswith(("http://", "https://")):
        raise RuntimeError("Cadastre o endereço do monitoramento (com http:// ou https://) nesta TV.")
    marca = (d.get("brand") or "").lower()
    if marca == "samsung":
        return _samsung(d["address"], url, d.get("port"))
    if marca == "lg":
        return _lg(d["address"], url)
    raise RuntimeError("Marca da TV não definida. Edite o equipamento e escolha Samsung ou LG.")


def _samsung(host, url, porta=None):
    from samsungtvws import SamsungTVWS
    from samsungtvws.exceptions import UnauthorizedError
    porta = porta if porta in (8001, 8002) else 8002
    tv = SamsungTVWS(host=host, port=porta, token_file=_arquivo_token("samsung", host) + ".txt",
                     timeout=30, name="Uptime Central")
    try:
        tv.open_browser(url)
    except UnauthorizedError:
        raise RuntimeError("A TV Samsung recusou a conexão. Na TV: Configurações › Geral › Gerenciador de "
                           "dispositivos externos › Gerenciador de conexão de dispositivos: permita o 'Uptime Central'.")
    except Exception as e:
        raise RuntimeError(f"Não consegui falar com a TV Samsung ({type(e).__name__}: {e}). "
                           "Se for a primeira vez, aceite o aviso que aparece na TV e tente de novo.")
    finally:
        try:
            tv.close()
        except Exception:
            pass
    return "Página aberta no navegador da TV Samsung."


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
