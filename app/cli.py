"""Linha de comando e agendador.

  python -m app.cli coletar      # varre o PNCP (decide completa/incremental sozinho)
  python -m app.cli coletar --completa | --rapida
  python -m app.cli analisar     # roda o agente de IA nas triadas
  python -m app.cli alertar      # envia o resumo por e-mail/webhook
  python -m app.cli ciclo        # coletar + analisar + alertar
  python -m app.cli retriar      # recalcula scores após editar o perfil YAML
  python -m app.cli agendar      # loop contínuo (usado no Docker)
"""
from __future__ import annotations

import logging
import sys
import time
from datetime import datetime, timedelta

from . import alertas, coletor, config, db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("licitacoes")


def ciclo(alertar: bool = False) -> None:
    coletor.coletar()
    coletor.analisar_pendentes()
    if alertar:
        alertas.enviar_resumo()


def agendar() -> None:
    """Coleta a cada INTERVALO_COLETA_HORAS e envia resumo diário em HORA_RESUMO_DIARIO."""
    db.iniciar()
    intervalo = timedelta(hours=config.INTERVALO_COLETA_HORAS)
    proxima_coleta = datetime.now()
    ultimo_resumo: str | None = None
    log.info("Agendador iniciado: coleta a cada %sh, resumo às %sh", config.INTERVALO_COLETA_HORAS, config.HORA_RESUMO_DIARIO)
    while True:
        agora = datetime.now()
        if agora >= proxima_coleta:
            try:
                ciclo()
            except Exception:  # noqa: BLE001
                log.exception("Ciclo falhou; nova tentativa no próximo intervalo")
            proxima_coleta = agora + intervalo
        hoje = agora.strftime("%Y-%m-%d")
        if agora.hour >= config.HORA_RESUMO_DIARIO and ultimo_resumo != hoje:
            try:
                alertas.enviar_resumo()
            except Exception:  # noqa: BLE001
                log.exception("Resumo diário falhou")
            ultimo_resumo = hoje
        time.sleep(60)


def main(argv: list[str]) -> None:
    db.iniciar()
    cmd = argv[1] if len(argv) > 1 else "ciclo"
    if cmd == "coletar":
        coletor.coletar(completa=True if "--completa" in argv else (False if "--rapida" in argv else None))
    elif cmd == "analisar":
        coletor.analisar_pendentes(int(argv[2]) if len(argv) > 2 else None)
    elif cmd == "alertar":
        print(f"{alertas.enviar_resumo()} oportunidade(s) enviada(s)")
    elif cmd == "ciclo":
        ciclo(alertar=True)
    elif cmd == "retriar":
        print(f"{coletor.retriar_tudo()} oportunidade(s) recalculada(s)")
    elif cmd == "agendar":
        agendar()
    else:
        print(__doc__)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv)
