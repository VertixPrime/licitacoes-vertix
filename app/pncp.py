"""Cliente da API pública do PNCP (Portal Nacional de Contratações Públicas).

Documentação: https://pncp.gov.br/api/consulta/swagger-ui/index.html
Não exige cadastro nem token.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, timedelta
from typing import Any, Iterator

import httpx

from . import config

log = logging.getLogger(__name__)

MODALIDADES = {
    1: "Leilão - Eletrônico", 2: "Diálogo Competitivo", 3: "Concurso",
    4: "Concorrência - Eletrônica", 5: "Concorrência - Presencial",
    6: "Pregão - Eletrônico", 7: "Pregão - Presencial", 8: "Dispensa de Licitação",
    9: "Inexigibilidade", 10: "Manifestação de Interesse", 11: "Pré-qualificação",
    12: "Credenciamento", 13: "Leilão - Presencial",
}
ESFERAS = {"F": "Federal", "E": "Estadual", "M": "Municipal", "D": "Distrital"}

HEADERS = {"accept": "application/json", "user-agent": "VertixPrime-Licitacoes/1.0"}


# Limite real da API de consulta (o manual fala em 500, mas acima de 50 dá 400).
TAMANHO_PAGINA = 50


class ErroPNCP(Exception):
    """Erro 4xx do PNCP (parâmetro inválido)."""


class ClientePNCP:
    def __init__(self, timeout: float = 60.0, pausa: float = 1.2, tentativas: int = 7):
        self.http = httpx.Client(timeout=timeout, headers=HEADERS, follow_redirects=True)
        self.pausa = pausa
        self.tentativas = tentativas

    def _get(self, url: str, params: dict[str, Any] | None = None) -> Any:
        espera = 5.0
        for tentativa in range(1, self.tentativas + 1):
            try:
                r = self.http.get(url, params=params)
                if r.status_code == 204 or not r.content:
                    return None
                if r.status_code == 429:
                    # limite de requisições: respeita Retry-After e desacelera de vez
                    retry = r.headers.get("Retry-After", "")
                    espera = max(espera, float(retry) if retry.isdigit() else 0)
                    self.pausa = min(self.pausa * 1.5, 5.0)
                    raise httpx.HTTPStatusError("HTTP 429", request=r.request, response=r)
                if r.status_code in (500, 502, 503, 504):
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                if 400 <= r.status_code < 500:
                    # erro de parâmetro: repetir não resolve; mostra a mensagem do PNCP
                    raise ErroPNCP(f"PNCP recusou ({r.status_code}): {r.text[:300]} | {r.url}")
                return r.json()
            except (httpx.HTTPError, json.JSONDecodeError) as e:
                if tentativa == self.tentativas:
                    raise
                log.warning("PNCP falhou (%s), tentativa %d/%d em %.0fs", e, tentativa, self.tentativas, espera)
                time.sleep(espera)
                espera = min(espera * 2, 120)
        return None

    def contratacoes_abertas(
        self, modalidade: int, dias_a_frente: int = 90, uf: str | None = None
    ) -> Iterator[dict[str, Any]]:
        """Contratações com período de recebimento de propostas em aberto."""
        if config.PNCP_FIXTURE:
            yield from _fixture(modalidade, uf)
            return
        # O PNCP devolve as contratações abertas cujo encerramento de propostas vai até
        # dataFinal. Por isso consultamos hoje + dias_a_frente (padrão 90).
        data_final = (date.today() + timedelta(days=dias_a_frente)).strftime("%Y%m%d")
        pagina = 1
        while True:
            params: dict[str, Any] = {
                "dataFinal": data_final,
                "codigoModalidadeContratacao": modalidade,
                "pagina": pagina,
                "tamanhoPagina": TAMANHO_PAGINA,
            }
            if uf:
                params["uf"] = uf
            dados = self._get(f"{config.PNCP_CONSULTA_URL}/v1/contratacoes/proposta", params)
            if not dados or not dados.get("data"):
                return
            yield from dados["data"]
            total_paginas = dados.get("totalPaginas") or 1
            if pagina == 1:
                log.info("Modalidade %s: %s registros em %s páginas", modalidade,
                         dados.get("totalRegistros"), total_paginas)
            elif pagina % 20 == 0:
                log.info("Modalidade %s: página %d/%d", modalidade, pagina, total_paginas)
            if pagina >= total_paginas:
                return
            pagina += 1
            time.sleep(self.pausa)

    def publicadas(self, modalidade: int, dias_atras: int = 2, uf: str | None = None) -> Iterator[dict[str, Any]]:
        """Contratações publicadas nos últimos dias (varredura incremental, poucas páginas)."""
        if config.PNCP_FIXTURE:
            yield from _fixture(modalidade, uf)
            return
        hoje = date.today()
        pagina = 1
        while True:
            params: dict[str, Any] = {
                "dataInicial": (hoje - timedelta(days=dias_atras)).strftime("%Y%m%d"),
                "dataFinal": hoje.strftime("%Y%m%d"),
                "codigoModalidadeContratacao": modalidade,
                "pagina": pagina,
                "tamanhoPagina": TAMANHO_PAGINA,
            }
            if uf:
                params["uf"] = uf
            dados = self._get(f"{config.PNCP_CONSULTA_URL}/v1/contratacoes/publicacao", params)
            if not dados or not dados.get("data"):
                return
            yield from dados["data"]
            total_paginas = dados.get("totalPaginas") or 1
            if pagina == 1:
                log.info("Modalidade %s (publicadas em %d dias): %s registros em %s páginas",
                         modalidade, dias_atras, dados.get("totalRegistros"), total_paginas)
            if pagina >= total_paginas:
                return
            pagina += 1
            time.sleep(self.pausa)

    def itens(self, cnpj: str, ano: int, sequencial: int) -> list[dict[str, Any]]:
        """Itens da contratação (descrição, quantidade, valor unitário)."""
        if config.PNCP_FIXTURE:
            return []
        try:
            dados = self._get(
                f"{config.PNCP_API_URL}/v1/orgaos/{cnpj}/compras/{ano}/{sequencial}/itens",
                {"pagina": 1, "tamanhoPagina": 100},
            )
        except httpx.HTTPError as e:
            log.warning("Não foi possível ler itens de %s/%s/%s: %s", cnpj, ano, sequencial, e)
            return []
        return dados if isinstance(dados, list) else (dados or {}).get("data", []) or []

    def arquivos(self, cnpj: str, ano: int, sequencial: int) -> list[dict[str, Any]]:
        """Documentos publicados (edital, termo de referência, anexos)."""
        if config.PNCP_FIXTURE:
            return []
        try:
            dados = self._get(f"{config.PNCP_API_URL}/v1/orgaos/{cnpj}/compras/{ano}/{sequencial}/arquivos")
        except httpx.HTTPError:
            return []
        return dados if isinstance(dados, list) else []

    def fechar(self) -> None:
        self.http.close()


def _fixture(modalidade: int, uf: str | None) -> Iterator[dict[str, Any]]:
    with open(config.PNCP_FIXTURE, encoding="utf-8") as f:
        registros = json.load(f)
    for r in registros:
        if r.get("modalidadeId") != modalidade:
            continue
        if uf and (r.get("unidadeOrgao") or {}).get("ufSigla") != uf:
            continue
        yield r


def normalizar(r: dict[str, Any]) -> dict[str, Any]:
    """Converte o JSON do PNCP para o formato da tabela `oportunidades`."""
    orgao = r.get("orgaoEntidade") or {}
    unidade = r.get("unidadeOrgao") or {}
    cnpj = orgao.get("cnpj") or ""
    ano = r.get("anoCompra")
    seq = r.get("sequencialCompra")
    return {
        "id": r.get("numeroControlePNCP") or f"{cnpj}-{ano}-{seq}",
        "fonte": "PNCP",
        "orgao_cnpj": cnpj,
        "orgao_nome": orgao.get("razaoSocial") or orgao.get("razaosocial"),
        "esfera": orgao.get("esferaId"),
        "unidade_nome": unidade.get("nomeUnidade"),
        "municipio": unidade.get("municipioNome"),
        "uf": unidade.get("ufSigla"),
        "codigo_ibge": unidade.get("codigoIbge"),
        "modalidade_id": r.get("modalidadeId"),
        "modalidade": r.get("modalidadeNome") or MODALIDADES.get(r.get("modalidadeId") or 0),
        "modo_disputa": r.get("modoDisputaNome"),
        "situacao": r.get("situacaoCompraNome"),
        "srp": 1 if r.get("srp") else 0,
        "objeto": (r.get("objetoCompra") or "").strip(),
        "info_complementar": (r.get("informacaoComplementar") or "").strip(),
        "valor_estimado": r.get("valorTotalEstimado"),
        "data_publicacao": r.get("dataPublicacaoPncp"),
        "data_abertura": r.get("dataAberturaProposta"),
        "data_encerramento": r.get("dataEncerramentoProposta"),
        "ano_compra": ano,
        "sequencial_compra": seq,
        "numero_compra": r.get("numeroCompra"),
        "processo": r.get("processo"),
        "link_pncp": f"https://pncp.gov.br/app/editais/{cnpj}/{ano}/{seq}" if cnpj and ano and seq else None,
        "link_origem": r.get("linkSistemaOrigem"),
        "bruto": r,
    }
