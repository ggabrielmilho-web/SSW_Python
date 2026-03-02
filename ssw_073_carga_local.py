"""
Carrega todos os arquivos já baixados da pasta SSW_Relatorios_073 no PostgreSQL,
sem precisar acessar o SSW novamente.

Estratégia segura para arquivos duplicados:
  - Agrupa arquivos pelo mês detectado (via coluna emissao)
  - Por mês, usa SEMPRE o arquivo com mais linhas (mais completo)
  - Pula meses já existentes no banco
"""
import os
import glob
import calendar
import pandas as pd
from datetime import date
from pathlib import Path
from collections import defaultdict
from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).parent / ".env")

PASTA_DOWNLOAD = os.path.join(os.path.expanduser("~"), "Downloads", "SSW_Relatorios_073")

import psycopg2
from ssw_073_postgres import ler_csv_raw, carregar_arquivo_path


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
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM ctrbs_oss "
            "WHERE DATE(emissao) BETWEEN %s AND %s LIMIT 1",
            (data_ini, data_fim)
        )
        return cur.fetchone() is not None


def inspecionar_arquivo(path: str):
    """
    Lê o arquivo e retorna (data_ini, data_fim, num_linhas).
    Retorna None, None, 0 se o arquivo for inválido ou vazio.
    """
    try:
        df = ler_csv_raw(path)
        df = df[df['ctrb'].str.strip().fillna('') != '']
        if df.empty or 'emissao' not in df.columns:
            return None, None, 0

        emissao = pd.to_datetime(df['emissao'].str.strip(), dayfirst=True, errors='coerce')
        emissao = emissao.dropna()
        if emissao.empty:
            return None, None, 0

        min_dt = emissao.min().date()
        max_dt = emissao.max().date()
        data_ini = min_dt.replace(day=1)
        ultimo_dia = calendar.monthrange(max_dt.year, max_dt.month)[1]
        data_fim = max_dt.replace(day=ultimo_dia)

        return data_ini, data_fim, len(df)

    except Exception as e:
        print(f"    AVISO: erro ao ler {os.path.basename(path)}: {e}")
        return None, None, 0


def main():
    arquivos = glob.glob(os.path.join(PASTA_DOWNLOAD, '*'))
    if not arquivos:
        print(f"Nenhum arquivo encontrado em: {PASTA_DOWNLOAD}")
        return

    print(f"=== Carga local 073 — {len(arquivos)} arquivo(s) encontrado(s) ===")
    print("Inspecionando arquivos...\n")

    # Agrupa por mês: {(ano, mes): [(num_linhas, data_ini, data_fim, path)]}
    por_mes: dict = defaultdict(list)
    invalidos = 0

    for path in arquivos:
        data_ini, data_fim, num_linhas = inspecionar_arquivo(path)
        if data_ini is None or num_linhas == 0:
            print(f"  IGNORADO (inválido/vazio): {os.path.basename(path)}")
            invalidos += 1
            continue
        mes_key = (data_ini.year, data_ini.month)
        por_mes[mes_key].append((num_linhas, data_ini, data_fim, path))
        print(f"  {os.path.basename(path):45s} → {data_ini.strftime('%m/%Y')}  ({num_linhas} linhas)")

    print(f"\n{len(por_mes)} mês(es) únicos detectados. "
          f"{sum(len(v) > 1 for v in por_mes.values())} com arquivos duplicados.\n")

    conn = conectar_banco()
    carregados = 0
    pulados_banco = 0

    for mes_key in sorted(por_mes.keys()):
        candidatos = por_mes[mes_key]

        # Escolhe o arquivo com MAIS linhas (mais completo)
        candidatos.sort(key=lambda x: x[0], reverse=True)
        num_linhas, data_ini, data_fim, path_escolhido = candidatos[0]
        mes_label = data_ini.strftime('%m/%Y')

        if len(candidatos) > 1:
            descartados = [os.path.basename(c[3]) for c in candidatos[1:]]
            print(f"[{mes_label}] {len(candidatos)} arquivos — usando o mais completo "
                  f"({num_linhas} linhas): {os.path.basename(path_escolhido)}")
            print(f"           Descartados: {', '.join(descartados)}")
        else:
            print(f"[{mes_label}] {os.path.basename(path_escolhido)} ({num_linhas} linhas)")

        if mes_ja_carregado(conn, data_ini, data_fim):
            print(f"           SKIP — já existe no banco.\n")
            pulados_banco += 1
            continue

        try:
            carregar_arquivo_path(path_escolhido, data_ini, data_fim)
            carregados += 1
            print(f"           SUCESSO\n")
        except Exception as e:
            print(f"           ERRO: {e}\n")

    conn.close()
    print("=" * 55)
    print(f"Concluído!")
    print(f"  Carregados:      {carregados}")
    print(f"  Já no banco:     {pulados_banco}")
    print(f"  Inválidos/vazios:{invalidos}")


if __name__ == '__main__':
    main()
