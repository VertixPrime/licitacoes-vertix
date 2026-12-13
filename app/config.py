"""Configuração: variáveis de ambiente (.env) + perfil YAML da empresa."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml

BASE_DIR = Path(__file__).resolve().parent.parent


def _carregar_env() -> None:
    """Lê um .env simples (CHAVE=valor) sem depender de bibliotecas extras."""
    env = BASE_DIR / ".env"
    if not env.exists():
        return
    for linha in env.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        chave, valor = linha.split("=", 1)
        os.environ.setdefault(chave.strip(), valor.strip().strip('"').strip("'"))


_carregar_env()


def env(nome: str, padrao: str = "") -> str:
    return os.environ.get(nome, padrao)


def env_int(nome: str, padrao: int) -> int:
    try:
        return int(os.environ.get(nome, padrao))
    except ValueError:
        return padrao


DB_PATH = Path(env("DB_PATH", str(BASE_DIR / "dados" / "licitacoes.db")))
PERFIL_PATH = Path(env("PERFIL_PATH", str(BASE_DIR / "config" / "perfil_vertix.yaml")))

PNCP_CONSULTA_URL = env("PNCP_CONSULTA_URL", "https://pncp.gov.br/api/consulta")
PNCP_API_URL = env("PNCP_API_URL", "https://pncp.gov.br/api/pncp")
PNCP_FIXTURE = env("PNCP_FIXTURE")  # caminho de um JSON de amostra (testes offline)

OPENAI_API_KEY = env("OPENAI_API_KEY")
OPENAI_MODEL = env("OPENAI_MODEL", "gpt-4.1-mini")
IA_MAX_POR_CICLO = env_int("IA_MAX_POR_CICLO", 80)

INTERVALO_COLETA_HORAS = env_int("INTERVALO_COLETA_HORAS", 6)
HORA_RESUMO_DIARIO = env_int("HORA_RESUMO_DIARIO", 7)  # horário de Brasília
SCORE_ALERTA = env_int("SCORE_ALERTA", 60)

SMTP_HOST = env("SMTP_HOST")
SMTP_PORT = env_int("SMTP_PORT", 587)
SMTP_USUARIO = env("SMTP_USUARIO")
SMTP_SENHA = env("SMTP_SENHA")
EMAIL_REMETENTE = env("EMAIL_REMETENTE", "licitacoes@vertixprime.com")
EMAIL_DESTINOS = [e.strip() for e in env("EMAIL_DESTINOS", "comercial@vertixprime.com").split(",") if e.strip()]
WEBHOOK_URL = env("WEBHOOK_URL")  # ex.: endpoint do VX Chat para mandar no WhatsApp

PAINEL_USUARIO = env("PAINEL_USUARIO", "vertix")
PAINEL_SENHA = env("PAINEL_SENHA")
PAINEL_URL_PUBLICA = env("PAINEL_URL_PUBLICA", "http://localhost:8000")


@lru_cache
def perfil() -> dict:
    with open(PERFIL_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def recarregar_perfil() -> dict:
    perfil.cache_clear()
    return perfil()
