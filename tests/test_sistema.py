"""Testes offline: usam a amostra em tests/fixtures (não acessam o PNCP nem a OpenAI)."""
import json
import os
from pathlib import Path

import pytest

AQUI = Path(__file__).parent


@pytest.fixture(autouse=True)
def ambiente(tmp_path, monkeypatch):
    from app import config
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    monkeypatch.setattr(config, "PNCP_FIXTURE", str(AQUI / "fixtures" / "pncp_amostra.json"))
    monkeypatch.setattr(config, "OPENAI_API_KEY", "")
    monkeypatch.setattr(config, "PAINEL_SENHA", "")
    yield


def _op(objeto, uf="SP"):
    return {"objeto": objeto, "info_complementar": "", "uf": uf, "valor_estimado": 100000}


def test_filtro_core_pontua_alto():
    from app import filtro
    r = filtro.avaliar(_op("Solução de telefonia IP com PABX virtual e URA", uf="BA"))
    assert "telefonia_voz" in r["grupos"]
    assert r["score_filtro"] >= 60


def test_filtro_ignora_fora_do_perfil():
    from app import filtro
    assert filtro.avaliar(_op("Aquisição de gêneros alimentícios para merenda"))["score_filtro"] == 0
    assert filtro.avaliar(_op("Obras de pavimentação asfáltica"))["score_filtro"] == 0


def test_filtro_acentos_e_limites_de_palavra():
    from app import filtro
    assert "computadores" in filtro.avaliar(_op("AQUISIÇÃO DE COMPUTADORES"))["termos"]
    # "ura" não pode casar dentro de "estrutura"
    assert filtro.avaliar(_op("Estrutura metálica para cobertura"))["score_filtro"] == 0


def test_negativo_reduz_lote_misto():
    from app import filtro
    puro = filtro.avaliar(_op("Aquisição de notebooks"))["score_filtro"]
    misto = filtro.avaliar(_op("Aquisição de notebooks e mobiliário"))["score_filtro"]
    assert misto < puro


def test_pipeline_coleta_e_painel():
    from fastapi.testclient import TestClient
    from app import coletor, db, web

    cont = coletor.coletar()
    assert cont["lidos"] == 12
    assert cont["relevantes"] == 8          # merenda, obra, medicamentos e a já encerrada ficam de fora
    rows, total = db.listar(limite=50)
    ids = [r["id"] for r in rows]
    assert total == 8                       # a de software encerrada em nov não aparece como aberta
    assert rows[0]["uf"] == "BA"            # BA tem bônus e o VX Voice/VX Chat lidera
    assert all("merenda" not in (r["objeto"] or "").lower() for r in rows)

    # reexecutar não duplica
    assert coletor.coletar()["novos"] == 0

    c = TestClient(web.app)
    assert c.get("/").status_code == 200
    assert "PABX" in c.get("/").text
    op_id = ids[0]
    d = c.get(f"/oportunidade/{op_id}")
    assert d.status_code == 200 and "Pipeline comercial" in d.text
    r = c.post(f"/oportunidade/{op_id}/status", data={"status": "interessante", "notas": "ok"}, follow_redirects=False)
    assert r.status_code == 303
    assert db.buscar(op_id)["status"] == "interessante"
    api = c.get("/api/oportunidades?uf=BA").json()
    assert api["total"] >= 3


def test_analise_ia_e_alerta(monkeypatch):
    from app import agente, alertas, coletor, config, db
    coletor.coletar()
    monkeypatch.setattr(config, "OPENAI_API_KEY", "teste")

    def falso(op, itens=None):
        bom = "pabx" in op["objeto"].lower() or "whatsapp" in op["objeto"].lower()
        return {"score": 90 if bom else 30, "recomendacao": "participar" if bom else "descartar",
                "resumo": "x", "por_que": "y", "produto_vertix": "VX Voice" if bom else None, "modelo": "falso"}
    monkeypatch.setattr(agente, "analisar", falso)
    monkeypatch.setattr(coletor, "PAUSA_IA", 0)
    assert coletor.analisar_pendentes() > 0

    enviados = []
    monkeypatch.setattr(alertas, "enviar_email", lambda itens: enviados.extend(itens) or True)
    n = alertas.enviar_resumo()
    assert n == 2 and {i["produto"] for i in enviados} == {"VX Voice"}
    assert alertas.enviar_resumo() == 0     # não repete


def test_requisicao_real_monta_parametros(monkeypatch):
    """Confere os parâmetros enviados ao endpoint /v1/contratacoes/proposta."""
    from app import config
    from app.pncp import ClientePNCP
    monkeypatch.setattr(config, "PNCP_FIXTURE", "")
    chamadas = []

    def get(self, url, params=None):
        chamadas.append((url, params))
        return {"data": [{"numeroControlePNCP": "x"}], "totalPaginas": 2} if params["pagina"] < 3 else None
    monkeypatch.setattr(ClientePNCP, "_get", get)
    cli = ClientePNCP(pausa=0)
    res = list(cli.contratacoes_abertas(6, 30, "BA"))
    assert len(res) == 2 and len(chamadas) == 2
    url, p = chamadas[0]
    assert url.endswith("/v1/contratacoes/proposta")
    assert p["tamanhoPagina"] <= 50
    assert p["codigoModalidadeContratacao"] == 6 and p["uf"] == "BA" and len(p["dataFinal"]) == 8


def test_openai_sem_credito_e_limite(monkeypatch):
    import httpx
    from app import agente, config
    monkeypatch.setattr(config, "OPENAI_API_KEY", "x")
    monkeypatch.setattr(agente.time, "sleep", lambda s: None)
    req = httpx.Request("POST", agente.OPENAI_URL)
    sem_credito = httpx.Response(429, json={"error": {"code": "insufficient_quota", "type": "insufficient_quota"}}, request=req)
    monkeypatch.setattr(agente.httpx, "post", lambda *a, **k: sem_credito)
    with pytest.raises(agente.SemCreditoOpenAI):
        agente._chamar([{"role": "user", "content": "oi"}])

    respostas = iter([
        httpx.Response(429, json={"error": {"code": "rate_limit_exceeded"}}, request=req),
        httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]}, request=req),
    ])
    monkeypatch.setattr(agente.httpx, "post", lambda *a, **k: next(respostas))
    assert agente._chamar([{"role": "user", "content": "oi"}]) == "{}"
