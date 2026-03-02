import os
import time
import getpass
from datetime import date, timedelta
from pathlib import Path
from dotenv import load_dotenv
from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.chrome.options import Options

# ============================================================
# CONFIGURAÇÕES
# ============================================================
load_dotenv(dotenv_path=Path(__file__).parent / ".env")

DOMINIO = "RZA"
CPF     = "12177540755"
USUARIO = "gfranca"
SENHA   = os.getenv("SSW_SENHA") or getpass.getpass("Digite a senha SSW: ")

PASTA_DOWNLOAD = os.path.join(os.path.expanduser("~"), "Downloads", "SSW_Relatorios_477")
os.makedirs(PASTA_DOWNLOAD, exist_ok=True)

# ============================================================
# INICIALIZA O CHROME
# ============================================================
options = Options()
options.add_experimental_option("prefs", {
    "download.default_directory": PASTA_DOWNLOAD,
    "download.prompt_for_download": False,
    "download.directory_upgrade": True,
    "safebrowsing.enabled": True
})
# options.add_argument("--headless")  # descomente para rodar sem abrir janela

driver = webdriver.Chrome(options=options)
wait = WebDriverWait(driver, 30)

try:
    # ============================================================
    # PASSO 1 - LOGIN
    # ============================================================
    print(">>> [1/5] Fazendo login no SSW...")
    driver.get("https://sistema.ssw.inf.br/bin/ssw0422")
    wait.until(EC.presence_of_element_located((By.ID, "1")))
    driver.find_element(By.ID, "1").send_keys(DOMINIO)  # Domínio
    driver.find_element(By.ID, "2").send_keys(CPF)       # CPF
    driver.find_element(By.ID, "3").send_keys(USUARIO)   # Usuário
    driver.find_element(By.ID, "4").send_keys(SENHA)     # Senha
    driver.find_element(By.ID, "5").click()              # Botão ►
    wait.until(EC.url_contains("menu01"))
    print(">>> Login OK! Menu principal carregado.")
    time.sleep(10)  # aguarda o menu carregar completamente

    # ============================================================
    # PASSO 2 - NAVEGA PARA OPÇÃO 477 (ssw0099)
    # ============================================================
    print(">>> [2/5] Abrindo opção 477...")
    driver.get("https://sistema.ssw.inf.br/bin/ssw0099")
    wait.until(EC.url_contains("ssw0099"))
    print(">>> Tela 477 carregada.")

    # ============================================================
    # PASSO 3 - CONFIGURA FILTROS E DISPARA RELATÓRIO
    # ============================================================
    print(">>> [3/5] Configurando filtros e disparando relatório...")

    # Período de entrada do doc fiscal: 1º dia do mês até D-1 (ontem)
    data_ini = date.today().replace(day=1).strftime("%d%m%y")          # ex: "010226"
    data_fim = (date.today() - timedelta(days=1)).strftime("%d%m%y")   # ex: "250226"
    print(f">>> Período entrada doc fiscal: {data_ini} a {data_fim}")

    driver.execute_script("""
        document.getElementById('data_ini_entrada_doc_fiscal').value = arguments[0];
        document.getElementById('data_fin_entrada_doc_fiscal').value = arguments[1];
        document.getElementById('sit_desp').value = 'T';
    """, data_ini, data_fim)
    print(">>> Campos preenchidos via JS.")

    # Clica no link "Arquivo Excel" para disparar o download/geração
    link_excel = wait.until(EC.element_to_be_clickable((By.ID, "link_excel")))
    driver.execute_script("arguments[0].scrollIntoView(true);", link_excel)
    driver.execute_script("arguments[0].click();", link_excel)
    print(">>> Clique em 'Arquivo Excel' realizado! Aguardando download...")
    time.sleep(60)
    print(f">>> Concluído! Arquivo salvo em: {PASTA_DOWNLOAD}")

    # ============================================================
    # PASSO 6 - CARREGA ARQUIVO NO POSTGRESQL
    # ============================================================
    print(">>> [6/6] Carregando arquivo no PostgreSQL...")
    from ssw_477_postgres import carregar_arquivo
    carregar_arquivo(PASTA_DOWNLOAD)

except NotImplementedError as e:
    print(f"\nAVISO — implementação pendente: {e}")

except Exception as e:
    print(f"\nERRO: {e}")
    driver.save_screenshot("erro_ssw477.png")
    print("Screenshot do erro salvo em: erro_ssw477.png")

finally:
    driver.quit()
