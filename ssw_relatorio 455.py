import os
import time
import getpass
from datetime import date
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

PASTA_DOWNLOAD = os.path.join(os.path.expanduser("~"), "Downloads", "SSW_Relatorios")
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
    # PASSO 2 - NAVEGA PARA OPÇÃO 455 (ssw0230)
    # ============================================================
    print(">>> [2/5] Abrindo opção 455 - Fretes Expedidos/Recebidos...")
    driver.get("https://sistema.ssw.inf.br/bin/ssw0230")
    wait.until(EC.url_contains("ssw0230"))
    print(">>> Tela 455 carregada.")

    # ============================================================
    # PASSO 3 - AJUSTA DATA INICIAL, ARQUIVO="E" E CLICA PLAY
    # ============================================================
    print(">>> [3/5] Configurando filtro Arquivo=E e disparando relatório...")

    # Preenche a primeira data do Período de Autorização com o 1º dia do mês atual
    primeiro_dia_mes = date.today().replace(day=1).strftime("%d%m%y")  # ex: "010226"
    print(f">>> Ajustando período de autorização: {primeiro_dia_mes} até D-1...")
    campo_data_de = wait.until(EC.element_to_be_clickable((By.ID, "11")))
    campo_data_de.clear()
    campo_data_de.send_keys(primeiro_dia_mes)
    campo_data_de.send_keys(Keys.TAB)  # dispara validação JS do campo

    # Seta Dados complementares: A (ID 37), I (ID 38), K (ID 39) — sem eventos para não corromper datas
    driver.execute_script("""
        document.getElementById('37').value = 'A';
        document.getElementById('38').value = 'I';
        document.getElementById('39').value = 'K';
    """)
    print(">>> Dados complementares definidos como A, I, K.")

    campo_arquivo = wait.until(EC.element_to_be_clickable((By.ID, "35")))
    campo_arquivo.clear()
    campo_arquivo.send_keys("E")
    driver.find_element(By.ID, "40").click()  # Botão Play ►
    print(">>> Relatório enfileirado! Aguardando 5 segundos...")
    time.sleep(5)

    # ============================================================
    # PASSO 4 - NAVEGA DIRETO PARA OPÇÃO 156 (ssw1440)
    # ============================================================
    print(">>> [4/5] Navegando para a fila de downloads (opção 156)...")
    driver.get("https://sistema.ssw.inf.br/bin/ssw1440")

    # ============================================================
    # PASSO 5 - TELA 156 (ssw1440) - CLICA NO PRIMEIRO "Baixar"
    # ============================================================
    wait.until(EC.url_contains("ssw1440"))
    print(">>> [5/5] Aguardando a primeira linha ficar disponível para download...")

    max_espera = 120  # 2 minutos máximo
    inicio = time.time()
    primeiro_link = None

    while True:
        try:
            # Pega o link da PRIMEIRA linha (seja "Baixar" ou "Interromper")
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
    print(f">>> Concluído! Arquivo salvo em: {PASTA_DOWNLOAD}")

    # ============================================================
    # PASSO 6 - CARREGA ARQUIVO NO POSTGRESQL
    # ============================================================
    print(">>> [6/6] Carregando arquivo no PostgreSQL...")
    from ssw_455_postgres import carregar_arquivo
    carregar_arquivo(PASTA_DOWNLOAD)

except Exception as e:
    print(f"\nERRO: {e}")
    driver.save_screenshot("erro_ssw.png")
    print("Screenshot do erro salvo em: erro_ssw.png")

finally:
    driver.quit()
