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
# CONFIGURAÇÕES - altere aqui
# ============================================================
load_dotenv(dotenv_path=Path(__file__).parent / ".env")

DOMINIO = "RZA"
CPF     = "12177540755"
USUARIO = "gfranca"
SENHA   = os.getenv("SSW_SENHA") or getpass.getpass("Digite a senha SSW: ")

PASTA_DOWNLOAD = os.path.join(os.path.expanduser("~"), "Downloads", "SSW_Relatorios_073")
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

# Calcula o período: 1º dia do mês atual até D-1
hoje = date.today()
data_ini_date = hoje.replace(day=1)
data_fim_date = hoje - timedelta(days=1)
data_ini_str  = data_ini_date.strftime("%d%m%y")   # ex: "010226"
data_fim_str  = data_fim_date.strftime("%d%m%y")   # ex: "250226"

try:
    # ============================================================
    # PASSO 1 - LOGIN
    # ============================================================
    print(">>> [1/4] Fazendo login no SSW...")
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
    # PASSO 2 - NAVEGA PARA OPÇÃO 073 (ssw0332)
    # ============================================================
    print(">>> [2/4] Abrindo opção 073 - Consulta de CTRBs e OSs...")
    driver.get("https://sistema.ssw.inf.br/bin/ssw0332")
    wait.until(EC.url_contains("ssw0332"))
    print(">>> Tela 073 carregada.")

    # ============================================================
    # PASSO 3 - PREENCHE PERÍODO E CLICA EM ARQUIVO EXCEL
    # ============================================================
    print(f">>> [3/4] Configurando período {data_ini_str} a {data_fim_str}...")

    campo_ini = wait.until(EC.element_to_be_clickable((By.ID, "per_ini_inc")))
    campo_ini.clear()
    campo_ini.send_keys(data_ini_str)
    campo_ini.send_keys(Keys.TAB)

    campo_fim = wait.until(EC.element_to_be_clickable((By.ID, "per_fin_inc")))
    campo_fim.clear()
    campo_fim.send_keys(data_fim_str)
    campo_fim.send_keys(Keys.TAB)

    print(">>> Período preenchido. Clicando em Arquivo Excel...")
    btn_excel = wait.until(EC.element_to_be_clickable((By.ID, "link_gera_excel")))
    driver.execute_script("arguments[0].click();", btn_excel)

    print(">>> Download iniciado! Aguardando 80 segundos para concluir...")
    time.sleep(80)
    print(f">>> Concluído! Arquivo salvo em: {PASTA_DOWNLOAD}")

    # ============================================================
    # PASSO 4 - CARREGA ARQUIVO NO POSTGRESQL
    # ============================================================
    print(">>> [4/4] Carregando arquivo no PostgreSQL...")
    from ssw_073_postgres import carregar_arquivo
    carregar_arquivo(PASTA_DOWNLOAD, data_ini_date, data_fim_date)

except Exception as e:
    print(f"\nERRO: {e}")
    driver.save_screenshot("erro_ssw073.png")
    print("Screenshot do erro salvo em: erro_ssw073.png")

finally:
    driver.quit()
