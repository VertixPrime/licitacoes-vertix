"""Agente de IA que analisa cada oportunidade contra o perfil da Vertix Prime.

Usa a API da OpenAI (chat completions com saída JSON). Sem OPENAI_API_KEY,
o sistema continua funcionando só com o score do filtro de palavras-chave.
"""
from __future__ import annotations

import json
import logging
from typing import Any

import httpx

from . import config

log = logging.getLogger(__name__)

OPENAI_URL = "https://api.openai.com/v1/chat/completions"


def _perfil_texto() -> str:
    p = config.perfil()
    emp = p["empresa"]
    linhas = [
        f"Empresa: {emp['razao_social']} (CNPJ {emp['cnpj']}), porte {emp['porte']}, sede {emp['sede']}.",
        "Produtos e serviços próprios:",
        *[f"- {x}" for x in emp.get("produtos", [])],
        "Atividades registradas (CNAE) por grupo:",
    ]
    for g in p["grupos"].values():
        linhas.append(f"- {g['nome']}: {', '.join(g.get('cnaes', []))}")
    return "\n".join(linhas)


SISTEMA = """Você é o analista de licitações da Vertix Prime, uma empresa de tecnologia de pequeno porte (ME).
Sua função é ler oportunidades publicadas no PNCP e dizer, com franqueza, se vale a pena a empresa participar.

Critérios:
1. Aderência do OBJETO às atividades (CNAEs) e aos produtos da empresa. Objeto fora dos CNAEs = descartar.
2. Viabilidade para uma ME: valor, abrangência geográfica (serviço presencial longe da Bahia pesa contra,
   serviço 100% remoto/em nuvem não), exigências técnicas prováveis (atestados de capacidade técnica,
   equipe, certificações, garantia).
3. Benefícios da LC 123/2006 (cotas/exclusividade ME/EPP até R$ 80 mil por item) contam a favor.
4. Prazo: se encerra em menos de 3 dias, registre isso como risco.
5. Lotes mistos: se só parte do objeto é aderente, diga qual parte.

Seja objetivo, em português do Brasil. Não invente informações que não estejam no texto;
quando faltar dado, diga que é preciso ler o edital.

Responda SOMENTE com um JSON neste formato:
{
  "score": inteiro 0-100 (aderência x viabilidade),
  "recomendacao": "participar" | "avaliar" | "descartar",
  "resumo": "1-2 frases sobre o que o órgão quer comprar",
  "por_que": "1-2 frases justificando a recomendação",
  "produto_vertix": "qual produto/serviço da Vertix atende (ou null)",
  "cnaes_aderentes": ["6202-3/00", ...],
  "parte_aderente": "itens/lotes que a Vertix pode disputar (ou 'todo o objeto')",
  "exigencias_provaveis": ["..."],
  "riscos": ["..."],
  "proximos_passos": ["..."]
}"""


def _mensagem_usuario(op: dict[str, Any], itens: list[dict[str, Any]]) -> str:
    linhas = [
        "PERFIL DA EMPRESA",
        _perfil_texto(),
        "",
        "OPORTUNIDADE",
        f"Órgão: {op.get('orgao_nome')} ({op.get('municipio')}/{op.get('uf')}), esfera {op.get('esfera')}",
        f"Modalidade: {op.get('modalidade')} | Disputa: {op.get('modo_disputa')} | SRP: {'sim' if op.get('srp') else 'não'}",
        f"Valor estimado: R$ {op.get('valor_estimado') or 'não informado'}",
        f"Propostas: de {op.get('data_abertura')} até {op.get('data_encerramento')}",
        f"Objeto: {op.get('objeto')}",
    ]
    if op.get("info_complementar"):
        linhas.append(f"Informação complementar: {op['info_complementar'][:1500]}")
    if itens:
        linhas.append("Itens (até 40):")
        for it in itens[:40]:
            desc = (it.get("descricao") or "").strip()[:200]
            linhas.append(
                f"- [{it.get('numeroItem')}] {desc} | qtd {it.get('quantidade')} {it.get('unidadeMedida') or ''}"
                f" | R$ {it.get('valorTotal') or it.get('valorUnitarioEstimado') or '?'}"
                f" | ME/EPP: {it.get('tipoBeneficioNome') or '-'}"
            )
    return "\n".join(linhas)


def _chamar(mensagens: list[dict[str, str]], json_mode: bool = True, max_tokens: int = 2500) -> str:
    if not config.OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY não configurada")
    corpo: dict[str, Any] = {
        "model": config.OPENAI_MODEL,
        "messages": mensagens,
        # max_completion_tokens funciona tanto nos modelos GPT-4.x quanto nos de raciocínio
        "max_completion_tokens": max_tokens,
    }
    if json_mode:
        corpo["response_format"] = {"type": "json_object"}
    r = httpx.post(
        OPENAI_URL,
        headers={"Authorization": f"Bearer {config.OPENAI_API_KEY}"},
        json=corpo,
        timeout=90,
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def analisar(op: dict[str, Any], itens: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    conteudo = _chamar(
        [
            {"role": "system", "content": SISTEMA},
            {"role": "user", "content": _mensagem_usuario(op, itens or [])},
        ]
    )
    dados = json.loads(conteudo)
    dados["score"] = max(0, min(100, int(dados.get("score", 0))))
    if dados.get("recomendacao") not in {"participar", "avaliar", "descartar"}:
        dados["recomendacao"] = "avaliar"
    dados["modelo"] = config.OPENAI_MODEL
    return dados


def perguntar(op: dict[str, Any], pergunta: str) -> str:
    """Pergunta livre do time comercial sobre uma oportunidade específica."""
    analise = op.get("analise") or "{}"
    return _chamar(
        [
            {
                "role": "system",
                "content": "Você é o analista de licitações da Vertix Prime. Responda em português, "
                "de forma direta, usando só as informações fornecidas. Se a resposta depender do "
                "edital completo, diga o que conferir nele.",
            },
            {
                "role": "user",
                "content": f"{_mensagem_usuario(op, [])}\n\nANÁLISE ANTERIOR\n{analise}\n\nPERGUNTA\n{pergunta}",
            },
        ],
        json_mode=False,
        max_tokens=1500,
    )
