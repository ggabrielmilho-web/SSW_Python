import os
import re
import glob
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

# ============================================================
# CONFIGURAÇÃO
# ============================================================
load_dotenv(dotenv_path=Path(__file__).parent / ".env")

PASTA_DOWNLOAD = os.path.join(os.path.expanduser("~"), "Downloads", "SSW_Relatorios_916")

STOPWORDS = {'de', 'do', 'da', 'dos', 'das', 'em', 'no', 'na', 'nos', 'nas', 'por'}

# Tipos PostgreSQL considerados numéricos
PG_INTEGER_TYPES = {'integer', 'bigint', 'smallint', 'int', 'int2', 'int4', 'int8'}
PG_NUMERIC_TYPES = {'numeric', 'decimal', 'real', 'double precision', 'float4', 'float8', 'money'}
PG_DATE_TYPES    = {'date'}
PG_TS_TYPES      = {'timestamp without time zone', 'timestamp with time zone', 'timestamp'}


# ============================================================
# FUNÇÕES AUXILIARES
# ============================================================

def normalize_col_916(name: str) -> str:
    """Normaliza nome de coluna do CSV 916 para snake_case.
    Inclui strip de ':...' que o SSW embute nos últimos cabeçalhos de totais.
    """
    name = name.strip().lower()
    # Remove sufixos como ":     0" ou ":          0,00" que o SSW injeta nos headers
    name = re.sub(r':.*$', '', name)
    name = re.sub(r'[^a-z0-9\s]', ' ', name)
    words = [w for w in name.split() if w not in STOPWORDS]
    return '_'.join(words)


def arquivo_mais_recente(pasta: str) -> str:
    """Retorna o caminho do arquivo mais recentemente modificado na pasta."""
    arquivos = glob.glob(os.path.join(pasta, '*'))
    if not arquivos:
        raise FileNotFoundError(f"Nenhum arquivo encontrado em: {pasta}")
    return max(arquivos, key=os.path.getmtime)


def calcular_periodo():
    """Retorna (data_ini, data_fim): 1º dia do mês atual até ontem."""
    data_ini = date.today().replace(day=1)
    data_fim = date.today() - timedelta(days=1)
    return data_ini, data_fim


def extrair_periodo_do_csv(path: str):
    """Lê o CSV e retorna (data_ini, data_fim) com base nos valores reais de data_emissao
    das linhas tipo 3. Usado na recarga de arquivos já baixados."""
    with open(path, encoding='latin-1') as f:
        lines = f.readlines()
    datas = []
    for line in lines[3:]:
        parts = line.rstrip('\n\r').split(';')
        if parts[0].strip() == '3' and len(parts) > 3:
            data_str = parts[3].strip()
            try:
                datas.append(datetime.strptime(data_str, '%d/%m/%Y').date())
            except ValueError:
                pass
    if not datas:
        return None, None
    return min(datas), max(datas)


def ler_csv_916(path: str):
    """Lê o CSV do SSW 916 e retorna (df_manifestos, df_ctrc).

    Estrutura do arquivo:
      Linha 0: metadata (empresa, nome do relatório, data/hora geração)
      Linha 1: cabeçalhos das linhas de manifesto (tipo 3)
      Linha 2: cabeçalhos das linhas de CTRC (tipo 4)
      Linha 3+: dados (primeiro campo = 3 ou 4)
    """
    with open(path, encoding='latin-1') as f:
        lines = f.readlines()

    # Normaliza os dois conjuntos de cabeçalhos (pula posição 0 = indicador de tipo)
    headers_3 = [normalize_col_916(c) for c in lines[1].split(';')[1:]]
    headers_4 = [normalize_col_916(c) for c in lines[2].split(';')[1:]]

    rows_3, rows_4 = [], []
    for line in lines[3:]:
        parts = line.rstrip('\n\r').split(';')
        if not parts:
            continue
        tipo = parts[0].strip()
        if tipo == '3':
            # Garante que o número de colunas bate com o header
            row = parts[1:len(headers_3) + 1]
            # Preenche colunas faltantes com vazio
            while len(row) < len(headers_3):
                row.append('')
            rows_3.append(row)
        elif tipo == '4':
            row = parts[1:len(headers_4) + 1]
            while len(row) < len(headers_4):
                row.append('')
            rows_4.append(row)

    df_manifestos = pd.DataFrame(rows_3, columns=headers_3, dtype=str)
    df_ctrc       = pd.DataFrame(rows_4, columns=headers_4, dtype=str)

    # Remove colunas sem nome e "unnamed_X" (geradas por ; extras no final)
    df_manifestos = df_manifestos.loc[:, ~df_manifestos.columns.str.match(r'^(unnamed_\d+)?$')]
    df_ctrc       = df_ctrc.loc[:, ~df_ctrc.columns.str.match(r'^(unnamed_\d+)?$')]

    return df_manifestos, df_ctrc


def buscar_tipos_tabela(cur, tabela: str) -> dict:
    """Retorna {column_name: data_type} para a tabela informada."""
    cur.execute("""
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_name = %s
        ORDER BY ordinal_position
    """, (tabela,))
    return {row[0]: row[1] for row in cur.fetchall()}


def aplicar_tipos(df: pd.DataFrame, tipos: dict) -> pd.DataFrame:
    """Converte cada coluna do DataFrame conforme o tipo definido no PostgreSQL."""
    for col in df.columns:
        pg_type = tipos.get(col, 'text')
        serie = df[col].str.strip()

        if pg_type in PG_DATE_TYPES:
            df[col] = pd.to_datetime(serie, dayfirst=True, errors='coerce')

        elif pg_type in PG_TS_TYPES:
            df[col] = pd.to_datetime(serie, dayfirst=True, errors='coerce')

        elif pg_type in PG_INTEGER_TYPES | PG_NUMERIC_TYPES:
            # Formato brasileiro: ponto = milhar, vírgula = decimal
            # Ex: "149.772,60" → remove ponto → "149772,60" → troca vírgula → "149772.60"
            df[col] = pd.to_numeric(
                serie.str.replace('.', '', regex=False).str.replace(',', '.', regex=False),
                errors='coerce'
            )

        else:  # text / varchar / etc.
            df[col] = serie.replace('', None)

    return df


def criar_tabelas_se_nao_existem(cur):
    """Cria as tabelas manifestos e manifestos_ctrc se não existirem."""
    cur.execute("""
        CREATE TABLE IF NOT EXISTS manifestos (
            sigla_manifesto        TEXT,
            numero_manifesto       TEXT,
            data_emissao           DATE,
            unidade_origem         TEXT,
            unidade_destino        TEXT,
            placa_cavalo           TEXT,
            proprietario_cavalo    TEXT,
            placa_carreta          TEXT,
            cpf_motorista          TEXT,
            nome_motorista         TEXT,
            peso_total             NUMERIC,
            valor_total_mercadoria NUMERIC,
            valor_total_frete      NUMERIC,
            sigla_ctrb_os          TEXT,
            numero_ctrb_os         TEXT,
            qtde_ctrc              INTEGER,
            tot_frete_cif          NUMERIC,
            tot_frete_fob          NUMERIC,
            tot_frete_terc         NUMERIC,
            data_importacao        TIMESTAMP,
            PRIMARY KEY (sigla_manifesto, numero_manifesto)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS manifestos_ctrc (
            sigla_manifesto    TEXT,
            numero_manifesto   TEXT,
            sigla_ctrc         TEXT,
            numero_ctrc        TEXT,
            valor_frete        NUMERIC,
            peso               NUMERIC,
            vlr_mercad         NUMERIC,
            nome_destinatario  TEXT,
            placa_veiculo      TEXT,
            cubagem            NUMERIC,
            peso_real          NUMERIC,
            icms               NUMERIC,
            praca_destino      TEXT,
            data_importacao    TIMESTAMP,
            PRIMARY KEY (sigla_manifesto, numero_manifesto, sigla_ctrc, numero_ctrc),
            FOREIGN KEY (sigla_manifesto, numero_manifesto)
                REFERENCES manifestos (sigla_manifesto, numero_manifesto)
        )
    """)
    print(">>> Tabelas verificadas/criadas com sucesso.")


def row_to_tuple(row):
    result = []
    for v in row:
        if not isinstance(v, str) and pd.isna(v):
            result.append(None)
        else:
            result.append(v)
    return tuple(result)


# ============================================================
# FUNÇÃO PRINCIPAL
# ============================================================

def carregar_arquivo(pasta: str = PASTA_DOWNLOAD):
    path = arquivo_mais_recente(pasta)
    print(f">>> Arquivo encontrado: {os.path.basename(path)}")

    # Período: 1º dia do mês até ontem
    data_ini, data_fim = calcular_periodo()
    print(f">>> Período para carga: {data_ini} a {data_fim}")

    df_manifestos, df_ctrc = ler_csv_916(path)
    print(f">>> {len(df_manifestos)} manifestos lidos do arquivo.")
    print(f">>> {len(df_ctrc)} CTRCs lidos do arquivo.")

    # Conecta ao PostgreSQL
    conn_params = {
        'host':   os.getenv('DB_HOST', 'localhost'),
        'port':   int(os.getenv('DB_PORT', 5432)),
        'dbname': os.getenv('DB_NAME', 'postgres'),
        'user':   os.getenv('DB_USER', 'postgres'),
    }
    pwd = os.getenv('DB_PASSWORD', '').strip()
    if pwd:
        conn_params['password'] = pwd
    conn = psycopg2.connect(**conn_params)
    conn.autocommit = False

    try:
        with conn.cursor() as cur:
            criar_tabelas_se_nao_existem(cur)

            tipos_manifestos = buscar_tipos_tabela(cur, 'manifestos')
            tipos_ctrc       = buscar_tipos_tabela(cur, 'manifestos_ctrc')
            print(f">>> Schema lido: {len(tipos_manifestos)} colunas em manifestos, "
                  f"{len(tipos_ctrc)} em manifestos_ctrc.")

            df_m = aplicar_tipos(df_manifestos.copy(), tipos_manifestos)
            df_c = aplicar_tipos(df_ctrc.copy(), tipos_ctrc)

            # Descarta manifestos sem data_emissao válida
            antes = len(df_m)
            df_m = df_m.dropna(subset=['data_emissao']).reset_index(drop=True)
            if len(df_m) < antes:
                print(f">>> {antes - len(df_m)} manifesto(s) descartados sem data_emissao válida.")

            # Filtra apenas manifestos dentro do período declarado
            df_m = df_m[
                (df_m['data_emissao'] >= pd.Timestamp(data_ini)) &
                (df_m['data_emissao'] <= pd.Timestamp(data_fim))
            ].reset_index(drop=True)
            print(f">>> {len(df_m)} manifesto(s) no período {data_ini} a {data_fim}.")

            # Filtra CTRCs cujo manifesto foi mantido
            chaves_validas = set(zip(df_m['sigla_manifesto'], df_m['numero_manifesto']))
            mask = df_c.apply(
                lambda r: (r['sigla_manifesto'], r['numero_manifesto']) in chaves_validas,
                axis=1
            )
            df_c = df_c[mask].reset_index(drop=True)

            df_m['data_importacao'] = datetime.now()
            df_c['data_importacao'] = datetime.now()

            # Remove CTRCs do período ANTES de remover manifestos (FK)
            cur.execute("""
                DELETE FROM manifestos_ctrc
                WHERE (sigla_manifesto, numero_manifesto) IN (
                    SELECT sigla_manifesto, numero_manifesto
                    FROM manifestos
                    WHERE data_emissao BETWEEN %s AND %s
                )
            """, (data_ini, data_fim))
            print(f">>> {cur.rowcount} CTRCs removidos do período.")

            cur.execute(
                "DELETE FROM manifestos WHERE data_emissao BETWEEN %s AND %s",
                (data_ini, data_fim)
            )
            print(f">>> {cur.rowcount} manifestos removidos do período.")

            # Insere manifestos
            cols_m = list(df_m.columns)
            sql_m = 'INSERT INTO manifestos ({}) VALUES %s'.format(
                ', '.join(f'"{c}"' for c in cols_m)
            )
            execute_values(cur, sql_m, [row_to_tuple(r) for r in df_m.itertuples(index=False)])
            print(f">>> {len(df_m)} manifestos inseridos.")

            # Insere CTRCs
            cols_c = list(df_c.columns)
            sql_c = 'INSERT INTO manifestos_ctrc ({}) VALUES %s'.format(
                ', '.join(f'"{c}"' for c in cols_c)
            )
            execute_values(cur, sql_c, [row_to_tuple(r) for r in df_c.itertuples(index=False)])
            print(f">>> {len(df_c)} CTRCs inseridos.")

        conn.commit()
        print(">>> Carga concluída!")

    except Exception as e:
        conn.rollback()
        print(f"\nERRO durante a carga — transação revertida: {e}")
        raise

    finally:
        conn.close()


# ============================================================
# FUNÇÃO PARA CARGA COM CAMINHO ESPECÍFICO (carga histórica)
# ============================================================

def carregar_arquivo_path(path: str, data_ini: date = None, data_fim: date = None):
    """Mesma lógica de carregar_arquivo, mas recebe o caminho exato do arquivo.
    Se data_ini/data_fim não forem fornecidas, usa 1º dia do mês até ontem.
    """
    print(f">>> Arquivo: {os.path.basename(path)}")

    if data_ini is None or data_fim is None:
        data_ini, data_fim = calcular_periodo()
    print(f">>> Período para carga: {data_ini} a {data_fim}")

    df_manifestos, df_ctrc = ler_csv_916(path)
    print(f">>> {len(df_manifestos)} manifestos lidos do arquivo.")
    print(f">>> {len(df_ctrc)} CTRCs lidos do arquivo.")

    conn_params = {
        'host':   os.getenv('DB_HOST', 'localhost'),
        'port':   int(os.getenv('DB_PORT', 5432)),
        'dbname': os.getenv('DB_NAME', 'postgres'),
        'user':   os.getenv('DB_USER', 'postgres'),
    }
    pwd = os.getenv('DB_PASSWORD', '').strip()
    if pwd:
        conn_params['password'] = pwd
    conn = psycopg2.connect(**conn_params)
    conn.autocommit = False

    try:
        with conn.cursor() as cur:
            criar_tabelas_se_nao_existem(cur)
            tipos_manifestos = buscar_tipos_tabela(cur, 'manifestos')
            tipos_ctrc       = buscar_tipos_tabela(cur, 'manifestos_ctrc')
            print(f">>> Schema lido: {len(tipos_manifestos)} colunas em manifestos, "
                  f"{len(tipos_ctrc)} em manifestos_ctrc.")

            df_m = aplicar_tipos(df_manifestos.copy(), tipos_manifestos)
            df_c = aplicar_tipos(df_ctrc.copy(), tipos_ctrc)

            antes = len(df_m)
            df_m = df_m.dropna(subset=['data_emissao']).reset_index(drop=True)
            if len(df_m) < antes:
                print(f">>> {antes - len(df_m)} manifesto(s) descartados sem data_emissao válida.")

            # Filtra apenas manifestos dentro do período declarado
            df_m = df_m[
                (df_m['data_emissao'] >= pd.Timestamp(data_ini)) &
                (df_m['data_emissao'] <= pd.Timestamp(data_fim))
            ].reset_index(drop=True)
            print(f">>> {len(df_m)} manifesto(s) no período {data_ini} a {data_fim}.")

            chaves_validas = set(zip(df_m['sigla_manifesto'], df_m['numero_manifesto']))
            mask = df_c.apply(
                lambda r: (r['sigla_manifesto'], r['numero_manifesto']) in chaves_validas,
                axis=1
            )
            df_c = df_c[mask].reset_index(drop=True)

            df_m['data_importacao'] = datetime.now()
            df_c['data_importacao'] = datetime.now()

            cur.execute("""
                DELETE FROM manifestos_ctrc
                WHERE (sigla_manifesto, numero_manifesto) IN (
                    SELECT sigla_manifesto, numero_manifesto
                    FROM manifestos
                    WHERE data_emissao BETWEEN %s AND %s
                )
            """, (data_ini, data_fim))
            print(f">>> {cur.rowcount} CTRCs removidos do período.")

            cur.execute(
                "DELETE FROM manifestos WHERE data_emissao BETWEEN %s AND %s",
                (data_ini, data_fim)
            )
            print(f">>> {cur.rowcount} manifestos removidos do período.")

            cols_m = list(df_m.columns)
            sql_m = 'INSERT INTO manifestos ({}) VALUES %s'.format(
                ', '.join(f'"{c}"' for c in cols_m)
            )
            execute_values(cur, sql_m, [row_to_tuple(r) for r in df_m.itertuples(index=False)])
            print(f">>> {len(df_m)} manifestos inseridos.")

            cols_c = list(df_c.columns)
            sql_c = 'INSERT INTO manifestos_ctrc ({}) VALUES %s'.format(
                ', '.join(f'"{c}"' for c in cols_c)
            )
            execute_values(cur, sql_c, [row_to_tuple(r) for r in df_c.itertuples(index=False)])
            print(f">>> {len(df_c)} CTRCs inseridos.")

        conn.commit()
        print(">>> Carga concluída!")

    except Exception as e:
        conn.rollback()
        print(f"\nERRO durante a carga — transação revertida: {e}")
        raise

    finally:
        conn.close()


# ============================================================
# EXECUÇÃO MANUAL
# ============================================================
if __name__ == '__main__':
    from datetime import datetime as _dt

    print("=== Carga manual SSW 916 ===")
    ini_str = input("Data inicial (DD/MM/AAAA): ").strip()
    fim_str = input("Data final   (DD/MM/AAAA): ").strip()

    data_ini = _dt.strptime(ini_str, "%d/%m/%Y").date()
    data_fim = _dt.strptime(fim_str, "%d/%m/%Y").date()

    path = arquivo_mais_recente(PASTA_DOWNLOAD)
    carregar_arquivo_path(path, data_ini, data_fim)
