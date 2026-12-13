"""Pipeline: coleta no PNCP -> triagem por CNAE -> análise pelo agente de IA."""
from __future__ import annotations

import json
import logging
import time
from typing import Any

from . import agente, config, db, filtro
from .pncp import ClientePNCP, normalizar

log = logging.getLogger(__name__)
PAUSA_IA = config.env_int("PAUSA_IA_SEGUNDOS", 3)  # respiro entre chamadas à OpenAI


def precisa_varredura_completa() -> bool:
    """Completa se nunca rodou ou se a última completa tem mais de 20h."""
    with db.conexao() as con:
        ultima = con.execute(
            "SELECT MAX(fim) FROM execucoes WHERE tipo='coleta' AND fim IS NOT NULL AND lidos > 0"
        ).fetchone()[0]
    if not ultima:
        return True
    from datetime import datetime, timedelta
    return datetime.fromisoformat(ultima) < datetime.now() - timedelta(hours=20)


def coletar(completa: bool | None = None) -> dict[str, int]:
    """Varre o PNCP e grava as oportunidades com alguma aderência aos CNAEs.

    completa=True  -> todas as contratações com propostas abertas (pesado, 1x/dia)
    completa=False -> só as publicadas nos últimos 2 dias (leve, a cada ciclo)
    None           -> decide sozinho
    """
    db.iniciar()
    perfil = config.recarregar_perfil()
    busca = perfil.get("busca", {})
    ufs = busca.get("ufs") or [None]
    if completa is None:
        completa = precisa_varredura_completa()
    exec_id = db.registrar_execucao("coleta" if completa else "incremental")
    log.info("Varredura %s", "COMPLETA (propostas abertas)" if completa else "incremental (publicadas em 2 dias)")
    cont = {"lidos": 0, "novos": 0, "relevantes": 0}
    falhas: list[str] = []
    cliente = ClientePNCP()
    try:
        for modalidade in busca.get("modalidades", [6, 8]):
            for uf in ufs:
                log.info("Coletando modalidade %s%s", modalidade, f" / {uf}" if uf else " / Brasil")
                lidos_mod = 0
                try:
                    # processa página a página: se cair no meio, o que já veio fica salvo
                    fonte = (
                        cliente.contratacoes_abertas(modalidade, busca.get("dias_a_frente", 90), uf)
                        if completa
                        else cliente.publicadas(modalidade, 2, uf)
                    )
                    for bruto in fonte:
                        lidos_mod += 1
                        cont["lidos"] += 1
                        op = normalizar(bruto)
                        if op.get("data_encerramento") and op["data_encerramento"] < db.agora():
                            continue  # propostas já encerradas
                        triagem = filtro.avaliar(op)
                        if triagem["score_filtro"] <= 0:
                            continue  # fora do perfil: nem guarda, mantém o banco enxuto
                        op.update(triagem)
                        cont["relevantes"] += 1
                        if db.upsert_oportunidade(op):
                            cont["novos"] += 1
                except Exception as e:  # noqa: BLE001
                    falhas.append(f"modalidade {modalidade}: {e}")
                    log.error("Modalidade %s interrompida após %d registros: %s", modalidade, lidos_mod, e)
                    continue
                log.info("Modalidade %s concluída: %d registros lidos", modalidade, lidos_mod)
        db.encerrar_vencidas()
        db.finalizar_execucao(exec_id, **cont, erro="; ".join(falhas)[:500] or None)
        log.info("Coleta concluída: %s%s", cont, f" | falhas: {len(falhas)}" if falhas else "")
        return cont
    except Exception as e:  # noqa: BLE001
        db.finalizar_execucao(exec_id, **cont, erro=str(e)[:500])
        log.exception("Erro na coleta")
        raise
    finally:
        cliente.fechar()


def analisar_pendentes(limite: int | None = None) -> int:
    """Manda para o agente de IA as oportunidades triadas ainda não analisadas."""
    if not config.OPENAI_API_KEY:
        log.info("Sem OPENAI_API_KEY: pulando análise por IA")
        return 0
    perfil = config.perfil()
    score_min = perfil.get("busca", {}).get("score_minimo_ia", 25)
    pendentes = db.pendentes_ia(score_min, limite or config.IA_MAX_POR_CICLO)
    exec_id = db.registrar_execucao("analise")
    cliente = ClientePNCP()
    feitos = 0
    try:
        for row in pendentes:
            op = dict(row)
            itens: list[dict[str, Any]] = []
            if op.get("orgao_cnpj") and op.get("ano_compra") and op.get("sequencial_compra"):
                itens = cliente.itens(op["orgao_cnpj"], op["ano_compra"], op["sequencial_compra"])
            try:
                analise = agente.analisar(op, itens)
            except agente.SemCreditoOpenAI as e:
                log.error("%s Análises interrompidas neste ciclo.", e)
                break
            except Exception as e:  # noqa: BLE001
                log.warning("IA falhou em %s: %s", op["id"], e)
                continue
            finally:
                time.sleep(PAUSA_IA)
            if itens:
                analise["qtd_itens"] = len(itens)
            db.salvar_analise(op["id"], analise)
            feitos += 1
        db.finalizar_execucao(exec_id, analisados=feitos)
    finally:
        cliente.fechar()
    log.info("Análises por IA: %d", feitos)
    return feitos


def reanalisar(op_id: str) -> dict[str, Any]:
    row = db.buscar(op_id)
    if not row:
        raise KeyError(op_id)
    op = dict(row)
    cliente = ClientePNCP()
    try:
        itens = cliente.itens(op["orgao_cnpj"], op["ano_compra"], op["sequencial_compra"])
    finally:
        cliente.fechar()
    analise = agente.analisar(op, itens)
    db.salvar_analise(op_id, analise)
    return analise


def retriar_tudo() -> int:
    """Recalcula o score do filtro de todas as oportunidades (após editar o perfil YAML)."""
    config.recarregar_perfil()
    filtro._compilar.cache_clear()
    n = 0
    with db.conexao() as con:
        for row in con.execute("SELECT * FROM oportunidades").fetchall():
            t = filtro.avaliar(dict(row))
            con.execute(
                "UPDATE oportunidades SET score_filtro=?, grupos=?, termos=? WHERE id=?",
                (t["score_filtro"], json.dumps(t["grupos"]), json.dumps(t["termos"], ensure_ascii=False), row["id"]),
            )
            n += 1
    return n
