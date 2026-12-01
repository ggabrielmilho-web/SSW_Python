"""
Carga do Extrato de Movimentação do CAIS (SGA / siga.br.com.br) no Postgres.

Tabela  abastecimentos_cais     — o extrato como veio, linha a linha (abastecimento, fechamento do
                                  tanque, recebimento com NF, estorno, ajuste inicial)
View    vw_cais_abastecimentos  — só os abastecimentos (SAIDA) que valem: tira os estornados
View    vw_cais_entradas        — recebimentos no tanque com a NF (o preço pela nota da aba CAIS, 01/12/2026)

O CAIS traz placa, hodômetro, motorista, CPF e litros, mas NÃO traz valor em R$. O valor do diesel
da bomba interna continua no lote manual da abastecimentos_valecard (CALAN/CAVAP, sem cartão);
esta tabela não mexe nele.

Regra de carga: substitui o PERÍODO pedido (data_ocorrencia entre início e fim), numa transação.
Rodar de novo não duplica. Arquivo vazio com o período já carregado no banco = não apaga nada
(pode ser falha do site), a menos que se passe forcar_vazio=True.

Uso manual:
    python cais_postgres.py <arquivo.xlsx> <AAAA-MM-DD inicio> <AAAA-MM-DD fim>
    python cais_postgres.py --pasta      # carrega todos os cais_AAAAMMDD_AAAAMMDD_*.xlsx da pasta
"""
import glob
import os
import re
import sys
import unicodedata
from datetime import date, datetime
from pathlib import Path

import pandas as pd
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv

load_dotenv(dotenv_path=Path(__file__).parent / ".env")

PASTA_DOWNLOAD = os.path.join(os.path.expanduser("~"), "Downloads", "CAIS_Relatorios")

# cabeçalho esperado (linha 2 do Excel), sem acento e minúsculo -> coluna da tabela
CABECALHO = [
    ("ponto de abastecimento", "ponto"),
    ("data de ocorrencia",     "data_ocorrencia"),
    ("origem",                 "origem"),
    ("tipo",                   "tipo"),
    ("num. abastecimento",     "num_abastecimento"),
    ("placa",                  "placa"),
    ("hodometro",              "hodometro"),
    ("motorista",              "motorista"),
    ("cpf motorista",          "cpf_motorista"),
    ("movimentacao",           "movimentacao"),
    ("produto",                "produto"),
    ("nota fiscal",            "nota_fiscal"),
    ("fornecedor",             "fornecedor"),
]

DDL = """
CREATE TABLE IF NOT EXISTS abastecimentos_cais (
    id                 BIGSERIAL PRIMARY KEY,
    ponto              TEXT NOT NULL,          -- CALAN / CAVAP
    data_ocorrencia    TIMESTAMP NOT NULL,
    origem             TEXT NOT NULL,          -- ABASTECIMENTO, FECHAMENTO, RECEBIMENTO, ESTORNO_ABASTECIMENTO, AJUSTE_INICIAL
    tipo               TEXT,                   -- SAIDA / ENTRADA (vazio no FECHAMENTO)
    num_abastecimento  TEXT,                   -- id do abastecimento; o estorno repete o id do original
    placa              TEXT,                   -- sem hífen, grafia do CAIS
    hodometro          NUMERIC,                -- 0 no arquivo = NULL (não informado)
    motorista          TEXT,
    cpf_motorista      TEXT,
    movimentacao       NUMERIC,                -- litros COM sinal, como no extrato (saída negativa)
    litros             NUMERIC,                -- |movimentacao|
    produto            TEXT,
    nota_fiscal        TEXT,                   -- só no RECEBIMENTO
    fornecedor         TEXT,
    arquivo            TEXT,
    data_importacao    TIMESTAMP NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ix_abast_cais_data  ON abastecimentos_cais (data_ocorrencia);
CREATE INDEX IF NOT EXISTS ix_abast_cais_placa ON abastecimentos_cais (placa, data_ocorrencia);
CREATE UNIQUE INDEX IF NOT EXISTS ux_abast_cais_num
    ON abastecimentos_cais (num_abastecimento, origem) WHERE num_abastecimento IS NOT NULL;

CREATE OR REPLACE VIEW vw_cais_abastecimentos AS
SELECT a.id, a.ponto, a.data_ocorrencia, a.data_ocorrencia::date AS data,
       a.num_abastecimento, a.placa, a.hodometro, a.motorista, a.cpf_motorista,
       a.litros, a.produto, a.data_importacao
  FROM abastecimentos_cais a
 WHERE a.origem = 'ABASTECIMENTO'
   AND NOT EXISTS (SELECT 1 FROM abastecimentos_cais e
                    WHERE e.origem = 'ESTORNO_ABASTECIMENTO'
                      AND e.num_abastecimento = a.num_abastecimento);

-- 01/12/2026: recebimentos no tanque com a NF (preço do diesel pela nota na Tabela Auditoria, aba CAIS)
CREATE OR REPLACE VIEW vw_cais_entradas AS
SELECT a.id, a.ponto, a.data_ocorrencia, a.data_ocorrencia::date AS data,
       a.nota_fiscal, a.litros, a.produto, a.fornecedor, a.data_importacao
  FROM abastecimentos_cais a
 WHERE a.origem = 'RECEBIMENTO' AND a.nota_fiscal IS NOT NULL;
"""


def _norm(s) -> str:
    s = "" if s is None or (isinstance(s, float) and pd.isna(s)) else str(s)
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", s).strip().lower()


def _txt(v):
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    v = str(v).strip()
    return v or None


def numero_cais(v):
    """Quantidade do extrato: o ponto é milhar E decimal ('-2.710.76', '+ 1.000.00', '-357.3', '0').

    O decimal tem sempre 1 ou 2 casas; grupo final de 3 dígitos é milhar.
    """
    s = _txt(v)
    if s is None:
        return None
    s = s.replace(" ", "")
    m = re.fullmatch(r"([+-]?)([\d.]+)", s)
    if not m:
        raise ValueError(f"quantidade fora do formato do CAIS: {v!r}")
    sinal, corpo = m.groups()
    partes = corpo.split(".")
    if len(partes) > 1 and 1 <= len(partes[-1]) <= 2:
        inteiro, dec = "".join(partes[:-1]), partes[-1]
    else:
        inteiro, dec = "".join(partes), "0"
    if not inteiro.isdigit() and inteiro != "":
        raise ValueError(f"quantidade fora do formato do CAIS: {v!r}")
    n = float(f"{inteiro or '0'}.{dec}")
    return -n if sinal == "-" else n


def ler_arquivo(path: str):
    """Lê o Excel do SGA e devolve (titulo, DataFrame com as colunas da tabela)."""
    raw = pd.read_excel(path, header=None, dtype=str)
    if raw.shape[0] < 2:
        raise ValueError(f"{os.path.basename(path)}: arquivo sem cabeçalho")
    titulo = _txt(raw.iloc[0, 0]) or ""
    cab = [_norm(x) for x in raw.iloc[1].tolist()]
    esperado = [c for c, _ in CABECALHO]
    if cab[:len(esperado)] != esperado or any(cab[len(esperado):]):
        raise ValueError(f"layout do extrato mudou — esperado {esperado}, veio {cab}")

    df = raw.iloc[2:, :len(CABECALHO)].copy()
    df.columns = [col for _, col in CABECALHO]
    df = df[df.notna().any(axis=1)]

    out = pd.DataFrame({
        "ponto":             df["ponto"].map(_txt),
        "data_ocorrencia":   pd.to_datetime(df["data_ocorrencia"], format="%d/%m/%Y %H:%M:%S", errors="coerce"),
        "origem":            df["origem"].map(_txt),
        "tipo":              df["tipo"].map(_txt),
        "num_abastecimento": df["num_abastecimento"].map(_txt),
        "placa":             df["placa"].map(lambda v: _txt(v).replace("-", "").upper() if _txt(v) else None),
        "hodometro":         df["hodometro"].map(numero_cais),
        "motorista":         df["motorista"].map(_txt),
        "cpf_motorista":     df["cpf_motorista"].map(_txt),
        "movimentacao":      df["movimentacao"].map(numero_cais),
        "produto":           df["produto"].map(_txt),
        "nota_fiscal":       df["nota_fiscal"].map(_txt),
        "fornecedor":        df["fornecedor"].map(_txt),
    })
    out.loc[out["hodometro"] == 0, "hodometro"] = None
    out["litros"] = out["movimentacao"].abs()
    return titulo, out


def conferir(titulo, df, d_ini: date, d_fim: date, nome):
    """Aborta antes de tocar no banco se o arquivo não for do período pedido ou vier estranho."""
    esperado = f"{d_ini:%d/%m/%Y} - {d_fim:%d/%m/%Y}"
    if esperado not in titulo:
        raise ValueError(f"{nome}: título '{titulo}' não é do período {esperado}")
    if df["data_ocorrencia"].isna().any():
        raise ValueError(f"{nome}: {int(df['data_ocorrencia'].isna().sum())} linha(s) com data inválida")
    if df["ponto"].isna().any() or df["origem"].isna().any():
        raise ValueError(f"{nome}: linha sem ponto ou sem origem")
    fora = df[(df["data_ocorrencia"].dt.date < d_ini) | (df["data_ocorrencia"].dt.date > d_fim)]
    if len(fora):
        raise ValueError(f"{nome}: {len(fora)} linha(s) fora do período {esperado}")
    ab = df[df["origem"].isin(["ABASTECIMENTO", "ESTORNO_ABASTECIMENTO"])]
    if ab["num_abastecimento"].isna().any():
        raise ValueError(f"{nome}: abastecimento/estorno sem número")
    dup = ab.duplicated(["num_abastecimento", "origem"]).sum()
    if dup:
        raise ValueError(f"{nome}: {dup} número(s) de abastecimento repetido(s)")
    if df.loc[df["origem"] == "ABASTECIMENTO", "placa"].isna().any():
        raise ValueError(f"{nome}: abastecimento sem placa")


def conectar():
    params = {
        "host":   os.getenv("DB_HOST", "localhost"),
        "port":   int(os.getenv("DB_PORT", 5432)),
        "dbname": os.getenv("DB_NAME", "postgres"),
        "user":   os.getenv("DB_USER", "postgres"),
    }
    pwd = os.getenv("DB_PASSWORD", "").strip()
    if pwd:
        params["password"] = pwd
    return psycopg2.connect(**params)


def carregar_arquivo(path: str, d_ini: date, d_fim: date, forcar_vazio: bool = False):
    nome = os.path.basename(path)
    titulo, df = ler_arquivo(path)
    conferir(titulo, df, d_ini, d_fim, nome)

    n_ab = int((df["origem"] == "ABASTECIMENTO").sum())
    print(f">>> {nome}: {len(df)} linha(s), {n_ab} abastecimento(s) — {d_ini:%d/%m/%Y} a {d_fim:%d/%m/%Y}")

    conn = conectar()
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute(DDL)
            cur.execute(
                "SELECT count(1) FROM abastecimentos_cais "
                "WHERE data_ocorrencia >= %s AND data_ocorrencia < %s::date + 1",
                (d_ini, d_fim))
            ja = cur.fetchone()[0]
            if df.empty and ja and not forcar_vazio:
                print(f">>> ARQUIVO VAZIO e o banco já tem {ja} linha(s) no período — nada apagado "
                      "(pode ser falha do site; use forcar_vazio para aceitar).")
                conn.rollback()
                return

            cur.execute(
                "DELETE FROM abastecimentos_cais "
                "WHERE data_ocorrencia >= %s AND data_ocorrencia < %s::date + 1",
                (d_ini, d_fim))
            apagadas = cur.rowcount

            cols = ["ponto", "data_ocorrencia", "origem", "tipo", "num_abastecimento", "placa",
                    "hodometro", "motorista", "cpf_motorista", "movimentacao", "litros", "produto",
                    "nota_fiscal", "fornecedor"]
            agora = datetime.now()
            linhas = []
            for r in df[cols].itertuples(index=False):
                vals = [None if (not isinstance(v, str) and pd.isna(v)) else v for v in r]
                vals[1] = vals[1].to_pydatetime()
                linhas.append(tuple(vals) + (nome, agora))
            if linhas:
                execute_values(
                    cur,
                    f"INSERT INTO abastecimentos_cais ({', '.join(cols)}, arquivo, data_importacao) VALUES %s",
                    linhas)
        conn.commit()
        print(f">>> Gravado: {len(linhas)} linha(s) (substituiu {apagadas}).")
    except Exception as e:
        conn.rollback()
        print(f"\nERRO na carga — nada gravado: {e}")
        raise
    finally:
        conn.close()


def _periodo_do_nome(path):
    m = re.match(r"cais_(\d{8})_(\d{8})_", os.path.basename(path))
    if not m:
        return None
    return (datetime.strptime(m.group(1), "%Y%m%d").date(),
            datetime.strptime(m.group(2), "%Y%m%d").date())


if __name__ == "__main__":
    args = sys.argv[1:]
    if args == ["--pasta"]:
        # o mais recente de cada período
        por_periodo = {}
        for f in sorted(glob.glob(os.path.join(PASTA_DOWNLOAD, "cais_*.xlsx"))):
            p = _periodo_do_nome(f)
            if p:
                por_periodo[p] = f
        for (a, b), f in sorted(por_periodo.items()):
            carregar_arquivo(f, a, b)
    elif len(args) == 3:
        carregar_arquivo(args[0],
                         datetime.strptime(args[1], "%Y-%m-%d").date(),
                         datetime.strptime(args[2], "%Y-%m-%d").date())
    else:
        print(__doc__)
        sys.exit(1)
