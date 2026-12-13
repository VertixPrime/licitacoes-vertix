"""Resumo de novas oportunidades por e-mail e webhook (WhatsApp via VX Chat, Telegram etc.)."""
from __future__ import annotations

import html
import json
import logging
import smtplib
from email.message import EmailMessage
from typing import Any

import httpx

from . import config, db

log = logging.getLogger(__name__)


def brl(v: float | None) -> str:
    if not v:
        return "não informado"
    return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def data_br(iso: str | None) -> str:
    if not iso:
        return "-"
    d, _, h = iso.partition("T")
    a, m, dia = d.split("-")
    return f"{dia}/{m}/{a}" + (f" {h[:5]}" if h else "")


def _item(row: Any) -> dict[str, Any]:
    analise = json.loads(row["analise"]) if row["analise"] else {}
    return {
        "id": row["id"],
        "score": row["score_ia"] if row["score_ia"] is not None else row["score_filtro"],
        "recomendacao": row["recomendacao"] or "triagem",
        "orgao": row["orgao_nome"],
        "local": f"{row['municipio']}/{row['uf']}",
        "modalidade": row["modalidade"],
        "objeto": row["objeto"],
        "valor": brl(row["valor_estimado"]),
        "encerramento": data_br(row["data_encerramento"]),
        "produto": analise.get("produto_vertix"),
        "por_que": analise.get("por_que"),
        "link_pncp": row["link_pncp"],
        "link_origem": row["link_origem"],
        "link_painel": f"{config.PAINEL_URL_PUBLICA}/oportunidade/{row['id']}",
    }


def _html(itens: list[dict[str, Any]]) -> str:
    blocos = []
    for i in itens:
        blocos.append(
            f"""<tr><td style="padding:12px;border-bottom:1px solid #e5e7eb">
<div style="font-size:12px;color:#6b7280">{html.escape(i['local'])} · {html.escape(i['modalidade'] or '')} · encerra {i['encerramento']}</div>
<div style="font-weight:600;margin:4px 0">{html.escape(i['orgao'] or '')}</div>
<div>{html.escape((i['objeto'] or '')[:400])}</div>
<div style="margin-top:6px;font-size:13px"><b>Score {i['score']}</b> · {html.escape(i['recomendacao'])} · {i['valor']}
{(' · ' + html.escape(i['produto'])) if i['produto'] else ''}</div>
{f'<div style="font-size:13px;color:#374151">{html.escape(i["por_que"])}</div>' if i['por_que'] else ''}
<div style="margin-top:6px;font-size:13px"><a href="{i['link_painel']}">Abrir no painel</a> · <a href="{i['link_pncp']}">PNCP</a></div>
</td></tr>"""
        )
    return f"""<div style="font-family:Arial,sans-serif;max-width:720px">
<h2 style="margin:0 0 4px">Licitações para a Vertix Prime</h2>
<p style="color:#6b7280;margin:0 0 12px">{len(itens)} nova(s) oportunidade(s) com aderência aos nossos CNAEs.</p>
<table style="border-collapse:collapse;width:100%">{''.join(blocos)}</table></div>"""


def _texto(itens: list[dict[str, Any]]) -> str:
    linhas = [f"*Licitações Vertix Prime* — {len(itens)} nova(s)\n"]
    for i in itens[:15]:
        linhas.append(
            f"• *{i['score']}* | {i['local']} | encerra {i['encerramento']}\n"
            f"  {(i['objeto'] or '')[:160]}\n  {i['valor']} — {i['link_painel']}"
        )
    if len(itens) > 15:
        linhas.append(f"\n+{len(itens) - 15} no painel: {config.PAINEL_URL_PUBLICA}")
    return "\n".join(linhas)


def enviar_email(itens: list[dict[str, Any]]) -> bool:
    if not (config.SMTP_HOST and config.EMAIL_DESTINOS):
        return False
    msg = EmailMessage()
    msg["Subject"] = f"[Licitações] {len(itens)} oportunidade(s) para a Vertix Prime"
    msg["From"] = config.EMAIL_REMETENTE
    msg["To"] = ", ".join(config.EMAIL_DESTINOS)
    msg.set_content(_texto(itens))
    msg.add_alternative(_html(itens), subtype="html")
    with smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=30) as s:
        s.starttls()
        if config.SMTP_USUARIO:
            s.login(config.SMTP_USUARIO, config.SMTP_SENHA)
        s.send_message(msg)
    return True


def enviar_webhook(itens: list[dict[str, Any]]) -> bool:
    if not config.WEBHOOK_URL:
        return False
    r = httpx.post(
        config.WEBHOOK_URL,
        json={"evento": "licitacoes.novas", "texto": _texto(itens), "oportunidades": itens},
        timeout=30,
    )
    r.raise_for_status()
    return True


def enviar_resumo() -> int:
    rows = db.para_alerta(config.SCORE_ALERTA)
    if not rows:
        log.info("Nenhuma oportunidade nova para alertar")
        return 0
    itens = [_item(r) for r in rows]
    enviados = False
    for canal in (enviar_email, enviar_webhook):
        try:
            enviados = canal(itens) or enviados
        except Exception as e:  # noqa: BLE001
            log.error("Falha no envio (%s): %s", canal.__name__, e)
    if enviados:
        db.marcar_notificadas([i["id"] for i in itens])
    else:
        log.info("Nenhum canal de alerta configurado; %d oportunidades aguardando", len(itens))
    return len(itens) if enviados else 0
