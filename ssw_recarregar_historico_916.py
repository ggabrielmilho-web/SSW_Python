"""
Recarrega todos os CSVs já baixados em SSW_Relatorios_916 sem precisar
acessar o sistema SSW. Útil para reprocessar após correções no ETL.
"""
import os
import glob
from pathlib import Path
from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).parent / ".env")

from ssw_916_postgres import carregar_arquivo_path, extrair_periodo_do_csv

PASTA = os.path.join(os.path.expanduser("~"), "Downloads", "SSW_Relatorios_916")

arquivos = sorted(glob.glob(os.path.join(PASTA, "*.csv")))
total = len(arquivos)
print(f">>> {total} arquivos encontrados em {PASTA}\n")

erros = []
for i, path in enumerate(arquivos, 1):
    nome = os.path.basename(path)
    data_ini, data_fim = extrair_periodo_do_csv(path)

    if data_ini is None:
        print(f"[{i}/{total}] SKIP (sem datas válidas) — {nome}")
        erros.append((nome, "sem datas válidas"))
        continue

    print(f"[{i}/{total}] {nome} — {data_ini} a {data_fim}")
    try:
        carregar_arquivo_path(path, data_ini, data_fim)
    except Exception as e:
        print(f"[{i}/{total}] ERRO — {e}")
        erros.append((nome, str(e)))

print(f"\n>>> Concluído: {total - len(erros)}/{total} arquivos carregados com sucesso.")
if erros:
    print(">>> Arquivos com erro:")
    for nome, motivo in erros:
        print(f"    {nome}: {motivo}")
