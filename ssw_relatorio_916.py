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

PASTA_DOWNLOAD = os.path.join(os.path.expanduser("~"), "Downloads", "SSW_Relatorios_916")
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
    print(">>> [1/6] Fazendo login no SSW...")
    driver.get("https://sistema.ssw.inf.br/bin/ssw0422")
    wait.until(EC.presence_of_element_located((By.ID, "1")))
    driver.find_element(By.ID, "1").send_keys(DOMINIO)
    driver.find_element(By.ID, "2").send_keys(CPF)
    driver.find_element(By.ID, "3").send_keys(USUARIO)
    driver.find_element(By.ID, "4").send_keys(SENHA)
    driver.find_element(By.ID, "5").click()
    wait.until(EC.url_contains("menu01"))
    print(">>> Login OK! Menu principal carregado.")
    time.sleep(10)  # aguarda o menu carregar completamente

    # ============================================================
    # PASSO 2 - NAVEGA PARA OPÇÃO 916 (ssw0286)
    # ============================================================
    print(">>> [2/6] Abrindo opção 916 - Gera BD de Manifestos...")
    driver.get("https://sistema.ssw.inf.br/bin/ssw0286")
    wait.until(EC.url_contains("ssw0286"))
    print(">>> Tela 916 carregada.")

    # ============================================================
    # PASSO 3 - PREENCHE PERÍODO E CLICA PLAY
    # ============================================================
    print(">>> [3/6] Configurando período e disparando relatório...")

    # Período: 1º dia do mês atual até ontem (D-1)
    primeiro_dia = date.today().replace(day=1).strftime("%d%m%y")   # ex: "010226"
    ontem        = (date.today() - timedelta(days=1)).strftime("%d%m%y")  # ex: "250226"
    print(f">>> Período: {primeiro_dia} até {ontem}")

    # ID 1 = data inicial — TAB move o foco automaticamente para o campo 2
    campo_de = wait.until(EC.element_to_be_clickable((By.ID, "1")))
    campo_de.click()
    campo_de.clear()
    campo_de.send_keys(primeiro_dia)
    campo_de.send_keys(Keys.TAB)
    time.sleep(1)  # aguarda JS do campo 1 e auto-preenchimento do campo 2

    # ID 2 = data final — foco já está aqui após o TAB acima
    # Ctrl+A seleciona o valor auto-preenchido e send_keys substitui sem acionar JS extra
    campo_ate = driver.find_element(By.ID, "2")
    campo_ate.send_keys(Keys.CONTROL + 'a')
    campo_ate.send_keys(ontem)
    campo_ate.send_keys(Keys.TAB)
    time.sleep(1)  # aguarda JS de validação do campo 2

    # ID 8 = botão Play ►
    driver.find_element(By.ID, "8").click()
    print(">>> Relatório enfileirado! Aguardando 5 segundos...")
    time.sleep(5)

    # ============================================================
    # PASSO 4 - NAVEGA DIRETO PARA OPÇÃO 156 (ssw1440)
    # ============================================================
    print(">>> [4/6] Navegando para a fila de downloads (opção 156)...")
    driver.get("https://sistema.ssw.inf.br/bin/ssw1440")

    # ============================================================
    # PASSO 5 - TELA 156 (ssw1440) - AGUARDA E CLICA EM "Baixar"
    # ============================================================
    wait.until(EC.url_contains("ssw1440"))
    print(">>> [5/6] Aguardando a primeira linha ficar disponível para download...")

    max_espera = 120  # 2 minutos máximo
    inicio = time.time()
    primeiro_link = None

    while True:
        try:
            primeiro_link = driver.find_element(
                By.XPATH, "(//tr//td//a[@class='sra'])[1]"
            )
            if "Baixar" in primeiro_link.text:
                print(">>> Relatório disponível! Iniciando download...")
                break
            else:
                print(f">>> Primeira linha com '{primeiro_link.text}', aguardando 10s...")
        except Exception:
            print(">>> Aguardando tabela carregar...")

        if time.time() - inicio > max_espera:
            raise Exception("Timeout: relatório não ficou disponível em 2 minutos.")

        time.sleep(10)
        driver.refresh()

    try:
        driver.execute_script("arguments[0].scrollIntoView(true);", primeiro_link)
        driver.execute_script("arguments[0].click();", primeiro_link)
    except Exception:
        pass  # ChromeDriver pode perder a sessão ao iniciar download — normal
    print(">>> Download iniciado! Aguardando 60 segundos para concluir...")
    time.sleep(60)
    print(f">>> Arquivo salvo em: {PASTA_DOWNLOAD}")

    # ============================================================
    # PASSO 6 - CARREGA ARQUIVO NO POSTGRESQL
    # ============================================================
    print(">>> [6/6] Carregando arquivo no PostgreSQL...")
    from ssw_916_postgres import carregar_arquivo
    carregar_arquivo(PASTA_DOWNLOAD)

except Exception as e:
    print(f"\nERRO: {e}")
    driver.save_screenshot("erro_ssw_916.png")
    print("Screenshot do erro salvo em: erro_ssw_916.png")

finally:
    driver.quit()
