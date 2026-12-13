"""Painel web: lista, filtros, detalhe, pipeline comercial e pergunta ao agente."""
from __future__ import annotations

import json
import secrets
import threading
from pathlib import Path
from typing import Annotated

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from . import agente, alertas, coletor, config, db, filtro
from .pncp import ESFERAS, MODALIDADES

@asynccontextmanager
async def _ciclo_de_vida(_app):
    db.iniciar()
    yield


app = FastAPI(title="Licitações Vertix Prime", docs_url=None, redoc_url=None, lifespan=_ciclo_de_vida)
templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.filters["brl"] = alertas.brl
templates.env.filters["data_br"] = alertas.data_br
templates.env.filters["json"] = lambda s: json.loads(s) if s else {}
seguranca = HTTPBasic(auto_error=False)

STATUS = {
    "nova": "Nova",
    "interessante": "Interessante",
    "participando": "Participando",
    "descartada": "Descartada",
    "encerrada": "Encerrada",
}
_coleta_rodando = threading.Lock()


def autenticar(cred: Annotated[HTTPBasicCredentials | None, Depends(seguranca)]) -> None:
    if not config.PAINEL_SENHA:
        return  # sem senha configurada (uso local)
    ok = cred is not None and secrets.compare_digest(cred.username, config.PAINEL_USUARIO) and secrets.compare_digest(
        cred.password, config.PAINEL_SENHA
    )
    if not ok:
        raise HTTPException(401, "Acesso restrito", headers={"WWW-Authenticate": "Basic"})


Auth = Depends(autenticar)


@app.get("/saude")
def saude() -> dict:
    return {"ok": True}


@app.get("/", response_class=HTMLResponse, dependencies=[Auth])
def index(
    request: Request,
    uf: str = "",
    status: str = "",
    modalidade: int = 0,
    score: int = 0,
    q: str = "",
    grupo: str = "",
    ordem: str = "score",
    pagina: int = 1,
):
    por_pagina = 50
    rows, total = db.listar(
        uf=uf or None,
        status=status or None,
        modalidade_id=modalidade or None,
        score_min=score,
        texto=q or None,
        grupo=grupo or None,
        ordem=ordem,
        limite=por_pagina,
        deslocamento=(max(pagina, 1) - 1) * por_pagina,
    )
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "rows": rows,
            "total": total,
            "pagina": pagina,
            "paginas": max(1, -(-total // por_pagina)),
            "f": {"uf": uf, "status": status, "modalidade": modalidade, "score": score, "q": q, "grupo": grupo, "ordem": ordem},
            "resumo": db.resumo(),
            "grupos": filtro.nomes_grupos(),
            "modalidades": MODALIDADES,
            "status_opcoes": STATUS,
            "ufs": "AC AL AM AP BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO".split(),
            "tem_ia": bool(config.OPENAI_API_KEY),
        },
    )


@app.get("/oportunidade/{op_id:path}", response_class=HTMLResponse, dependencies=[Auth])
def detalhe(request: Request, op_id: str, resposta: str = ""):
    row = db.buscar(op_id)
    if not row:
        raise HTTPException(404, "Oportunidade não encontrada")
    return templates.TemplateResponse(
        request,
        "detalhe.html",
        {
            "op": row,
            "analise": json.loads(row["analise"]) if row["analise"] else None,
            "grupos": filtro.nomes_grupos(),
            "grupos_op": json.loads(row["grupos"] or "[]"),
            "termos_op": json.loads(row["termos"] or "[]"),
            "esferas": ESFERAS,
            "status_opcoes": STATUS,
            "tem_ia": bool(config.OPENAI_API_KEY),
            "resposta": resposta,
        },
    )


@app.post("/oportunidade/{op_id:path}/status", dependencies=[Auth])
def mudar_status(op_id: str, status: Annotated[str, Form()], notas: Annotated[str | None, Form()] = None, voltar: Annotated[str, Form()] = ""):
    if status not in STATUS:
        raise HTTPException(400, "Status inválido")
    db.atualizar_status(op_id, status, notas)
    return RedirectResponse(voltar or f"/oportunidade/{op_id}", status_code=303)


@app.post("/oportunidade/{op_id:path}/analisar", response_class=HTMLResponse, dependencies=[Auth])
def analisar_agora(request: Request, op_id: str):
    try:
        coletor.reanalisar(op_id)
    except (agente.SemCreditoOpenAI, agente.LimiteOpenAI) as e:
        return detalhe(request, op_id, resposta=f"Não foi possível analisar agora: {e}")
    except Exception as e:  # noqa: BLE001
        return detalhe(request, op_id, resposta=f"Falha na análise: {e}")
    return RedirectResponse(f"/oportunidade/{op_id}", status_code=303)


@app.post("/oportunidade/{op_id:path}/perguntar", response_class=HTMLResponse, dependencies=[Auth])
def perguntar(request: Request, op_id: str, pergunta: Annotated[str, Form()]):
    row = db.buscar(op_id)
    if not row:
        raise HTTPException(404)
    try:
        resposta = agente.perguntar(dict(row), pergunta)
    except Exception as e:  # noqa: BLE001
        resposta = f"Não foi possível consultar o agente: {e}"
    return detalhe(request, op_id, resposta=f"**{pergunta}**\n\n{resposta}")


@app.post("/coletar", dependencies=[Auth])
def coletar_agora():
    if not _coleta_rodando.acquire(blocking=False):
        return RedirectResponse("/?msg=coleta-em-andamento", status_code=303)

    def rodar() -> None:
        try:
            coletor.coletar(completa=False)  # botão do painel: só novidades (rápido)
            coletor.analisar_pendentes()
        finally:
            _coleta_rodando.release()

    threading.Thread(target=rodar, daemon=True).start()
    return RedirectResponse("/?msg=coleta-iniciada", status_code=303)


@app.get("/api/oportunidades", dependencies=[Auth])
def api_lista(uf: str = "", score: int = 0, status: str = "", limite: int = 100):
    rows, total = db.listar(uf=uf or None, score_min=score, status=status or None, limite=min(limite, 500))
    campos = ["id", "orgao_nome", "municipio", "uf", "modalidade", "objeto", "valor_estimado",
              "data_encerramento", "score_filtro", "score_ia", "recomendacao", "status", "link_pncp", "link_origem"]
    return JSONResponse({"total": total, "dados": [{c: r[c] for c in campos} for r in rows]})


@app.get("/execucoes", dependencies=[Auth])
def execucoes():
    return [dict(r) for r in db.ultimas_execucoes(20)]
