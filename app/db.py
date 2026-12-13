"""Banco SQLite: oportunidades, análises da IA e histórico de execuções."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Iterator

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS oportunidades (
    id                    TEXT PRIMARY KEY,          -- numeroControlePNCP
    fonte                 TEXT NOT NULL DEFAULT 'PNCP',
    orgao_cnpj            TEXT,
    orgao_nome            TEXT,
    esfera                TEXT,                      -- F/E/M/D
    unidade_nome          TEXT,
    municipio             TEXT,
    uf                    TEXT,
    codigo_ibge           TEXT,
    modalidade_id         INTEGER,
    modalidade            TEXT,
    modo_disputa          TEXT,
    situacao              TEXT,
    srp                   INTEGER,
    objeto                TEXT,
    info_complementar     TEXT,
    valor_estimado        REAL,
    data_publicacao       TEXT,
    data_abertura         TEXT,
    data_encerramento     TEXT,
    ano_compra            INTEGER,
    sequencial_compra     INTEGER,
    numero_compra         TEXT,
    processo              TEXT,
    link_pncp             TEXT,
    link_origem           TEXT,
    -- triagem
    score_filtro          INTEGER DEFAULT 0,
    grupos                TEXT,                      -- JSON lista de grupos que bateram
    termos                TEXT,                      -- JSON lista de termos encontrados
    -- agente de IA
    score_ia              INTEGER,
    recomendacao          TEXT,                      -- participar | avaliar | descartar
    analise               TEXT,                      -- JSON completo da IA
    analisado_em          TEXT,
    -- pipeline comercial
    status                TEXT NOT NULL DEFAULT 'nova', -- nova | interessante | participando | descartada | encerrada
    notas                 TEXT,
    notificado_em         TEXT,
    criado_em             TEXT NOT NULL,
    atualizado_em         TEXT NOT NULL,
    bruto                 TEXT                       -- JSON original do PNCP
);
CREATE INDEX IF NOT EXISTS ix_op_encerramento ON oportunidades(data_encerramento);
CREATE INDEX IF NOT EXISTS ix_op_score ON oportunidades(score_filtro);
CREATE INDEX IF NOT EXISTS ix_op_uf ON oportunidades(uf);
CREATE INDEX IF NOT EXISTS ix_op_status ON oportunidades(status);

CREATE TABLE IF NOT EXISTS execucoes (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    tipo          TEXT NOT NULL,
    inicio        TEXT NOT NULL,
    fim           TEXT,
    lidos         INTEGER DEFAULT 0,
    novos         INTEGER DEFAULT 0,
    relevantes    INTEGER DEFAULT 0,
    analisados    INTEGER DEFAULT 0,
    erro          TEXT
);
"""


def agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def conexao() -> Iterator[sqlite3.Connection]:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DB_PATH, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    try:
        yield con
        con.commit()
    finally:
        con.close()


def iniciar() -> None:
    with conexao() as con:
        con.executescript(SCHEMA)


def upsert_oportunidade(op: dict[str, Any]) -> bool:
    """Insere ou atualiza dados do edital. Retorna True se for nova.
    Nunca sobrescreve análise da IA, status ou notas do time comercial."""
    campos_edital = [
        "fonte", "orgao_cnpj", "orgao_nome", "esfera", "unidade_nome", "municipio", "uf",
        "codigo_ibge", "modalidade_id", "modalidade", "modo_disputa", "situacao", "srp",
        "objeto", "info_complementar", "valor_estimado", "data_publicacao", "data_abertura",
        "data_encerramento", "ano_compra", "sequencial_compra", "numero_compra", "processo",
        "link_pncp", "link_origem", "score_filtro", "grupos", "termos", "bruto",
    ]
    with conexao() as con:
        existe = con.execute("SELECT 1 FROM oportunidades WHERE id=?", (op["id"],)).fetchone()
        valores = {c: op.get(c) for c in campos_edital}
        for c in ("grupos", "termos", "bruto"):
            if not isinstance(valores[c], (str, type(None))):
                valores[c] = json.dumps(valores[c], ensure_ascii=False)
        if existe:
            sets = ", ".join(f"{c}=:{c}" for c in campos_edital)
            con.execute(
                f"UPDATE oportunidades SET {sets}, atualizado_em=:agora WHERE id=:id",
                {**valores, "agora": agora(), "id": op["id"]},
            )
            return False
        cols = ", ".join(["id", *campos_edital, "criado_em", "atualizado_em"])
        marks = ", ".join([":id", *[f":{c}" for c in campos_edital], ":agora", ":agora"])
        con.execute(
            f"INSERT INTO oportunidades ({cols}) VALUES ({marks})",
            {**valores, "id": op["id"], "agora": agora()},
        )
        return True


def salvar_analise(op_id: str, analise: dict[str, Any]) -> None:
    with conexao() as con:
        con.execute(
            """UPDATE oportunidades
               SET score_ia=?, recomendacao=?, analise=?, analisado_em=?, atualizado_em=?
               WHERE id=?""",
            (
                int(analise.get("score", 0)),
                analise.get("recomendacao"),
                json.dumps(analise, ensure_ascii=False),
                agora(),
                agora(),
                op_id,
            ),
        )


def pendentes_ia(score_minimo: int, limite: int) -> list[sqlite3.Row]:
    with conexao() as con:
        return con.execute(
            """SELECT * FROM oportunidades
               WHERE analisado_em IS NULL AND score_filtro >= ?
                 AND (data_encerramento IS NULL OR data_encerramento >= ?)
               ORDER BY score_filtro DESC, data_encerramento ASC
               LIMIT ?""",
            (score_minimo, agora(), limite),
        ).fetchall()


def para_alerta(score_minimo: int) -> list[sqlite3.Row]:
    with conexao() as con:
        return con.execute(
            """SELECT * FROM oportunidades
               WHERE notificado_em IS NULL AND status != 'descartada'
                 AND COALESCE(score_ia, score_filtro) >= ?
                 AND COALESCE(recomendacao, '') != 'descartar'
                 AND (data_encerramento IS NULL OR data_encerramento >= ?)
               ORDER BY COALESCE(score_ia, score_filtro) DESC, data_encerramento ASC""",
            (score_minimo, agora()),
        ).fetchall()


def marcar_notificadas(ids: list[str]) -> None:
    if not ids:
        return
    with conexao() as con:
        con.executemany(
            "UPDATE oportunidades SET notificado_em=? WHERE id=?", [(agora(), i) for i in ids]
        )


def encerrar_vencidas() -> int:
    with conexao() as con:
        cur = con.execute(
            """UPDATE oportunidades SET status='encerrada', atualizado_em=?
               WHERE status='nova' AND data_encerramento IS NOT NULL AND data_encerramento < ?""",
            (agora(), agora()),
        )
        return cur.rowcount


def atualizar_status(op_id: str, status: str, notas: str | None = None) -> None:
    with conexao() as con:
        if notas is None:
            con.execute(
                "UPDATE oportunidades SET status=?, atualizado_em=? WHERE id=?",
                (status, agora(), op_id),
            )
        else:
            con.execute(
                "UPDATE oportunidades SET status=?, notas=?, atualizado_em=? WHERE id=?",
                (status, notas, agora(), op_id),
            )


def buscar(op_id: str) -> sqlite3.Row | None:
    with conexao() as con:
        return con.execute("SELECT * FROM oportunidades WHERE id=?", (op_id,)).fetchone()


def listar(
    *,
    uf: str | None = None,
    status: str | None = None,
    modalidade_id: int | None = None,
    score_min: int = 0,
    texto: str | None = None,
    grupo: str | None = None,
    abertas: bool = True,
    ordem: str = "score",
    limite: int = 200,
    deslocamento: int = 0,
) -> tuple[list[sqlite3.Row], int]:
    where = ["COALESCE(score_ia, score_filtro) >= :score_min"]
    p: dict[str, Any] = {"score_min": score_min}
    if uf:
        where.append("uf = :uf"); p["uf"] = uf
    if status:
        where.append("status = :status"); p["status"] = status
    else:
        where.append("status NOT IN ('descartada', 'encerrada')")
    if modalidade_id:
        where.append("modalidade_id = :mod"); p["mod"] = modalidade_id
    if texto:
        where.append("(objeto LIKE :t OR orgao_nome LIKE :t OR municipio LIKE :t)"); p["t"] = f"%{texto}%"
    if grupo:
        where.append("grupos LIKE :g"); p["g"] = f'%"{grupo}"%'
    if abertas:
        where.append("(data_encerramento IS NULL OR data_encerramento >= :agora)"); p["agora"] = agora()
    ordens = {
        "score": "COALESCE(score_ia, score_filtro) DESC, data_encerramento ASC",
        "prazo": "data_encerramento ASC",
        "valor": "valor_estimado DESC",
        "recentes": "data_publicacao DESC",
    }
    sql_where = " AND ".join(where)
    with conexao() as con:
        total = con.execute(f"SELECT COUNT(*) FROM oportunidades WHERE {sql_where}", p).fetchone()[0]
        rows = con.execute(
            f"SELECT * FROM oportunidades WHERE {sql_where} ORDER BY {ordens.get(ordem, ordens['score'])} "
            f"LIMIT :lim OFFSET :off",
            {**p, "lim": limite, "off": deslocamento},
        ).fetchall()
    return rows, total


def resumo() -> dict[str, Any]:
    with conexao() as con:
        a = agora()
        def um(sql: str, *args: Any) -> Any:
            return con.execute(sql, args).fetchone()[0]
        return {
            "abertas_relevantes": um(
                "SELECT COUNT(*) FROM oportunidades WHERE score_filtro > 0 AND status NOT IN ('descartada','encerrada') "
                "AND (data_encerramento IS NULL OR data_encerramento >= ?)", a),
            "recomendadas": um(
                "SELECT COUNT(*) FROM oportunidades WHERE recomendacao='participar' AND status NOT IN ('descartada','encerrada') "
                "AND (data_encerramento IS NULL OR data_encerramento >= ?)", a),
            "valor_recomendadas": um(
                "SELECT COALESCE(SUM(valor_estimado),0) FROM oportunidades WHERE recomendacao='participar' "
                "AND status NOT IN ('descartada','encerrada') AND (data_encerramento IS NULL OR data_encerramento >= ?)", a),
            "participando": um("SELECT COUNT(*) FROM oportunidades WHERE status='participando'"),
            "ultima_coleta": um("SELECT MAX(fim) FROM execucoes WHERE tipo IN ('coleta','incremental')"),
        }


def registrar_execucao(tipo: str) -> int:
    with conexao() as con:
        cur = con.execute("INSERT INTO execucoes (tipo, inicio) VALUES (?, ?)", (tipo, agora()))
        return int(cur.lastrowid)


def finalizar_execucao(exec_id: int, **dados: Any) -> None:
    campos = {k: v for k, v in dados.items() if k in {"lidos", "novos", "relevantes", "analisados", "erro"}}
    sets = ", ".join(f"{k}=:{k}" for k in campos)
    with conexao() as con:
        con.execute(
            f"UPDATE execucoes SET fim=:fim{', ' + sets if sets else ''} WHERE id=:id",
            {**campos, "fim": agora(), "id": exec_id},
        )


def ultimas_execucoes(n: int = 10) -> list[sqlite3.Row]:
    with conexao() as con:
        return con.execute("SELECT * FROM execucoes ORDER BY id DESC LIMIT ?", (n,)).fetchall()
