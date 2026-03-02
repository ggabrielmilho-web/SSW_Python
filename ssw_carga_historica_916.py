import os
import time
import glob
import logging
import getpass
import calendar
from datetime import date
from pathlib import Path

from dotenv import load_dotenv
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.options import Options

import psycopg2

# ============================================================
# CONFIGURAÇÃO
# ============================================================
load_dotenv(dotenv_path=Path(__file__).parent / ".env")

DOMINIO  = "RZA"
CPF      = "12177540755"
USUARIO  = "gfranca"
SENHA    = os.getenv("SSW_SENHA") or getpass.getpass("Digite a senha SSW: ")

MES_INICIO     = date(2021, 2, 1)   # primeiro mês a carregar
MES_FIM        = None               # None = processa até o mês atual
SLEEP_MESES    = 30                  # segundos de pausa entre meses
SLEEP_DOWNLOAD = 60                  # segundos aguardando o download concluir

PASTA_DOWNLOAD = os.path.join(os.path.expanduser("~"), "Downloads", "SSW_Relatorios_916")
os.makedirs(PASTA_DOWNLOAD, exist_ok=True)

# ============================================================
# LOGGING — arquivo acumulativo + console
# ============================================================
log_path = Path(__file__).parent / "ssw_carga_historica_916.log"
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s %(levelname)s %(message)s',
    handlers=[
        logging.FileHandler(log_path, encoding='utf-8'),
        logging.StreamHandler(),
    ]
)
log = logging.getLogger(__name__)


# ============================================================
# FUNÇÕES AUXILIARES
# ============================================================

def proximo_mes(d: date) -> date:
    if d.month == 12:
        return d.replace(year=d.year + 1, month=1, day=1)
    return d.replace(month=d.month + 1, day=1)


def meses_para_processar():
    """Gera lista de (data_inicio, data_fim) do MES_INICIO até MES_FIM (ou hoje)."""
    meses = []
    mes = MES_INICIO
    hoje = date.today()
    mes_atual = hoje.replace(day=1)
    limite = MES_FIM.replace(day=1) if MES_FIM else mes_atual
    while mes <= limite:
        ultimo_dia = calendar.monthrange(mes.year, mes.month)[1]
        if MES_FIM:
            data_fim = min(mes.replace(day=ultimo_dia), MES_FIM)
        elif mes == mes_atual:
            # Mês corrente: usa D-1 como fim (igual ao script diário)
            data_fim = hoje.replace(day=hoje.day - 1)
        else:
            data_fim = mes.replace(day=ultimo_dia)
        meses.append((mes, data_fim))
        mes = proximo_mes(mes)
    return meses


def conectar_banco():
    conn_params = {
        'host': os.getenv('DB_HOST', 'localhost'),
        'port': int(os.getenv('DB_PORT', 5432)),
        'dbname': os.getenv('DB_NAME', 'postgres'),
        'user': os.getenv('DB_USER', 'postgres'),
    }
    pwd = os.getenv('DB_PASSWORD', '').strip()
    if pwd:
        conn_params['password'] = pwd
    return psycopg2.connect(**conn_params)


def mes_ja_carregado(conn, data_ini: date, data_fim: date) -> bool:
    """Retorna True se já existem manifestos no período — permite retomar sem duplicar."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM manifestos "
            "WHERE data_emissao BETWEEN %s AND %s LIMIT 1",
            (data_ini, data_fim)
        )
        return cur.fetchone() is not None


def aguardar_download(driver, wait, pasta: str) -> str:
    """
    Navega para ssw1440, aguarda o botão 'Baixar' e clica.
    Retorna o caminho do arquivo recém-baixado.
    """
    driver.get("https://sistema.ssw.inf.br/bin/ssw1440")
    wait.until(EC.url_contains("ssw1440"))

    arquivos_antes = set(glob.glob(os.path.join(pasta, '*')))

    max_espera = 180
    inicio = time.time()
    primeiro_link = None

    while True:
        try:
            primeiro_link = driver.find_element(
                By.XPATH, "(//tr//td//a[@class='sra'])[1]"
            )
            if "Baixar" in primeiro_link.text:
                break
            else:
                log.info(f"    Fila: '{primeiro_link.text}', aguardando 10s...")
        except Exception:
            log.info("    Aguardando tabela da fila carregar...")

        if time.time() - inicio > max_espera:
            raise TimeoutError("Timeout: relatório não ficou disponível em 3 minutos.")

        time.sleep(10)
        driver.refresh()

    try:
        driver.execute_script("arguments[0].scrollIntoView(true);", primeiro_link)
        driver.execute_script("arguments[0].click();", primeiro_link)
    except Exception:
        pass  # ChromeDriver pode perder a sessão ao iniciar download — normal

    log.info(f"    Download iniciado. Aguardando {SLEEP_DOWNLOAD}s...")
    time.sleep(SLEEP_DOWNLOAD)

    arquivos_depois = set(glob.glob(os.path.join(pasta, '*')))
    novos = arquivos_depois - arquivos_antes
    if not novos:
        raise FileNotFoundError("Nenhum arquivo novo detectado após o download.")

    return max(novos, key=os.path.getmtime)


# ============================================================
# EXECUÇÃO PRINCIPAL
# ============================================================

def main():
    meses = meses_para_processar()
    total = len(meses)
    log.info(f"=== Carga histórica 916 iniciada — {total} meses a processar ===")
    log.info(f"    Período: {meses[0][0]} a {meses[-1][1]}")

    conn_check = conectar_banco()

    from ssw_916_postgres import carregar_arquivo_path

    options = Options()
    options.add_experimental_option("prefs", {
        "download.default_directory": PASTA_DOWNLOAD,
        "download.prompt_for_download": False,
        "download.directory_upgrade": True,
        "safebrowsing.enabled": True,
    })
    driver = webdriver.Chrome(options=options)
    wait = WebDriverWait(driver, 30)

    try:
        # ── Login (uma única vez) ──────────────────────────────────
        log.info("Fazendo login no SSW...")
        driver.get("https://sistema.ssw.inf.br/bin/ssw0422")
        wait.until(EC.presence_of_element_located((By.ID, "1")))
        driver.find_element(By.ID, "1").send_keys(DOMINIO)
        driver.find_element(By.ID, "2").send_keys(CPF)
        driver.find_element(By.ID, "3").send_keys(USUARIO)
        driver.find_element(By.ID, "4").send_keys(SENHA)
        driver.find_element(By.ID, "5").click()
        wait.until(EC.url_contains("menu01"))
        log.info("Login OK! Aguardando menu carregar...")
        time.sleep(10)

        # ── Loop mês a mês ────────────────────────────────────────
        for i, (data_ini, data_fim) in enumerate(meses, 1):
            mes_label = data_ini.strftime('%m/%Y')
            log.info(f"[{i}/{total}] Mês {mes_label}  ({data_ini} → {data_fim})")

            try:
                if mes_ja_carregado(conn_check, data_ini, data_fim):
                    log.info(f"[{i}/{total}] SKIP — {mes_label} já existe no banco.")
                    continue

                # Navega para a tela 916
                driver.get("https://sistema.ssw.inf.br/bin/ssw0286")
                wait.until(EC.url_contains("ssw0286"))

                ini_str = data_ini.strftime('%d%m%y')   # ex: "010221"
                fim_str = data_fim.strftime('%d%m%y')   # ex: "280221"

                # ID 1 = data início
                campo_de = wait.until(EC.element_to_be_clickable((By.ID, "1")))
                campo_de.click()
                campo_de.clear()
                campo_de.send_keys(ini_str)
                campo_de.send_keys(Keys.TAB)
                time.sleep(1)  # SSW auto-preenche campo 2 com mesmo valor

                # ID 2 = data fim — Ctrl+A substitui o auto-preenchimento
                campo_ate = driver.find_element(By.ID, "2")
                campo_ate.send_keys(Keys.CONTROL + 'a')
                campo_ate.send_keys(fim_str)
                campo_ate.send_keys(Keys.TAB)
                time.sleep(1)

                # ID 8 = play
                driver.find_element(By.ID, "8").click()
                log.info("    Relatório enfileirado. Aguardando 5s...")
                time.sleep(5)

                # Aguarda download e obtém o caminho do arquivo
                arquivo_novo = aguardar_download(driver, wait, PASTA_DOWNLOAD)
                log.info(f"    Arquivo: {os.path.basename(arquivo_novo)}")

                # ETL — passa datas explicitamente para o DELETE do período correto
                carregar_arquivo_path(arquivo_novo, data_ini, data_fim)
                log.info(f"[{i}/{total}] SUCESSO — {mes_label}")

            except Exception as e:
                log.error(f"[{i}/{total}] ERRO — {mes_label}: {e}", exc_info=True)
                try:
                    driver.save_screenshot(
                        str(Path(__file__).parent / f"erro_916_{data_ini.strftime('%Y%m')}.png")
                    )
                except Exception:
                    pass

            finally:
                if i < total:
                    log.info(f"    Aguardando {SLEEP_MESES}s antes do próximo mês...")
                    time.sleep(SLEEP_MESES)

        log.info("=== Carga histórica 916 finalizada ===")

    except Exception as e:
        log.critical(f"Erro fatal fora do loop de meses: {e}", exc_info=True)
        try:
            driver.save_screenshot(str(Path(__file__).parent / "erro_916_fatal.png"))
        except Exception:
            pass

    finally:
        conn_check.close()
        input("\nPressione ENTER para fechar o navegador...")
        driver.quit()


if __name__ == '__main__':
    main()
