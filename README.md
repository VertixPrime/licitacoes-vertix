# Licitações Vertix Prime — agente de oportunidades

O sistema varre o **PNCP (Portal Nacional de Contratações Públicas)** em todo o Brasil e faz uma triagem pelos CNAEs da VERTIX PRIME TECNOLOGIA LTDA. Um **agente de IA** analisa cada edital aderente e diz se vale a pena participar. O resultado aparece num painel web e é enviado num resumo diário por e-mail ou webhook (WhatsApp via VX Chat, n8n, Telegram).

## Como funciona

```
PNCP (API pública, sem token)
   │  a cada 6h: contratações com propostas em aberto, por modalidade, Brasil inteiro
   ▼
Triagem por CNAE (config/perfil_vertix.yaml)
   │  11 grupos de palavras-chave com peso + termos negativos + bônus para BA
   │  o que não bate com nenhum CNAE nem é gravado
   ▼
Agente de IA (OpenAI)
   │  lê o objeto + itens do edital e devolve: score, participar/avaliar/descartar,
   │  produto Vertix que atende, parte aderente, exigências prováveis, riscos, próximos passos
   ▼
Painel web  +  resumo diário (e-mail / webhook)
   filtros por UF, área, modalidade e score · pipeline comercial · "pergunte ao agente"
```

### Grupos de CNAE (pesos editáveis no YAML)

| Grupo | CNAEs | Peso |
|---|---|---|
| Atendimento digital e IA (VX Chat) | 6202-3/00, 6203-1/00, 6311-9/00 | 40 |
| Telefonia, VoIP e PABX (VX Voice) | 6110-8/01, 6190-6/02, 6190-6/99 | 40 |
| Software, sistemas e plataformas | 6201-5/01, 6202-3/00, 6203-1/00, 6204-0/00, 6209-1/00, 6311-9/00, 6319-4/00, 6399-2/00 | 30 |
| Segurança eletrônica (Argus Omnis) | 8020-0/01 | 30 |
| Redes, internet e cabeamento | 4321-5/00, 6190-6/99, 6209-1/00 | 25 |
| Hardware e suprimentos | 4651-6/01, 4651-6/02, 4652-4/00, 4751-2/01, 4752-1/00 | 20 |
| Locação de equipamentos / outsourcing de impressão | 7733-1/00 | 20 |
| Manutenção de computadores e comunicação | 9511-8/00, 9512-6/00 | 20 |
| Geoprocessamento, topografia, aerofotogrametria | 7119-7/01, 7119-7/03, 7420-0/02, 7210-0/00 | 20 |
| Locação de veículos / transporte | 7711-0/00, 4923-0/02 | 15 |
| Consultoria, treinamento, publicidade | 7020-4/00, 8599-6/04, 7319-0/04, 7490-1/04, 7490-1/99 | 12 |
| Instalação elétrica | 4321-5/00 | 10 |

## Subir na VPS (Docker)

Atalho: `sudo bash deploy/instalar_vps.sh licitacoes.vertixprime.com`. Na primeira vez, ele cria o `.env` com uma senha do painel; preencha o arquivo e rode de novo. Para atualizar depois: `bash deploy/atualizar.sh`.

Passo a passo manual:

```bash
git clone <repo> licitacoes-vertix && cd licitacoes-vertix
cp .env.example .env        # preencha OPENAI_API_KEY, PAINEL_SENHA, SMTP e/ou WEBHOOK_URL
docker compose up -d --build
docker compose logs -f agente   # acompanha a primeira coleta
```

Sobem dois serviços:

- **painel**: FastAPI em `127.0.0.1:8010`. Publique atrás do Nginx ou do Caddy com HTTPS, por exemplo em `licitacoes.vertixprime.com`.
- **agente**: faz a coleta a cada `INTERVALO_COLETA_HORAS`, roda a análise de IA e manda o resumo às `HORA_RESUMO_DIARIO`.

O banco SQLite fica em `./dados/` e o perfil em `./config/`. Os dois são volumes, então dá para editar o YAML sem rebuild.

Exemplo de Nginx:

```nginx
server {
  server_name licitacoes.vertixprime.com;
  location / { proxy_pass http://127.0.0.1:8010; proxy_set_header Host $host; proxy_read_timeout 120s; }
}
```

## Rodar local (Windows/Linux)

```bash
python -m venv .venv && .venv\Scripts\activate      # Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env                              # Linux: cp
python -m app.cli coletar                           # primeira coleta (pode levar alguns minutos)
python -m app.cli analisar                          # agente de IA
uvicorn app.web:app --reload                        # http://localhost:8000
```

Para testar sem internet, use os dados de amostra:

```bash
pip install pytest && python -m pytest -q
```

## Comandos

| Comando | O que faz |
|---|---|
| `python -m app.cli coletar` | Varre o PNCP e faz a triagem |
| `python -m app.cli analisar [N]` | Roda o agente de IA em até N pendentes |
| `python -m app.cli alertar` | Envia o resumo das novas com score ≥ `SCORE_ALERTA` |
| `python -m app.cli ciclo` | Coletar + analisar + alertar |
| `python -m app.cli retriar` | Recalcula scores depois de editar o YAML |
| `python -m app.cli agendar` | Loop contínuo (usado pelo Docker) |

## Ajustes finos

- **Só Nordeste ou só Bahia:** em `busca.ufs`, use `["BA", "SE", "PE", ...]`. Se ficar vazio, a busca cobre o Brasil todo.
- **Modalidades:** em `busca.modalidades`, o padrão inclui pregão, dispensa, concorrência, credenciamento e diálogo competitivo.
- **Custo da IA:** só passa pelo agente quem tiver `score_minimo_ia` ou mais no filtro, com teto de `IA_MAX_POR_CICLO` por ciclo. Com um modelo "mini", o custo costuma ser de centavos por edital.
- **Falso positivo recorrente:** coloque o termo em `negativos`. **Falso negativo:** acrescente o termo ao grupo certo. Depois rode `retriar`.

## Webhook (WhatsApp pelo VX Chat)

Quando `WEBHOOK_URL` está definido, o resumo é enviado como `POST` com este JSON:

```json
{"evento": "licitacoes.novas", "texto": "*Licitações Vertix Prime* — 3 nova(s)...", "oportunidades": [{"id": "...", "score": 90, "objeto": "...", "link_painel": "..."}]}
```

O campo `texto` já vem formatado para WhatsApp. Basta o VX Chat repassar esse texto para o número comercial.

## API JSON

- `GET /api/oportunidades?uf=BA&score=60`: lista filtrada (usa a mesma autenticação do painel)
- `GET /execucoes`: histórico das coletas

## Próximas fontes possíveis

O PNCP é a fonte obrigatória da Lei 14.133/2021 e reúne órgãos federais, estaduais e municipais. Para ampliar a cobertura:

- `dadosabertos.compras.gov.br`: Compras.gov.br, com itens CATMAT/CATSER
- Diários oficiais municipais (Querido Diário), para os municípios que ainda publicam pouco no PNCP
- Portais privados de disputa (BLL, BNC, Licitanet, Portal de Compras Públicas). Hoje eles são acessados pelo `link_origem` de cada edital.

Para incluir uma fonte nova, crie um módulo que devolva dicionários no formato de `pncp.normalizar()` e chame-o em `coletor.coletar()`.
