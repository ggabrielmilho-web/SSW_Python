"""
Robô do CAIS (bomba interna) — SIGA https://siga.br.com.br/
Baixa o "Extrato de Movimentação" em Excel e carrega no Postgres (abastecimentos_cais).

Uso:
    python cais_relatorio.py                                  # padrão: dia 1 do mês passado até hoje
    python cais_relatorio.py --de 2026-01-01 --ate 2026-12-01 # período livre (carga histórica)
    python cais_relatorio.py --sem-carga                      # só baixa, não grava no banco

O período padrão começa no mês anterior de propósito: se o robô ficar parado alguns dias
(senha, máquina desligada), a próxima execução recupera sozinha, inclusive na virada do mês.
A carga substitui o período baixado, então rodar de novo não duplica.

Credenciais no .env: CAIS_USUARIO, CAIS_SENHA
"""
import argparse
import glob
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.common.exceptions import ElementClickInterceptedException, TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait

# ============================================================
# CONFIGURAÇÕES
# ============================================================
BASE = Path(__file__).parent
load_dotenv(dotenv_path=BASE / ".env")

URL     = "https://siga.br.com.br/"
USUARIO = os.getenv("CAIS_USUARIO")
SENHA   = os.getenv("CAIS_SENHA")

PASTA_DOWNLOAD = os.path.join(os.path.expanduser("~"), "Downloads", "CAIS_Relatorios")
os.makedirs(PASTA_DOWNLOAD, exist_ok=True)

ESPERA_DOWNLOAD_S = 120   # por mês
RECARGAS = 2              # 'Carregando' travado por cima do botão: recarrega a página até N vezes


def periodo_padrao():
    hoje = date.today()
    inicio_mes_passado = (hoje.replace(day=1) - timedelta(days=1)).replace(day=1)
    return inicio_mes_passado, hoje


def ler_args():
    p = argparse.ArgumentParser(description="Robô do CAIS (SIGA) — Extrato de Movimentação")
    p.add_argument("--de",  help="data inicial AAAA-MM-DD")
    p.add_argument("--ate", help="data final AAAA-MM-DD")
    p.add_argument("--sem-carga", action="store_true", help="só baixa o Excel, não grava no banco")
    a = p.parse_args()
    d_ini, d_fim = periodo_padrao()
    if a.de:
        d_ini = datetime.strptime(a.de, "%Y-%m-%d").date()
    if a.ate:
        d_fim = datetime.strptime(a.ate, "%Y-%m-%d").date()
    if d_ini > d_fim:
        p.error("--de maior que --ate")
    return d_ini, d_fim, a.sem_carga


def arquivos_prontos(pasta):
    """Arquivos completos da pasta (ignora download em andamento)."""
    return {
        f for f in glob.glob(os.path.join(pasta, "*"))
        if not f.endswith((".crdownload", ".tmp", ".part"))
    }


def esperar_download(pasta, antes, timeout):
    """Espera aparecer um arquivo novo e completo na pasta; devolve o caminho."""
    limite = time.time() + timeout
    while time.time() < limite:
        em_andamento = glob.glob(os.path.join(pasta, "*.crdownload"))
        novos = arquivos_prontos(pasta) - antes
        if novos and not em_andamento:
            novo = max(novos, key=os.path.getmtime)
            # garante que o tamanho parou de mudar
            t1 = os.path.getsize(novo)
            time.sleep(1.5)
            if os.path.getsize(novo) == t1 and t1 > 0:
                return novo
        time.sleep(1)
    raise TimeoutError(f"Download não terminou em {timeout}s (pasta {pasta})")


def set_valor(driver, el_id, valor):
    """Preenche um input pelo setter nativo e dispara input/change (funciona com type=date)."""
    driver.execute_script("""
        var el = document.getElementById(arguments[0]);
        var setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
        setter.call(el, arguments[1]);
        el.dispatchEvent(new Event('input',  {bubbles: true}));
        el.dispatchEvent(new Event('change', {bubbles: true}));
    """, el_id, valor)


def fechar_popups(driver, espera_s=6):
    """Fecha o vídeo tutorial (#modalWizard) e qualquer outro modal aberto por cima da tela.

    Depois do login o SGA abre "Dashboard - Geral" (vídeo) num modal com data-backdrop=static,
    que intercepta o clique no menu. Tenta o X do modal; se não achar, esconde pelo jQuery/Bootstrap.
    """
    limite = time.time() + espera_s
    fechou = 0
    while time.time() < limite:
        abertos = [m for m in driver.find_elements(By.CSS_SELECTOR, ".modal.show, #modalWizard")
                   if m.is_displayed()]
        if not abertos:
            if fechou:
                break
            time.sleep(0.5)          # o modal às vezes abre um instante depois do menu
            continue
        for m in abertos:
            xs = [b for b in m.find_elements(
                By.CSS_SELECTOR, "button.close, [data-dismiss='modal'], .close, [aria-label='Close']")
                if b.is_displayed()]
            try:
                if xs:
                    xs[0].click()
                else:
                    raise RuntimeError("sem X")
            except Exception:
                driver.execute_script("""
                    var m = arguments[0];
                    if (window.jQuery) { jQuery(m).modal('hide'); }
                    m.classList.remove('show'); m.style.display = 'none';
                    document.querySelectorAll('.modal-backdrop').forEach(b => b.remove());
                    document.body.classList.remove('modal-open');
                """, m)
            fechou += 1
        time.sleep(1)
    # sobra de backdrop também intercepta clique
    driver.execute_script("""
        if (!document.querySelector('.modal.show')) {
            document.querySelectorAll('.modal-backdrop').forEach(b => b.remove());
            document.body.classList.remove('modal-open');
        }
    """)
    if fechou:
        print(f">>> Popup fechado ({fechou}).")


def esperar_carregando(driver, timeout=90):
    """Espera sumir a tela de 'carregando' (div.carregando) que o SGA põe por cima de tudo."""
    WebDriverWait(driver, timeout).until(lambda d: not any(
        e.is_displayed() for e in d.find_elements(By.CSS_SELECTOR, ".carregando")))


class CarregandoTravado(RuntimeError):
    """A tela de 'Carregando' (logo da Vibra) ficou por cima do botão e não saiu."""


def quem_cobre(driver, el):
    """None se o centro do elemento está livre; senão um resumo do elemento que está por cima dele.

    01/12/2026: o 'Carregando' do SGA (logo da Vibra) às vezes NÃO é o div.carregando que a espera
    olhava — ficava por cima do Filtrar e o clique era interceptado. Agora o robô pergunta à página o que
    está exatamente no ponto do botão, seja qual for o nome do elemento."""
    return driver.execute_script("""
        var el = arguments[0];
        el.scrollIntoView({block: 'center'});
        var r = el.getBoundingClientRect();
        var x = r.left + r.width / 2, y = r.top + r.height / 2;
        var topo = document.elementFromPoint(x, y);
        if (!topo || topo === el || el.contains(topo)) return null;
        var s = topo.tagName.toLowerCase() + (topo.id ? '#' + topo.id : '')
              + (topo.className && typeof topo.className === 'string' ? '.' + topo.className.trim().split(/\\s+/).join('.') : '');
        var txt = (topo.innerText || '').trim().replace(/\\s+/g, ' ').slice(0, 40);
        return s + (txt ? ' "' + txt + '"' : '');
    """, el)


def clicar(driver, by, seletor, espera_livre_s=180):
    """Clica só quando NADA cobre o elemento (espera o 'Carregando' e fecha popup). Não liberou no tempo
    = CarregandoTravado (quem chama recarrega a página)."""
    limite = time.time() + espera_livre_s
    cobre = None
    while time.time() < limite:
        try:
            esperar_carregando(driver, timeout=max(5, int(limite - time.time())))
        except TimeoutException:
            pass
        fechar_popups(driver, espera_s=0.5)
        el = WebDriverWait(driver, 30).until(EC.element_to_be_clickable((by, seletor)))
        cobre = quem_cobre(driver, el)
        if not cobre:
            try:
                el.click()
                return
            except ElementClickInterceptedException as e:
                cobre = str(e).split('Other element would receive the click:')[-1][:160].strip()
        time.sleep(2)
    raise CarregandoTravado(f"'{seletor}' coberto por {cobre} há {espera_livre_s}s")


def fatias_mensais(d_ini, d_fim):
    """Quebra o período em meses de calendário (cada fatia bem abaixo do limite de 90 dias)."""
    atual = d_ini
    while atual <= d_fim:
        prox_mes = (atual.replace(day=28) + timedelta(days=4)).replace(day=1)
        yield atual, min(prox_mes - timedelta(days=1), d_fim)
        atual = prox_mes


def erro_de_validacao(driver):
    """Texto de aviso visível perto das datas (ex.: limite de 90 dias); '' se não houver."""
    return driver.execute_script("""
        var t = [];
        document.querySelectorAll('.invalid-feedback, .text-danger, small, span, div, p').forEach(function (el) {
            if (el.children.length || !el.offsetWidth) return;
            var s = (el.innerText || '').trim();
            if (/intervalo de pesquisa|n[aã]o pode ser superior|data inv[aá]lida/i.test(s)) t.push(s);
        });
        return t.join(' | ');
    """)


def main():
    d_ini, d_fim, sem_carga = ler_args()
    if not USUARIO or not SENHA:
        raise SystemExit("CAIS_USUARIO / CAIS_SENHA ausentes no .env")

    print(f"=== CAIS (SIGA) — período {d_ini:%d/%m/%Y} a {d_fim:%d/%m/%Y} ===")

    options = Options()
    options.add_experimental_option("prefs", {
        "download.default_directory": PASTA_DOWNLOAD,
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "safebrowsing.enabled": True,
    })
    # options.add_argument("--headless=new")  # descomente para rodar sem abrir janela

    driver = webdriver.Chrome(options=options)
    driver.maximize_window()
    wait = WebDriverWait(driver, 30)

    baixados = []   # [(arquivo, inicio, fim)]
    try:
        # ------------------------------------------------------------
        # PASSO 1 - LOGIN
        # ------------------------------------------------------------
        print(">>> [1/4] Login...")
        driver.get(URL)
        wait.until(EC.element_to_be_clickable((By.ID, "inputLogin")))
        set_valor(driver, "inputLogin", USUARIO)
        set_valor(driver, "inputSenha", SENHA)
        driver.find_element(By.ID, "login").click()

        # login ok = o menu Relatórios aparece
        WebDriverWait(driver, 40).until(
            EC.element_to_be_clickable((By.CSS_SELECTOR, 'a[data-target="#collapseAcesso"]'))
        )
        print(">>> Login OK.")
        fechar_popups(driver)

        # ------------------------------------------------------------
        # PASSO 2 - RELATÓRIOS > EXTRATO DE MOVIMENTAÇÃO
        # ------------------------------------------------------------
        def abrir_extrato():
            print(">>> [2/4] Abrindo Extrato de Movimentação...")
            try:
                esperar_carregando(driver)
            except TimeoutException:
                pass
            link = driver.find_elements(By.CSS_SELECTOR, '#collapseAcesso a[alvo="abastecimento"]')
            if not (link and link[0].is_displayed()):
                clicar(driver, By.CSS_SELECTOR, 'a[data-target="#collapseAcesso"]')
                time.sleep(0.5)
            clicar(driver, By.CSS_SELECTOR, '#collapseAcesso a[alvo="abastecimento"]')
            wait.until(EC.presence_of_element_located((By.ID, "dataIni")))
            try:
                esperar_carregando(driver)
            except TimeoutException:
                pass
            wait.until(EC.element_to_be_clickable((By.ID, "filtrar")))
            time.sleep(1)
            fechar_popups(driver, espera_s=3)   # a tela do relatório pode ter o próprio tutorial

        def baixar_fatia(n, p_ini, p_fim):
            print(f">>> [3/4] ({n}) Filtrando {p_ini:%d/%m/%Y} a {p_fim:%d/%m/%Y}...")
            try:
                esperar_carregando(driver)
            except TimeoutException:
                pass
            # Data Início primeiro, depois Data Fim (a validação do fim olha o início)
            set_valor(driver, "dataIni", p_ini.isoformat())   # input type=date recebe AAAA-MM-DD
            time.sleep(0.5)
            set_valor(driver, "dataFim", p_fim.isoformat())
            time.sleep(0.5)
            lidas = driver.execute_script(
                "return [document.getElementById('dataIni').value, document.getElementById('dataFim').value];")
            if lidas != [p_ini.isoformat(), p_fim.isoformat()]:
                raise RuntimeError(f"Datas não ficaram no formulário: {lidas}")
            aviso = erro_de_validacao(driver)
            if aviso:
                raise RuntimeError(f"A tela recusou o período: {aviso}")
            clicar(driver, By.ID, "filtrar")
            time.sleep(2)
            try:
                esperar_carregando(driver, timeout=180)   # a grade do mês pode demorar
            except TimeoutException:
                pass                                      # o clicar do Excel espera o botão ficar livre
            time.sleep(1)

            print(f">>> [4/4] ({n}) Exportando Excel...")
            antes = arquivos_prontos(PASTA_DOWNLOAD)
            clicar(driver, By.ID, "exportar-excel")
            return esperar_download(PASTA_DOWNLOAD, antes, ESPERA_DOWNLOAD_S)

        abrir_extrato()

        # ------------------------------------------------------------
        # PASSO 3/4 - UM MÊS POR VEZ: DATAS + FILTRAR + EXCEL
        # O SGA recusa intervalo maior que 90 dias ("O intervalo de pesquisa não pode ser
        # superior a 90 dias"), então o período é quebrado em meses.
        # 01/12/2026: o 'Carregando' do SGA às vezes trava por cima do Filtrar. Aí o robô recarrega a
        # página, abre o Extrato de novo e refaz a fatia (até RECARGAS vezes), como se faria à mão.
        # ------------------------------------------------------------
        for n, (p_ini, p_fim) in enumerate(fatias_mensais(d_ini, d_fim), 1):
            for tentativa in range(RECARGAS + 1):
                try:
                    arquivo = baixar_fatia(n, p_ini, p_fim)
                    break
                except CarregandoTravado as e:
                    if tentativa == RECARGAS:
                        raise
                    print(f">>> 'Carregando' travado ({e}) — recarregando a página "
                          f"({tentativa + 1}/{RECARGAS})...")
                    driver.refresh()
                    time.sleep(3)
                    fechar_popups(driver, espera_s=4)
                    abrir_extrato()

            # renomeia com o período, para a pasta servir de histórico
            ext = os.path.splitext(arquivo)[1] or ".xlsx"
            destino = os.path.join(
                PASTA_DOWNLOAD,
                f"cais_{p_ini:%Y%m%d}_{p_fim:%Y%m%d}_{datetime.now():%Y%m%d_%H%M%S}{ext}")
            os.replace(arquivo, destino)
            print(f">>> Download OK: {destino}")
            baixados.append((destino, p_ini, p_fim))

    except Exception as e:
        print(f"\nERRO: {e}")
        shot = str(BASE / "erro_cais.png")
        driver.save_screenshot(shot)
        print(f"Screenshot salvo em: {shot}")
        raise
    finally:
        driver.quit()

    # ------------------------------------------------------------
    # CARGA NO POSTGRES
    # ------------------------------------------------------------
    if sem_carga:
        print(f">>> --sem-carga: {len(baixados)} arquivo(s) baixado(s), banco não foi tocado.")
        return
    from cais_postgres import carregar_arquivo
    for arquivo, p_ini, p_fim in baixados:
        carregar_arquivo(arquivo, p_ini, p_fim)


if __name__ == "__main__":
    main()
