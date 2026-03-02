import os
import glob
import re
from datetime import datetime, date, timedelta
from pathlib import Path

import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

# ============================================================
# CONFIGURAÇÃO
# ============================================================
load_dotenv(dotenv_path=Path(__file__).parent / ".env")

PASTA_DOWNLOAD = os.path.join(os.path.expanduser("~"), "Downloads", "SSW_Relatorios_477")

# Tipos PostgreSQL considerados numéricos
PG_NUMERIC_TYPES = {'numeric', 'decimal', 'real', 'double precision', 'float4', 'float8', 'money'}
PG_DATE_TYPES    = {'date'}
PG_TS_TYPES      = {'timestamp without time zone', 'timestamp with time zone', 'timestamp'}

# ============================================================
# CLASSIFICAÇÃO AUTOMÁTICA POR EVENTO
# (grupo, subgrupo, fixo_variavel, custo_despesa)
# ============================================================
CLASSIFICACAO = {
    'ADIANTAMENTO SALARIAL - ADMINISTRATIVO/ APOIO':    ('Administrativo', 'Salários',               'Fixo',     'Despesa'),
    'ADIANTAMENTO SALARIAL - APOIO OPERACIONAL':        ('Operacional',    'Salários',               'Fixo',     'Despesa'),
    'ADIANTAMENTO SALARIAL OPERACIONAL':                ('Operacional',    'Salários',               'Fixo',     'Despesa'),
    'AGUA E ESGOTO':                                    ('Administrativo', 'Consumo',                'Fixo',     'Despesa'),
    'ALIMENTACAO':                                      ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'ALUGUEL DO IMOVEL':                                ('Administrativo', 'Aluguel',                'Fixo',     'Despesa'),
    'ATIVO IMOBILIZADO - IMOVEIS':                      ('Investimento',   'Imóveis',                'Fixo',     'Investimento'),
    'ATIVO IMOBILIZADO- VEICULOS':                      ('Investimento',   'Veículos',               'Fixo',     'Investimento'),
    'BRINDES DOACOES CONFRATERNIZACOES':                ('Administrativo', 'Brindes e Doações',      'Variável', 'Despesa'),
    'CAPITAL DE GIRO':                                  ('Financeiro',     'Capital',                'Fixo',     'Despesa'),
    'CARGA E DESCARGA C/ TERCEIROS':                    ('Operacional',    'Serviços',               'Variável', 'Custo'),
    'COFINS':                                           ('Tributário',     'Impostos Contribuições', 'Variável', 'Despesa'),
    'COMBUSTIVEIS E LUBRIFICANTES':                     ('Operacional',    'Combustível',            'Variável', 'Custo'),
    'COMISSAO AGENTE':                                  ('Comercial',      'Comissões',              'Variável', 'Despesa'),
    'CORREIOS E TELEGRAFOS':                            ('Administrativo', 'Serviços',               'Variável', 'Despesa'),
    'CSLL':                                             ('Tributário',     'Impostos Contribuições', 'Variável', 'Despesa'),
    'DESPACHANTE':                                      ('Operacional',    'Serviços',               'Variável', 'Despesa'),
    'DESPESA COMERCIAL - VIAGENS E RELATORIO DESPESA':  ('Comercial',      'Viagens e Representação','Variável', 'Despesa'),
    'DESPESAS COM HIGIENE E LIMPEZA':                   ('Administrativo', 'Consumo',                'Variável', 'Despesa'),
    'DESPESAS CONTABEIS':                               ('Administrativo', 'Serviços',               'Fixo',     'Despesa'),
    'DESPESAS JURIDICAS - INDENIZAACOES TRABALHISTAS':   ('Administrativo', 'Jurídico',               'Fixo',     'Despesa'),
    'DESPESAS JURIDICAS - INDENIZAACAOES TRABALHISTAS':  ('Administrativo', 'Jurídico',               'Fixo',     'Despesa'),  # typo SSW
    'MANUTENCAO E CONSERVACAO DE VEICULOS':              ('Operacional',    'Manutenção',             'Variável', 'Custo'),
    'DESPESAS PJ - APOIO ADMINISTRATIVO E COMERCIAL':   ('Administrativo', 'Serviços',               'Fixo',     'Despesa'),
    'DESPESAS SINDICAIS':                               ('Administrativo', 'Sindicatos',             'Fixo',     'Despesa'),
    'DIARIAS':                                          ('Operacional',    'Pessoal',                'Fixo',     'Despesa'),
    'EMPRESTIMOS':                                      ('Financeiro',     'Capital',                'Fixo',     'Despesa'),
    'ENERGIA ELETRICA':                                 ('Administrativo', 'Consumo',                'Fixo',     'Despesa'),
    'ESTACIONAMENTOS':                                  ('Operacional',    'Serviços',               'Variável', 'Despesa'),
    'FERIAS':                                           ('Administrativo', 'Pessoal',                'Variável', 'Despesa'),
    'FGTS':                                             ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'FRETE COLETA/ENTREGA DE VEICULOS TERCEIROS':       ('Operacional',    'Frete',                  'Variável', 'Custo'),
    'FRETE TRANSFERENCIA C/ AGREGADOS':                 ('Operacional',    'Frete',                  'Variável', 'Custo'),
    'FRETE TRANSFERENCIA C/ TERCEIROS':                 ('Operacional',    'Frete',                  'Variável', 'Custo'),
    'GERENCIAMENTO DE RISCO':                           ('Operacional',    'Segurança',              'Fixo',     'Despesa'),
    'ICMS':                                             ('Tributário',     'Impostos Contribuições', 'Variável', 'Despesa'),
    'INDENIZACAO DE MERCADORIAS - ONUS DE CONTRATO':    ('Operacional',    'Indenizações',           'Variável', 'Custo'),
    'INFRACOES DE TRANSITO':                            ('Operacional',    'Multas',                 'Variável', 'Despesa'),
    'INSS':                                             ('Tributário',     'Impostos Contribuições', 'Fixo',     'Despesa'),
    'INVESTIMENTO - CONSORCIO':                         ('Investimento',   'Veículos',               'Fixo',     'Investimento'),
    'INVESTIMENTO- CDC':                                ('Investimento',   'Veículos',               'Fixo',     'Investimento'),
    'IOF':                                              ('Tributário',     'Impostos Contribuições', 'Variável', 'Despesa'),
    'IPTU':                                             ('Tributário',     'Impostos Municipais',    'Variável', 'Despesa'),
    'IRRF- AUTONOMOS - CLT':                            ('Tributário',     'Impostos Contribuições', 'Variável', 'Despesa'),
    'ISS':                                              ('Tributário',     'Impostos Contribuições', 'Variável', 'Despesa'),
    'JUROS E ENCARGOS':                                 ('Financeiro',     'Juros e Multas',         'Variável', 'Despesa'),
    'LICENCAS- SUATRANS - ANVISA- BOMBEIRO':            ('Administrativo', 'Legalização',            'Variável', 'Despesa'),
    'LOCACAO DE CARRETA':                               ('Operacional',    'Locação Veículos',       'Fixo',     'Custo'),
    'MANUTENCAO DE MAQUINAS E EQUIPAMENTOS':            ('Operacional',    'Manutenção',             'Variável', 'Custo'),
    'MANUTENCAO E CONSERVACAO DO IMOVEL':               ('Administrativo', 'Consumo',                'Variável', 'Despesa'),
    'MATERIAL DE ESCRITORIO':                           ('Administrativo', 'Consumo',                'Variável', 'Despesa'),
    'OUTRAS DESPESAS OPERACIONAIS':                     ('Operacional',    'Diversos',               'Variável', 'Despesa'),
    'PECAS MANUTENCAO CARRETA':                         ('Operacional',    'Manutenção',             'Variável', 'Custo'),
    'PECAS MANUTENCAO CAVALO':                          ('Operacional',    'Manutenção',             'Variável', 'Custo'),
    'PEDAGIOS':                                         ('Operacional',    'Pedágios',               'Variável', 'Custo'),
    'PENSAO ALIMENTICIA':                               ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'PIS':                                              ('Tributário',     'Impostos Contribuições', 'Variável', 'Despesa'),
    'PLANO DE SAUDE':                                   ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'PNEUS E CAMARAS':                                  ('Operacional',    'Pneus e Câmaras',        'Variável', 'Custo'),
    'PRO-LABORE':                                       ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'RECAPAGEM DE PNEUS':                               ('Operacional',    'Pneus',                  'Variável', 'Custo'),
    'RESCISOES':                                        ('Administrativo', 'Pessoal',                'Variável', 'Despesa'),
    'RETENCAO PIS/COFINS/CSLL':                         ('Tributário',     'Impostos Contribuições', 'Variável', 'Despesa'),
    'RETIRADA CLEIVON':                                 ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'RETIRADA SOCIOS':                                  ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'RPA- RECIBO DE PAGAMENTO AUTONOMO':                ('Operacional',    'Serviços',               'Variável', 'Despesa'),
    'SALARIO MENSAL - APOIO OPERACIONAL':               ('Operacional',    'Salários',               'Fixo',     'Despesa'),
    'SALARIO MENSAL - OPERACIONAL':                     ('Operacional',    'Salários',               'Fixo',     'Despesa'),
    'SALARIOS ADMINISTRATIVOS - APOIO':                 ('Administrativo', 'Salários',               'Fixo',     'Despesa'),
    'SAUDE OCUPACIONAL - EXAMES LTCAT PPRA PCMSO':      ('Administrativo', 'Pessoal',                'Variável', 'Despesa'),
    'SEGURANCA DO TRABALHO - BRIGADA - EPIS - UNIFORME':('Administrativo', 'Pessoal',                'Variável', 'Despesa'),
    'SEGURANCA E VIGILANCIA PATRIMONIAL':               ('Administrativo', 'Segurança',              'Fixo',     'Despesa'),
    'SEGURO DE CARGAS':                                 ('Operacional',    'Seguros',                'Variável', 'Despesa'),
    'SEGURO DE VEICULOS':                               ('Operacional',    'Seguros',                'Fixo',     'Despesa'),
    'SEGURO DE VIDA':                                   ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'SEGURO DE IMOVEIS':                                ('Administrativo', 'Seguros',                'Fixo',     'Despesa'),
    'SERVICO MANUTENCAO CAVALOS':                       ('Operacional',    'Manutenção',             'Variável', 'Custo'),
    'SERVICOS MANUTENCAO CARRETA':                      ('Operacional',    'Manutenção',             'Variável', 'Custo'),
    'SOFTWARE E LICENCAS':                              ('Administrativo', 'Serviços',               'Fixo',     'Despesa'),
    'TARIFA - PEF CTRB':                                ('Administrativo', 'Tarifas',                'Variável', 'Despesa'),
    'TARIFA BANCARIA':                                  ('Financeiro',     'Tarifas Bancárias',      'Variável', 'Despesa'),
    'TAXAS PREFEITURA - TAXA INCENDIO RENOVACAO':       ('Tributário',     'Impostos Municipais',    'Variável', 'Despesa'),
    'TELEFONIA E COMUNICACAO DE DADOS':                 ('Administrativo', 'Telecomunicações',       'Fixo',     'Despesa'),
    'TREINAMENTO DESENVOLVIMENTO BENEFICIOS':           ('Administrativo', 'Pessoal',                'Variável', 'Despesa'),
    'VALE REFEICAO':                                    ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'VALE TRANSPORTE':                                  ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'DESPESAS PJ - OPERACIONAL':                        ('Operacional',    'Pessoal',                'Fixo',     'Despesa'),
    'MULTAS E INFRACOES JUNTO AOS ORGAOS FEDERAIS MUNIC':('Administrativo','Legalização',           'Variável', 'Despesa'),
    'LICENCIAMENTO DE VEICULOS':                        ('Operacional',    'Legalização',            'Fixo',     'Despesa'),
    'RETIRADA PATRICIA':                                ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'IR':                                               ('Tributário',     'Impostos Contribuições', 'Variável', 'Despesa'),
    'FRETE FLUVIAL':                                    ('Operacional',    'Frete',                  'Variável', 'Custo'),
    '13O SALARIOS':                                     ('Administrativo', 'Pessoal',                'Fixo',     'Despesa'),
    'IPVA':                                             ('Tributário',     'Impostos Contribuições', 'Variável', 'Despesa'),
}


# ============================================================
# FUNÇÕES AUXILIARES
# ============================================================

def arquivo_mais_recente(pasta: str) -> str:
    arquivos = glob.glob(os.path.join(pasta, '*'))
    if not arquivos:
        raise FileNotFoundError(f"Nenhum arquivo encontrado em: {pasta}")
    return max(arquivos, key=os.path.getmtime)


def ler_csv_477(path: str):
    """
    Lê o CSV do relatório 477.
    Estrutura de linhas: tipo 2=período, tipo 3=header, 4=sub-header banco, 5=dados.
    Retorna (df, periodo_ini) onde periodo_ini é um date extraído da linha tipo 2.
    """
    import csv

    header_cols = None
    data_rows = []
    periodo_ini = None

    with open(path, encoding='latin-1') as f:
        reader = csv.reader(f, delimiter=';')
        for row in reader:
            if not row:
                continue
            tipo = row[0].strip()
            if tipo == '2' and periodo_ini is None:
                # ex: "DATA DO DOC: 01/02/26 A 26/02/26"
                linha = ';'.join(row)
                m = re.search(r'(\d{2}/\d{2}/\d{2})', linha)
                if m:
                    periodo_ini = datetime.strptime(m.group(1), "%d/%m/%y").date()
            elif tipo == '3' and header_cols is None:
                header_cols = [c.strip() for c in row[1:]]
            elif tipo == '5':
                data_rows.append(row[1:])

    if not header_cols:
        with open(path, encoding='latin-1') as _f:
            primeiras = [next(_f, '').strip() for _ in range(3)]
        raise ValueError(
            f"Arquivo não reconhecido como relatório 477 (tipo 3 não encontrado).\n"
            f"Arquivo: {path}\n"
            f"Primeiras linhas: {primeiras}\n"
            f"Verifique se o arquivo correto foi baixado."
        )

    # Alinha todas as linhas ao número de colunas do header
    n = len(header_cols)
    normalized = [r[:n] + [''] * max(0, n - len(r)) for r in data_rows]

    df = pd.DataFrame(normalized, columns=header_cols)
    df = df.loc[:, ~df.columns.duplicated()]
    df = df.loc[:, df.columns.str.strip() != '']
    df = df.reset_index(drop=True)

    return df, periodo_ini


def buscar_tipos_tabela(cur) -> dict:
    cur.execute("""
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_name = 'consulta_despesas_477'
        ORDER BY ordinal_position
    """)
    return {row[0]: row[1] for row in cur.fetchall()}


def aplicar_tipos(df: pd.DataFrame, tipos: dict) -> pd.DataFrame:
    for col in df.columns:
        pg_type = tipos.get(col, 'text')
        serie = df[col].astype(str).str.strip()

        if pg_type in PG_DATE_TYPES:
            df[col] = pd.to_datetime(serie, dayfirst=True, errors='coerce')

        elif pg_type in PG_TS_TYPES:
            df[col] = pd.to_datetime(serie, dayfirst=True, errors='coerce')

        elif pg_type in PG_NUMERIC_TYPES:
            df[col] = pd.to_numeric(
                serie.str.replace('.', '', regex=False).str.replace(',', '.', regex=False),
                errors='coerce'
            )

        else:
            df[col] = serie.replace({'nan': None, '': None})

    return df


def aplicar_classificacao(df: pd.DataFrame) -> pd.DataFrame:
    """Preenche grupo, subgrupo, fixo_variavel e custo_despesa via DESCR EVENTO."""
    col_evento = 'DESCR EVENTO'
    if col_evento not in df.columns:
        # tenta a versão normalizada caso já tenha sido renomeada
        col_evento = 'descr_evento' if 'descr_evento' in df.columns else None

    def lookup(evento):
        if not isinstance(evento, str):
            return (None, None, None, None)
        return CLASSIFICACAO.get(evento.strip(), (None, None, None, None))

    resultado = df[col_evento].apply(lookup) if col_evento else [(None, None, None, None)] * len(df)
    df['grupo']         = [r[0] for r in resultado]
    df['subgrupo']      = [r[1] for r in resultado]
    df['fixo_variavel'] = [r[2] for r in resultado]
    df['custo_despesa'] = [r[3] for r in resultado]

    sem_class = df['grupo'].isna().sum()
    if sem_class:
        eventos_novos = df.loc[df['grupo'].isna(), col_evento].str.strip().unique().tolist()
        print(f">>> ATENÇÃO: {sem_class} linhas sem classificação. Eventos não mapeados:")
        for e in eventos_novos:
            print(f"    - {e!r}")

    return df


# ============================================================
# FUNÇÃO PRINCIPAL
# ============================================================

def carregar_arquivo(pasta: str = PASTA_DOWNLOAD):
    path = arquivo_mais_recente(pasta)
    print(f">>> Arquivo encontrado: {os.path.basename(path)}")

    df_raw, periodo_ini = ler_csv_477(path)
    print(f">>> {len(df_raw)} linhas lidas (tipo 5).")
    if periodo_ini:
        print(f">>> Período do relatório detectado: {periodo_ini.strftime('%d/%m/%Y')}")

    # Aplica classificação antes de normalizar nomes (usa cabeçalho original)
    df_raw = aplicar_classificacao(df_raw)

    # Normaliza nomes das colunas para snake_case
    df_raw.columns = [
        c.strip().lower()
         .replace(' ', '_')
         .replace('/', '_')
         .replace('-', '_')
        if isinstance(c, str) else c
        for c in df_raw.columns
    ]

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
            # Busca tipos reais do banco
            tipos = buscar_tipos_tabela(cur)
            print(f">>> Schema lido do banco: {len(tipos)} colunas.")

            # Aplica conversões de tipo
            df = aplicar_tipos(df_raw.copy(), tipos)

            # Adiciona data_importacao e periodo_relatorio
            df['data_importacao'] = datetime.now()
            periodo_del = periodo_ini if periodo_ini else date.today().replace(day=1)
            df['periodo_relatorio'] = periodo_del

            # Garante que a coluna periodo_relatorio existe na tabela
            cur.execute("""
                ALTER TABLE consulta_despesas_477
                ADD COLUMN IF NOT EXISTS periodo_relatorio DATE
            """)

            # Delete apenas registros do mesmo período do novo import
            cur.execute(
                "DELETE FROM consulta_despesas_477 WHERE periodo_relatorio = %s",
                (periodo_del,)
            )
            print(f">>> {cur.rowcount} registros removidos para o período {periodo_del.strftime('%d/%m/%Y')}")

            # Monta apenas as colunas que existem na tabela
            cols_tabela = set(tipos.keys())
            cols = [c for c in df.columns if c in cols_tabela]
            cols_quoted = ', '.join(f'"{c}"' for c in cols)
            sql = f'INSERT INTO consulta_despesas_477 ({cols_quoted}) VALUES %s'

            def row_to_tuple(row):
                result = []
                for v in row:
                    if not isinstance(v, str) and pd.isna(v):
                        result.append(None)
                    else:
                        result.append(v)
                return tuple(result)

            values = [row_to_tuple(row) for row in df[cols].itertuples(index=False)]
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
