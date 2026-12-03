"""Uptime - Login automático na plataforma de monitoramento e prévia das TVs.

Abre a página de monitoramento de cada TV num navegador invisível (Edge ou Chrome
já instalados no Windows), faz o login sozinho quando a página pedir e tira um
print. O print vira a "prévia" do cartão da TV na central.

O login é detectado de forma genérica: campo de senha visível na página (ou num
iframe). Se a sua plataforma tiver uma tela de login diferente, ajuste os
seletores PLATAFORMA_SEL_* no .env. A sessão fica salva em sessao_plataforma.json
(neste PC) para não logar toda vez.
"""
import os, subprocess, sys, time

import cofre

HERE = os.path.dirname(os.path.abspath(__file__))
import hashlib
from urllib.parse import urlparse


def _arquivo_sessao(login, url):
    """Uma sessão salva por usuário da plataforma, para um login não derrubar o outro."""
    if not login:
        return os.path.join(HERE, "sessao_plataforma.json")
    chave = f"{login['usuario'].strip().lower()}@{(urlparse(url).hostname or '').lower()}"
    return os.path.join(HERE, f"sessao_plataforma_{hashlib.md5(chave.encode()).hexdigest()[:10]}.json")

SEL_USUARIO = os.environ.get("PLATAFORMA_SEL_USUARIO") or (
    "input[type=email], input[name*=user i], input[name*=login i], input[name*=mail i], "
    "input[id*=user i], input[id*=login i], input[id*=mail i], input[type=text]")
SEL_SENHA = os.environ.get("PLATAFORMA_SEL_SENHA") or "input[type=password]"
SEL_BOTAO = os.environ.get("PLATAFORMA_SEL_BOTAO") or (
    "button[type=submit], input[type=submit], button:has-text('Entrar'), button:has-text('Acessar'), "
    "button:has-text('Login'), button:has-text('Sign in'), button:has-text('Log in')")
LOGIN_URL = os.environ.get("PLATAFORMA_LOGIN_URL", "").strip()
_esp = (os.environ.get("PREVIEW_WAIT") or "").strip()
# segundos para a página desenhar os gráficos depois de carregar; o 6 antigo (do .env.example) vira 3
ESPERA = 3.0 if _esp in ("", "6", "6.0") else float(_esp)
LARGURA, ALTURA = 1920, 1080

_JS_MARCAR_USUARIO = """(selSenha) => {
  const vis = e => !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length);
  let p; try { p = [...document.querySelectorAll(selSenha)].find(vis); } catch (e) { return false; }
  if (!p) return false;
  const escopo = p.form || document;
  const tipos = ['text', 'email', 'tel', ''];
  const campos = [...escopo.querySelectorAll('input')].filter(e => vis(e) && tipos.includes((e.getAttribute('type') || '').toLowerCase()));
  const antes = campos.filter(e => e.compareDocumentPosition(p) & Node.DOCUMENT_POSITION_FOLLOWING);
  const u = antes.pop() || campos[0];
  if (!u) return false;
  u.setAttribute('data-uptime-user', '1');
  return true;
}"""


class Plataforma:
    def __init__(self):
        self._pw = None
        self._browser = None

    # ---------- navegador ----------
    def _abrir_navegador(self):
        if self._browser and self._browser.is_connected():
            return self._browser
        from playwright.sync_api import sync_playwright
        if not self._pw:
            self._pw = sync_playwright().start()
        erros = []
        for canal in ("msedge", "chrome", None):  # usa o Edge do Windows; se não houver, Chrome; senão o Chromium do Playwright
            try:
                self._browser = self._pw.chromium.launch(channel=canal, headless=True) if canal \
                    else self._pw.chromium.launch(headless=True)
                return self._browser
            except Exception as e:
                erros.append(f"{canal or 'chromium'}: {str(e).splitlines()[0]}")
        print("Nenhum navegador encontrado. Instalando o Chromium do Playwright (uma vez só)...")
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=False)
        try:
            self._browser = self._pw.chromium.launch(headless=True)
            return self._browser
        except Exception:
            raise RuntimeError("Não consegui abrir um navegador para a prévia. " + " | ".join(erros))

    def fechar(self):
        try:
            if self._browser:
                self._browser.close()
            if self._pw:
                self._pw.stop()
        except Exception:
            pass
        self._browser = self._pw = None

    # ---------- login ----------
    @staticmethod
    def _quadro_de_login(page):
        """Devolve o frame (página ou iframe) que tem um campo de senha visível, ou None."""
        for fr in page.frames:
            try:
                if fr.locator(SEL_SENHA).locator("visible=true").count():
                    return fr
            except Exception:
                continue
        return None

    @staticmethod
    def _assentar(page, extra=0.0):
        try:
            # painéis que atualizam o tempo todo nunca ficam "parados": espera no máximo 5 s
            page.wait_for_load_state("networkidle", timeout=5000)
        except Exception:
            pass
        if extra:
            page.wait_for_timeout(int(extra * 1000))

    def _logar(self, page, url_destino, login=None):
        fr = self._quadro_de_login(page)
        if not fr and LOGIN_URL:
            page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=45000)
            self._assentar(page)
            fr = self._quadro_de_login(page)
        if not fr:
            return False  # não pediu login
        login = login or cofre.login_plataforma(url_destino) or cofre.login_plataforma(page.url)
        if not login:
            raise RuntimeError("A página pediu login, mas não há usuário e senha para ela. Na central: Editar este "
                               "painel › Login da plataforma só para este painel (ou Conta › Login padrão da plataforma).")
        senha = fr.locator(SEL_SENHA).locator("visible=true").first
        if os.environ.get("PLATAFORMA_SEL_USUARIO"):
            usuario = fr.locator(SEL_USUARIO).locator("visible=true")
        else:
            # campo de usuário = último campo de texto/e-mail visível antes da senha, no mesmo formulário
            achou = fr.evaluate(_JS_MARCAR_USUARIO, SEL_SENHA)
            usuario = fr.locator("[data-uptime-user]") if achou else fr.locator(SEL_USUARIO).locator("visible=true")
        if usuario.count():
            usuario.first.fill(login["usuario"])
        senha.fill(login["senha"])
        botao = fr.locator(SEL_BOTAO).locator("visible=true")
        if botao.count():
            botao.first.click()
        else:
            senha.press("Enter")
        try:
            page.wait_for_load_state("domcontentloaded", timeout=20000)
        except Exception:
            pass
        self._assentar(page, 1.5)
        if self._quadro_de_login(page):
            raise RuntimeError("A página recusou o login (a tela de login continua aberta). Se esta página usa outro "
                               "usuário, cadastre em Editar este painel › Login da plataforma só para este painel.")
        return True

    # ---------- prévia ----------
    def capturar(self, url, destino_png, painel=None, painel_id=None):
        """Abre a URL (logando se preciso) e salva um print em destino_png. Devolve uma mensagem curta."""
        if not url or not url.lower().startswith(("http://", "https://")):
            raise RuntimeError("Endereço do monitoramento inválido. Use o endereço completo, com http:// ou https://.")
        login = cofre.login_plataforma(url, painel, painel_id)
        sessao = _arquivo_sessao(login, url)
        br = self._abrir_navegador()
        ctx = br.new_context(viewport={"width": LARGURA, "height": ALTURA}, ignore_https_errors=True,
                             storage_state=sessao if os.path.exists(sessao) else None, locale="pt-BR")
        try:
            page = ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            self._assentar(page)
            logou = self._logar(page, url, login)
            if logou:
                ctx.storage_state(path=sessao)
                if page.url.rstrip("/") != url.rstrip("/"):
                    page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    self._assentar(page)
            page.wait_for_timeout(int(ESPERA * 1000))
            page.screenshot(path=destino_png, full_page=False)
            ctx.storage_state(path=sessao)
            return "ok (login feito)" if logou else "ok"
        finally:
            ctx.close()
