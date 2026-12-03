"""Uptime - Cofre de senhas criptografado.

Guarda as senhas dos VNC e o login da plataforma de monitoramento no arquivo
cofre.dat, criptografado. Nada disso vai para a nuvem nem para o GitHub.

Modos:
  - Windows (padrão): DPAPI do Windows. Só o mesmo usuário do Windows, neste mesmo
    PC, consegue abrir o cofre. Não pede senha, então o agente reinicia sozinho.
  - Senha mestra (COFRE_MODO=senha no .env, ou fora do Windows): AES (Fernet) com
    chave derivada da senha por scrypt. A senha vem de COFRE_SENHA ou é pedida.

Uso pelo terminal:  python cofre.py   (ou duplo clique em GERENCIAR_SENHAS.bat)
"""
import base64, getpass, json, os, sys
from urllib.parse import urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
COFRE = os.path.join(HERE, "cofre.dat")
LEGADO = os.path.join(HERE, "credenciais.json")
MAGIC = b"UPC1"
ENTROPIA = b"uptime-central-cofre-v1"


def _load_env():
    p = os.path.join(HERE, ".env")
    if os.path.exists(p):
        for line in open(p, encoding="utf-8-sig"):
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


_load_env()


def _modo_padrao():
    m = os.environ.get("COFRE_MODO", "").strip().lower()
    if m in ("senha", "dpapi"):
        return m
    return "dpapi" if os.name == "nt" else "senha"


# ---------------- DPAPI (Windows) ----------------
def _dpapi(data: bytes, proteger: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    def blob(b):
        buf = ctypes.create_string_buffer(b, len(b))
        return BLOB(len(b), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf

    crypt32, kernel32 = ctypes.windll.crypt32, ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    args = [ctypes.POINTER(BLOB), ctypes.c_void_p, ctypes.POINTER(BLOB), ctypes.c_void_p,
            ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(BLOB)]
    crypt32.CryptProtectData.argtypes = args
    crypt32.CryptUnprotectData.argtypes = args
    crypt32.CryptProtectData.restype = crypt32.CryptUnprotectData.restype = wintypes.BOOL

    entrada, k1 = blob(data)
    ent, k2 = blob(ENTROPIA)
    saida = BLOB()
    fn = crypt32.CryptProtectData if proteger else crypt32.CryptUnprotectData
    desc = ctypes.c_wchar_p("Uptime Central") if proteger else None
    desc_ptr = ctypes.cast(desc, ctypes.c_void_p) if desc is not None else None
    ok = fn(ctypes.byref(entrada), desc_ptr, ctypes.byref(ent), None, None, 0x01, ctypes.byref(saida))
    if not ok:
        raise RuntimeError("O Windows não conseguiu abrir o cofre. Ele só abre no mesmo PC e no mesmo "
                           "usuário do Windows que o criou. Recrie as senhas com GERENCIAR_SENHAS.bat.")
    try:
        return ctypes.string_at(saida.pbData, saida.cbData)
    finally:
        kernel32.LocalFree(ctypes.cast(saida.pbData, ctypes.c_void_p))


# ---------------- Senha mestra ----------------
_senha_cache = None


def _senha(confirmar=False):
    global _senha_cache
    if _senha_cache:
        return _senha_cache
    s = os.environ.get("COFRE_SENHA")
    if not s:
        if not sys.stdin or not sys.stdin.isatty():
            raise RuntimeError("Cofre no modo senha: defina COFRE_SENHA no .env ou rode o agente numa janela.")
        s = getpass.getpass("Senha mestra do cofre: ")
        if confirmar and getpass.getpass("Repita a senha mestra: ") != s:
            raise RuntimeError("As senhas não conferem.")
    if len(s) < 8:
        raise RuntimeError("A senha mestra precisa ter pelo menos 8 caracteres.")
    _senha_cache = s
    return s


def _chave(senha: str, sal: bytes) -> bytes:
    import hashlib
    k = hashlib.scrypt(senha.encode("utf-8"), salt=sal, n=2 ** 15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=32)
    return base64.urlsafe_b64encode(k)


# ---------------- Ler / gravar ----------------
def _vazio():
    # plataformas: "*" = login padrão (todos os painéis); "host" = login de um endereço específico
    # paineis: login da plataforma para um painel específico (pelo nome cadastrado na central)
    # *_id: senhas cadastradas pela central, guardadas pelo id do equipamento (não dependem do nome)
    return {"plataformas": {}, "paineis": {}, "equipamentos": {}, "equipamentos_id": {}, "paineis_id": {}}


_cache = {"mtime": None, "dados": None}


def ler():
    """Devolve o conteúdo do cofre (dict). Cofre inexistente = vazio."""
    if not os.path.exists(COFRE):
        return _vazio()
    mt = os.path.getmtime(COFRE)
    if _cache["mtime"] == mt and _cache["dados"] is not None:
        return _cache["dados"]
    raw = open(COFRE, "rb").read()
    if raw[:4] != MAGIC:
        raise RuntimeError("cofre.dat inválido ou corrompido.")
    modo, corpo = raw[4:5], raw[5:]
    if modo == b"D":
        plano = _dpapi(corpo, proteger=False)
    elif modo == b"S":
        from cryptography.fernet import Fernet, InvalidToken
        sal, tok = corpo[:16], corpo[16:]
        try:
            plano = Fernet(_chave(_senha(), sal)).decrypt(tok)
        except InvalidToken:
            raise RuntimeError("Senha mestra do cofre incorreta.")
    else:
        raise RuntimeError("Modo do cofre desconhecido.")
    dados = {**_vazio(), **json.loads(plano.decode("utf-8"))}
    _cache.update(mtime=mt, dados=dados)
    return dados


def gravar(dados, modo=None):
    modo = modo or _modo_atual() or _modo_padrao()
    plano = json.dumps(dados, ensure_ascii=False).encode("utf-8")
    if modo == "dpapi":
        corpo = b"D" + _dpapi(plano, proteger=True)
    else:
        from cryptography.fernet import Fernet
        sal = os.urandom(16)
        corpo = b"S" + sal + Fernet(_chave(_senha(confirmar=not os.path.exists(COFRE)), sal)).encrypt(plano)
    tmp = COFRE + ".tmp"
    with open(tmp, "wb") as f:
        f.write(MAGIC + corpo)
    os.replace(tmp, COFRE)
    _cache.update(mtime=None, dados=None)


def _modo_atual():
    if not os.path.exists(COFRE):
        return None
    m = open(COFRE, "rb").read(5)[4:5]
    return {b"D": "dpapi", b"S": "senha"}.get(m)


# ---------------- Consultas usadas pelo agente ----------------
def _por_nome(grupo, nome):
    """Procura pelo nome ignorando maiúsculas e espaços nas pontas ("TV Produção" = "tv produção ")."""
    alvo = (nome or "").strip().casefold()
    for k, v in grupo.items():
        if k.strip().casefold() == alvo:
            return v
    return None


def senha_vnc(nome_equipamento, equipamento_id=None):
    d = ler()
    if equipamento_id and equipamento_id in d["equipamentos_id"]:
        return d["equipamentos_id"][equipamento_id].get("vnc_password")
    return (_por_nome(d["equipamentos"], nome_equipamento) or {}).get("vnc_password")


def login_plataforma(url, painel=None, painel_id=None):
    """Login da plataforma: 1º o do painel (pela central ou pelo nome), 2º o do endereço, 3º o padrão de todos."""
    d = ler()
    if painel_id and painel_id in d["paineis_id"]:
        return d["paineis_id"][painel_id]
    if painel:
        lg = _por_nome(d["paineis"], painel)
        if lg:
            return lg
    host = (urlparse(url).hostname or "").lower()
    return d["plataformas"].get(host) or d["plataformas"].get("*")


def importar_legado(apagar=True):
    """Importa o antigo credenciais.json (texto aberto) para o cofre e apaga o arquivo."""
    if not os.path.exists(LEGADO):
        return 0
    antigo = json.load(open(LEGADO, encoding="utf-8"))
    dados = ler()
    n = 0
    for nome, v in antigo.items():
        if nome in ("_plataforma", "plataforma") and isinstance(v, dict):
            dados["plataformas"]["*"] = {"usuario": v.get("usuario", ""), "senha": v.get("senha", "")}
            n += 1
        elif isinstance(v, dict) and v.get("vnc_password"):
            dados["equipamentos"][nome] = {"vnc_password": v["vnc_password"]}
            n += 1
    gravar(dados)
    if apagar:
        os.remove(LEGADO)
    return n


# ---------------- Menu ----------------
def _menu():
    print("\n=== Cofre de senhas · Uptime ===")
    print(f"Arquivo: {COFRE}")
    print(f"Proteção: {'Windows (DPAPI)' if (_modo_atual() or _modo_padrao()) == 'dpapi' else 'senha mestra'}")
    if os.path.exists(LEGADO):
        print("\nATENÇÃO: existe um credenciais.json com senhas em texto aberto. Use a opção 5.")
    while True:
        print("\n1) Ver o que está guardado (sem mostrar senhas)\n"
              "2) Login padrão da plataforma de monitoramento (vale para todos os painéis)\n"
              "3) Senha VNC de um computador\n"
              "4) Remover um item\n"
              "5) Importar credenciais.json e apagar o arquivo aberto\n"
              "6) Login de um painel específico (outro usuário para uma TV)\n"
              "0) Sair")
        op = input("Opção: ").strip()
        try:
            if op == "1":
                d = ler()
                print("\nLogin da plataforma:")
                for k, v in d["plataformas"].items():
                    print(f"  - {'(padrão, todos os painéis)' if k == '*' else 'endereço ' + k}: usuário {v.get('usuario', '')}, senha ******")
                for k, v in d["paineis"].items():
                    print(f"  - painel '{k}': usuário {v.get('usuario', '')}, senha ******")
                for v in d["paineis_id"].values():
                    print(f"  - painel '{v.get('nome', '?')}' (pela central): usuário {v.get('usuario', '')}, senha ******")
                if not d["plataformas"] and not d["paineis"]:
                    print("  (nenhum)")
                print("Equipamentos com senha VNC:")
                for k in d["equipamentos"]:
                    print(f"  - {k}")
                for v in d["equipamentos_id"].values():
                    print(f"  - {v.get('nome', '?')} (pela central)")
                if not d["equipamentos"] and not d["equipamentos_id"]:
                    print("  (nenhum)")
            elif op == "2":
                d = ler()
                print("Este login vale para todos os painéis que não tiverem um login próprio (opção 6).")
                usuario = input("Usuário/e-mail da plataforma: ").strip()
                senha = getpass.getpass("Senha da plataforma (não aparece ao digitar): ")
                if not usuario or not senha:
                    print("Nada gravado: usuário e senha são obrigatórios.")
                    continue
                d["plataformas"]["*"] = {"usuario": usuario, "senha": senha}
                gravar(d)
                print("Login padrão da plataforma guardado.")
            elif op == "6":
                d = ler()
                print("Use exatamente o mesmo nome do painel cadastrado na central (ex.: TV Produção).")
                nome = input("Nome do painel: ").strip()
                usuario = input("Usuário/e-mail da plataforma para este painel: ").strip()
                senha = getpass.getpass("Senha (não aparece ao digitar): ")
                if not nome or not usuario or not senha:
                    print("Nada gravado: nome, usuário e senha são obrigatórios.")
                    continue
                for k in [k for k in d["paineis"] if k.strip().casefold() == nome.casefold()]:
                    del d["paineis"][k]
                d["paineis"][nome] = {"usuario": usuario, "senha": senha}
                gravar(d)
                print(f"Login do painel '{nome}' guardado.")
            elif op == "3":
                d = ler()
                print("Use exatamente o mesmo nome do equipamento cadastrado na central.")
                nome = input("Nome do equipamento: ").strip()
                senha = getpass.getpass("Senha VNC (não aparece ao digitar): ")
                if not nome or not senha:
                    print("Nada gravado.")
                    continue
                d["equipamentos"][nome] = {"vnc_password": senha}
                gravar(d)
                print(f"Senha VNC de '{nome}' guardada.")
            elif op == "4":
                d = ler()
                itens = ([("plataformas", k) for k in d["plataformas"]] + [("paineis", k) for k in d["paineis"]]
                         + [("paineis_id", k) for k in d["paineis_id"]]
                         + [("equipamentos", k) for k in d["equipamentos"]] + [("equipamentos_id", k) for k in d["equipamentos_id"]])
                rotulo = {"plataformas": "Login da plataforma", "paineis": "Login do painel", "paineis_id": "Login do painel",
                          "equipamentos": "VNC", "equipamentos_id": "VNC"}
                def nome_item(g, k):
                    if g.endswith("_id"):
                        return f"{d[g][k].get('nome', '?')} (pela central)"
                    return "(padrão, todos os painéis)" if k == "*" else k
                for i, (g, k) in enumerate(itens, 1):
                    print(f"  {i}) {rotulo[g]}: {nome_item(g, k)}")
                if not itens:
                    print("  Cofre vazio.")
                    continue
                esc = input("Número para remover (vazio cancela): ").strip()
                if esc.isdigit() and 1 <= int(esc) <= len(itens):
                    g, k = itens[int(esc) - 1]
                    del d[g][k]
                    gravar(d)
                    print("Removido.")
            elif op == "5":
                if not os.path.exists(LEGADO):
                    print("Nenhum credenciais.json encontrado nesta pasta.")
                    continue
                n = importar_legado()
                print(f"{n} item(ns) importado(s). O credenciais.json foi apagado.")
            elif op == "0":
                return
        except Exception as e:
            print(f"Erro: {e}")


if __name__ == "__main__":
    _menu()
