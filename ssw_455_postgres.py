import os
import re
import glob
from datetime import datetime
from pathlib import Path

import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

# ============================================================
# CONFIGURAÇÃO
# ============================================================
load_dotenv(dotenv_path=Path(__file__).parent / ".env")

PASTA_DOWNLOAD = os.path.join(os.path.expanduser("~"), "Downloads", "SSW_Relatorios")

STOPWORDS = {'de', 'do', 'da', 'dos', 'das', 'em', 'no', 'na', 'nos', 'nas', 'por'}

# Ajustes onde a normalização automática difere da tabela criada no pgAdmin
COLUMN_MAP = {
    'serie_numero_ct_e': 'serie_numero_cte',
    'chave_ct_e':        'chave_cte',
    'endereco':          'endereco_entrega',
    'bairro':            'bairro_entrega',
    'qtd_volumes':       'quantidade_volumes',
    'qtd_pares':         'quantidade_pares',
}

# Tipos PostgreSQL considerados numéricos
PG_INTEGER_TYPES = {'integer', 'bigint', 'smallint', 'int', 'int2', 'int4', 'int8'}
PG_NUMERIC_TYPES = {'numeric', 'decimal', 'real', 'double precision', 'float4', 'float8', 'money'}
PG_DATE_TYPES    = {'date'}
PG_TS_TYPES      = {'timestamp without time zone', 'timestamp with time zone', 'timestamp'}


# ============================================================
# FUNÇÕES AUXILIARES
# ============================================================

def normalize_col(name: str) -> str:
    """Converte nome de coluna SSW para snake_case sem artigos PT-BR."""
    name = name.strip().lower()
    name = re.sub(r'[^a-z0-9\s]', ' ', name)
    words = [w for w in name.split() if w not in STOPWORDS]
    col = '_'.join(words)
    return COLUMN_MAP.get(col, col)


def arquivo_mais_recente(pasta: str) -> str:
    """Retorna o caminho do arquivo mais recentemente modificado na pasta."""
    arquivos = glob.glob(os.path.join(pasta, '*'))
    if not arquivos:
        raise FileNotFoundError(f"Nenhum arquivo encontrado em: {pasta}")
    return max(arquivos, key=os.path.getmtime)


def extrair_periodo(path: str):
    """Lê a linha 0 do arquivo e extrai as datas de início e fim do período."""
    with open(path, encoding='latin-1') as f:
        linha0 = f.readline()

    match = re.search(
        r'PERIODO DE AUTORIZ[^\d]*(\d{2}/\d{2}/\d{2})\s*A\s*(\d{2}/\d{2}/\d{2})',
        linha0, re.IGNORECASE
    )
    if not match:
        raise ValueError(
            f"Período não encontrado na linha 0 do arquivo.\n"
            f"Linha lida: {linha0[:150]}"
        )

    data_ini = datetime.strptime(match.group(1), '%d/%m/%y').date()
    data_fim = datetime.strptime(match.group(2), '%d/%m/%y').date()
    return data_ini, data_fim


def ler_csv_raw(path: str) -> pd.DataFrame:
    """Lê o CSV do SSW e normaliza colunas — sem conversão de tipos ainda."""
    df = pd.read_csv(
        path,
        sep=';',
        skiprows=[0],     # pula linha 0 (cabeçalho do sistema)
        header=0,         # linha 1 vira o header
        dtype=str,
        encoding='latin-1',
    )

    # Descarta a 1ª coluna (índice de linha do SSW: 1, 2, 3...)
    df = df.iloc[:, 1:]

    # Normaliza nomes das colunas
    df.columns = [normalize_col(c) for c in df.columns]

    # Remove colunas sem nome e "unnamed_X" (geradas por ; extras no final da linha)
    df = df.loc[:, ~df.columns.str.match(r'^(unnamed_\d+)?$')]

    return df


def buscar_tipos_tabela(cur) -> dict:
    """Retorna {column_name: data_type} para a tabela conhecimentos_emitidos."""
    cur.execute("""
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_name = 'conhecimentos_emitidos'
        ORDER BY ordinal_position
    """)
    return {row[0]: row[1] for row in cur.fetchall()}


def aplicar_tipos(df: pd.DataFrame, tipos: dict) -> pd.DataFrame:
    """Converte cada coluna do DataFrame conforme o tipo definido no PostgreSQL."""
    for col in df.columns:
        pg_type = tipos.get(col, 'text')
        # Sempre strip antes de qualquer conversão (SSW preenche campos com espaços)
        serie = df[col].str.strip()

        if pg_type in PG_DATE_TYPES:
            # dayfirst=True aceita tanto DD/MM/YYYY quanto DD/MM/YY
            df[col] = pd.to_datetime(serie, dayfirst=True, errors='coerce')

        elif pg_type in PG_TS_TYPES:
            df[col] = pd.to_datetime(serie, dayfirst=True, errors='coerce')

        elif pg_type in PG_INTEGER_TYPES | PG_NUMERIC_TYPES:
            df[col] = pd.to_numeric(
                serie.str.replace(',', '.', regex=False),
                errors='coerce'
            )

        else:  # text / varchar / etc.
            df[col] = serie.replace('', None)

    return df


def criar_tabela_se_nao_existe(cur, colunas: list):
    """Cria a tabela com TEXT para tudo (seguro para qualquer CSV futuro)."""
    cols_sql = [f'    "{c}" TEXT' for c in colunas]
    ddl = (
        "CREATE TABLE IF NOT EXISTS conhecimentos_emitidos (\n"
        + ',\n'.join(cols_sql)
        + '\n);'
    )
    cur.execute(ddl)
    print(">>> Tabela verificada/criada com sucesso.")


# ============================================================
# FUNÇÃO PRINCIPAL
# ============================================================

def carregar_arquivo(pasta: str = PASTA_DOWNLOAD):
    path = arquivo_mais_recente(pasta)
    print(f">>> Arquivo encontrado: {os.path.basename(path)}")

    # Extrai período do cabeçalho do SSW (linha 0)
    data_ini, data_fim = extrair_periodo(path)
    print(f">>> Período identificado: {data_ini} a {data_fim}")

    # Leitura do CSV (strings puras, sem conversão ainda)
    df_raw = ler_csv_raw(path)

    # Descarta linhas de rodapé/totais do SSW (sem número de CTRC)
    df_raw = df_raw[df_raw['serie_numero_ctrc'].str.strip().fillna('') != ''].reset_index(drop=True)
    print(f">>> {len(df_raw)} linhas lidas do arquivo.")

    # Conecta ao PostgreSQL
    conn_params = {
        'host': os.getenv('DB_HOST', 'localhost'),
        'port': int(os.getenv('DB_PORT', 5432)),
        'dbname': os.getenv('DB_NAME', 'postgres'),
        'user': os.getenv('DB_USER', 'postgres'),
    }
    pwd = os.getenv('DB_PASSWORD', '').strip()
    if pwd:
        conn_params['password'] = pwd
    conn = psycopg2.connect(**conn_params)
    conn.autocommit = False

    try:
        with conn.cursor() as cur:
            # Garante que a tabela existe
            criar_tabela_se_nao_existe(cur, list(df_raw.columns) + ['data_importacao'])

            # Busca os tipos reais definidos no banco
            tipos = buscar_tipos_tabela(cur)
            print(f">>> Schema lido do banco: {len(tipos)} colunas.")

            # Aplica conversões baseadas no schema do banco
            df = aplicar_tipos(df_raw.copy(), tipos)

            # Descarta linhas onde data_autorizacao ficou nula após conversão
            antes = len(df)
            df = df.dropna(subset=['data_autorizacao']).reset_index(drop=True)
            if len(df) < antes:
                print(f">>> {antes - len(df)} linha(s) descartadas sem data_autorizacao válida.")

            # Adiciona data_importacao
            df['data_importacao'] = datetime.now()

            # Limpa exatamente o período declarado pelo SSW
            cur.execute(
                "DELETE FROM conhecimentos_emitidos "
                "WHERE data_autorizacao BETWEEN %s AND %s",
                (data_ini, data_fim)
            )
            print(f">>> {cur.rowcount} registros removidos do período.")

            # Insere todos os registros do arquivo
            cols = list(df.columns)
            cols_quoted = ', '.join('"' + c + '"' for c in cols)
            sql = f'INSERT INTO conhecimentos_emitidos ({cols_quoted}) VALUES %s'

            def row_to_tuple(row):
                result = []
                for v in row:
                    if not isinstance(v, str) and pd.isna(v):
                        result.append(None)
                    else:
                        result.append(v)
                return tuple(result)

            values = [row_to_tuple(row) for row in df.itertuples(index=False)]
            execute_values(cur, sql, values)
            print(f">>> {len(values)} registros inseridos com sucesso.")

        conn.commit()
        print(">>> Carga concluída!")

    except Exception as e:
        conn.rollback()
        print(f"\nERRO durante a carga — transação revertida: {e}")
        raise

    finally:
        conn.close()


# ============================================================
# FUNÇÃO PARA CARGA COM CAMINHO ESPECÍFICO (usada pela carga histórica)
# ============================================================

def carregar_arquivo_path(path: str):
    """Mesma lógica de carregar_arquivo, mas recebe o caminho exato do arquivo."""
    print(f">>> Arquivo: {os.path.basename(path)}")

    data_ini, data_fim = extrair_periodo(path)
    print(f">>> Período identificado: {data_ini} a {data_fim}")

    df_raw = ler_csv_raw(path)
    df_raw = df_raw[df_raw['serie_numero_ctrc'].str.strip().fillna('') != ''].reset_index(drop=True)
    print(f">>> {len(df_raw)} linhas lidas do arquivo.")

    conn_params = {
        'host': os.getenv('DB_HOST', 'localhost'),
        'port': int(os.getenv('DB_PORT', 5432)),
        'dbname': os.getenv('DB_NAME', 'postgres'),
        'user': os.getenv('DB_USER', 'postgres'),
    }
    pwd = os.getenv('DB_PASSWORD', '').strip()
    if pwd:
        conn_params['password'] = pwd
    conn = psycopg2.connect(**conn_params)
    conn.autocommit = False

    try:
        with conn.cursor() as cur:
            criar_tabela_se_nao_existe(cur, list(df_raw.columns) + ['data_importacao'])
            tipos = buscar_tipos_tabela(cur)
            print(f">>> Schema lido do banco: {len(tipos)} colunas.")
            df = aplicar_tipos(df_raw.copy(), tipos)

            # Descarta linhas onde data_autorizacao ficou nula após conversão
            antes = len(df)
            df = df.dropna(subset=['data_autorizacao']).reset_index(drop=True)
            if len(df) < antes:
                print(f">>> {antes - len(df)} linha(s) descartadas sem data_autorizacao válida.")

            df['data_importacao'] = datetime.now()

            cur.execute(
                "DELETE FROM conhecimentos_emitidos "
                "WHERE data_autorizacao BETWEEN %s AND %s",
                (data_ini, data_fim)
            )
            print(f">>> {cur.rowcount} registros removidos do período.")

            cols = list(df.columns)
            cols_quoted = ', '.join('"' + c + '"' for c in cols)
            sql = f'INSERT INTO conhecimentos_emitidos ({cols_quoted}) VALUES %s'

            def row_to_tuple(row):
                result = []
                for v in row:
                    if not isinstance(v, str) and pd.isna(v):
                        result.append(None)
                    else:
                        result.append(v)
                return tuple(result)

            values = [row_to_tuple(row) for row in df.itertuples(index=False)]
            execute_values(cur, sql, values)
            print(f">>> {len(values)} registros inseridos com sucesso.")

        conn.commit()
        print(">>> Carga concluída!")

    except Exception as e:
        conn.rollback()
        print(f"\nERRO durante a carga — transação revertida: {e}")
        raise

    finally:
        conn.close()


# ============================================================
# EXECUÇÃO DIRETA
# ============================================================
if __name__ == '__main__':
    carregar_arquivo()
