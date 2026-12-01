# -*- coding: utf-8 -*-
"""Instala NO SERVIDOR (SLTBL-10, C:\\Automacoes\\SSW_Python) o robo do CAIS (bomba interna, SGA
https://siga.br.com.br/) combinado em 01/12/2026.

Os arquivos sao NOVOS e vao juntos, na mesma pasta do servidor (pendrive):
    cais_relatorio.py    cais_postgres.py    aplicar-cais.py
Nenhum arquivo que ja esta no servidor e alterado, a nao ser o .env, e so para ACRESCENTAR as chaves que
faltarem (com .bak antes, mesma codificacao e fim de linha): CAIS_USUARIO, CAIS_SENHA.

O robo grava SO na tabela nova abastecimentos_cais (e na view vw_cais_abastecimentos).
Nao mexe na abastecimentos_valecard nem no lote manual do CAIS.

O que faz:
  1. confere que os arquivos estao na pasta e que os scripts compilam;
  2. confere que selenium, pandas, openpyxl, psycopg2 e dotenv importam no .venv do servidor;
  3. completa o .env (a senha nao aparece na tela);
  4. com --carga-inicial: baixa e grava de 01/01/2026 ate hoje, um mes por vez (o SGA recusa mais de
     90 dias). Leva uns 3 minutos e abre o Chrome. Pode rodar de novo: substitui, nao duplica.

    C:\\Automacoes\\SSW_Python\\.venv\\Scripts\\python.exe C:\\Automacoes\\SSW_Python\\aplicar-cais.py
    C:\\Automacoes\\SSW_Python\\.venv\\Scripts\\python.exe C:\\Automacoes\\SSW_Python\\aplicar-cais.py --carga-inicial
"""
import getpass
import os
import py_compile
import shutil
import subprocess
import sys
from datetime import date, datetime

PASTA = os.path.dirname(os.path.abspath(__file__))
ROBO = "cais_relatorio.py"
CARGA = "cais_postgres.py"
ARQUIVOS = (ROBO, CARGA)
ENV = os.path.join(PASTA, ".env")
USUARIO_PADRAO = "RIZZA"
INICIO_CARGA = "2026-01-01"

CONFERE_IMPORT = (
    "import selenium, pandas, openpyxl, psycopg2, dotenv\n"
    "print('selenium', selenium.__version__, '| pandas', pandas.__version__)\n"
)


def ler_env():
    """(texto, codificacao, bom, quebra) do .env, para regravar igual."""
    bruto = open(ENV, "rb").read()
    bom = bruto.startswith(b"\xef\xbb\xbf")
    if bom:
        bruto = bruto[3:]
    try:
        texto, cod = bruto.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        texto, cod = bruto.decode("latin-1"), "latin-1"
    quebra = "\r\n" if "\r\n" in texto else "\n"
    return texto, cod, bom, quebra


def chaves_env(texto):
    out = {}
    for linha in texto.splitlines():
        s = linha.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def completar_env():
    if not os.path.exists(ENV):
        print(f"[env] nao achei {ENV}")
        return False
    texto, cod, bom, quebra = ler_env()
    tem = chaves_env(texto)
    novas = []
    if not tem.get("CAIS_USUARIO"):
        u = input(f"Usuario do SGA (CAIS) [Enter = {USUARIO_PADRAO}]: ").strip() or USUARIO_PADRAO
        novas.append(("CAIS_USUARIO", u))
    if not tem.get("CAIS_SENHA"):
        while True:
            s1 = getpass.getpass("Senha do SGA (CAIS) (digite; nao aparece na tela): ")
            s2 = getpass.getpass("Repita a senha: ")
            if s1 and s1 == s2:
                break
            print("  as duas nao bateram (ou vazia) - de novo")
        novas.append(("CAIS_SENHA", s1))
    if not novas:
        print("[ok] .env ja tem CAIS_USUARIO e CAIS_SENHA")
        return True

    copia = ENV + f".bak_{datetime.now():%Y%m%d_%H%M%S}"
    shutil.copy2(ENV, copia)
    bloco = [] if texto.endswith(("\n", "\r")) or not texto else [""]
    bloco += ["", "# CAIS - SGA https://siga.br.com.br/ (cais_relatorio.py, 01/12/2026)"]
    bloco += [f"{k}={v}" for k, v in novas]
    novo = texto + quebra.join(bloco) + quebra
    with open(ENV, "wb") as f:
        f.write((b"\xef\xbb\xbf" if bom else b"") + novo.encode(cod))

    conferido = chaves_env(ler_env()[0])
    faltou = [k for k, v in novas if conferido.get(k) != v]
    if faltou:
        print(f"[env] gravei mas nao li de volta: {faltou} - o original esta em {copia}")
        return False
    print(f"[ok] .env: acrescentei {', '.join(k for k, _ in novas)} (copia em {os.path.basename(copia)})")
    return True


def resumo_banco():
    """Mostra o que ficou na tabela, mes a mes."""
    codigo = (
        "from cais_postgres import conectar\n"
        "c = conectar(); cur = c.cursor()\n"
        "cur.execute(\"select to_char(data,'YYYY-MM'), count(1), round(sum(litros),2) "
        "from vw_cais_abastecimentos group by 1 order by 1\")\n"
        "print('  mes      abastec.   litros')\n"
        "for m, n, l in cur.fetchall(): print(f'  {m}  {n:8d}  {l:>10}')\n"
    )
    subprocess.run([sys.executable, "-c", codigo], cwd=PASTA)


def main():
    # aceita --carga-inicial mesmo se o colar trocar os dois tracos por um traco longo (– ou —)
    carga_inicial = any(a.lstrip("-–—").lower() == "carga-inicial" for a in sys.argv[1:])
    print(f"Pasta: {PASTA}  |  Python {sys.version.split()[0]}")
    faltam = [a for a in ARQUIVOS if not os.path.exists(os.path.join(PASTA, a))]
    if faltam:
        print(f"[falta] {', '.join(faltam)} - copie junto com este aplicador")
        return False
    print("[ok] arquivos no lugar")

    for a in ARQUIVOS:
        try:
            py_compile.compile(os.path.join(PASTA, a), doraise=True)
        except py_compile.PyCompileError as e:
            print(f"[script] {a} nao compila neste Python: {e}")
            return False
    print("[ok] os dois scripts compilam")

    r = subprocess.run([sys.executable, "-c", CONFERE_IMPORT], cwd=PASTA, capture_output=True, text=True)
    if r.returncode != 0:
        print("[import] falhou:\n" + r.stderr.strip()[-1200:])
        return False
    print("[ok] bibliotecas importam; " + r.stdout.strip())

    if not completar_env():
        return False

    py = os.path.join(PASTA, ".venv", "Scripts", "python.exe")
    eu = os.path.join(PASTA, "aplicar-cais.py")
    if not carga_inicial:
        resp = input(f"\nTudo conferido. Fazer AGORA a carga de {INICIO_CARGA[8:]}/{INICIO_CARGA[5:7]}/"
                     f"{INICIO_CARGA[:4]} ate hoje? (abre o Chrome, ~3 min) [s/N]: ").strip().lower()
        if resp not in ("s", "sim", "y"):
            print("Carga nao feita. Para fazer depois, rode de novo e responda s, ou:")
            print(f"     {py} {eu} --carga-inicial")
            return True

    hoje = date.today().isoformat()
    print(f"\nCarga inicial: {INICIO_CARGA} ate {hoje}, um mes por vez...")
    r = subprocess.run([sys.executable, ROBO, "--de", INICIO_CARGA, "--ate", hoje], cwd=PASTA)
    if r.returncode != 0:
        print("\n[carga] falhou - veja a mensagem acima e o print erro_cais.png nesta pasta.")
        print("Os meses que ja tinham sido gravados ficam; rodar de novo substitui, nao duplica.")
        return False
    print("\n[ok] carga inicial gravada:")
    resumo_banco()
    return True


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
