"""Triagem rápida por palavras-chave derivadas dos CNAEs (sem custo de IA)."""
from __future__ import annotations

import re
import unicodedata
from functools import lru_cache
from typing import Any

from . import config


def normalizar_texto(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    texto = texto.lower()
    return re.sub(r"\s+", " ", texto)


def _padrao(termo: str) -> re.Pattern[str]:
    t = re.escape(normalizar_texto(str(termo)))
    return re.compile(rf"(?<![a-z0-9]){t}(?![a-z0-9])")


@lru_cache
def _compilar(perfil_id: int) -> tuple[dict[str, Any], list[re.Pattern[str]], int]:
    perfil = config.perfil()
    grupos = {}
    for chave, g in perfil["grupos"].items():
        grupos[chave] = {
            "nome": g["nome"],
            "peso": int(g["peso"]),
            "cnaes": g.get("cnaes", []),
            "termos": [(str(t), _padrao(t)) for t in g["termos"]],
        }
    neg = perfil.get("negativos", {})
    negativos = [_padrao(t) for t in neg.get("termos", [])]
    return grupos, negativos, int(neg.get("peso", 25))


def avaliar(op: dict[str, Any]) -> dict[str, Any]:
    """Retorna score 0-100, grupos e termos encontrados."""
    perfil = config.perfil()
    grupos, negativos, peso_neg = _compilar(id(perfil))
    texto = normalizar_texto(f"{op.get('objeto', '')} {op.get('info_complementar', '')}")

    achados_grupos: list[str] = []
    achados_termos: list[str] = []
    score = 0
    for chave, g in grupos.items():
        termos = [t for t, p in g["termos"] if p.search(texto)]
        if termos:
            achados_grupos.append(chave)
            achados_termos.extend(termos)
            # peso cheio no 1º termo, +25% por termo adicional (até dobrar)
            score += int(g["peso"] * min(2.0, 1 + 0.25 * (len(termos) - 1)))

    if not achados_grupos:
        return {"score_filtro": 0, "grupos": [], "termos": []}

    negs = sum(1 for p in negativos if p.search(texto))
    score -= negs * peso_neg

    busca = perfil.get("busca", {})
    if op.get("uf") in busca.get("ufs_prioritarias", []):
        score += 10
    valor_min = busca.get("valor_minimo") or 0
    if valor_min and (op.get("valor_estimado") or 0) and op["valor_estimado"] < valor_min:
        score -= 20

    return {
        "score_filtro": max(0, min(100, score)),
        "grupos": achados_grupos,
        "termos": sorted(set(achados_termos)),
    }


def nomes_grupos() -> dict[str, str]:
    return {k: g["nome"] for k, g in config.perfil()["grupos"].items()}
