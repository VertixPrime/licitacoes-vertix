#!/usr/bin/env bash
# Instala/atualiza o sistema de licitações na VPS (Ubuntu/Debian).
# Uso:  sudo bash deploy/instalar_vps.sh licitacoes.vertixprime.com seu-email@vertixprime.com
set -euo pipefail

DOMINIO="${1:-licitacoes.vertixprime.com}"
EMAIL_CERT="${2:-comercial@vertixprime.com}"
DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$DIR"

echo "==> Pasta do projeto: $DIR"

# 1) Docker
if ! command -v docker >/dev/null 2>&1; then
  echo "==> Instalando Docker"
  curl -fsSL https://get.docker.com | sh
fi
docker compose version >/dev/null

# 2) .env
if [ ! -f .env ]; then
  cp .env.example .env
  SENHA="$(openssl rand -base64 18 | tr -d '/+=' | cut -c1-20)"
  sed -i "s|^PAINEL_SENHA=.*|PAINEL_SENHA=${SENHA}|" .env
  sed -i "s|^PAINEL_URL_PUBLICA=.*|PAINEL_URL_PUBLICA=https://${DOMINIO}|" .env
  echo "==> .env criado. Usuário do painel: vertix | senha: ${SENHA}"
  echo "    Edite .env e preencha OPENAI_API_KEY (e SMTP/WEBHOOK) antes de continuar."
  echo "    Depois rode este script de novo."
  exit 0
fi

# 3) Containers
mkdir -p dados
docker compose up -d --build
echo "==> Containers:"; docker compose ps

# 4) Nginx + HTTPS
if command -v nginx >/dev/null 2>&1; then
  CONF="/etc/nginx/sites-available/licitacoes"
  if [ ! -f "$CONF" ]; then
    cat > "$CONF" <<NGINX
server {
    listen 80;
    server_name ${DOMINIO};
    location / {
        proxy_pass http://127.0.0.1:8010;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 120s;
    }
}
NGINX
    ln -sf "$CONF" /etc/nginx/sites-enabled/licitacoes
    nginx -t && systemctl reload nginx
    echo "==> Nginx configurado para ${DOMINIO}"
  fi
  if command -v certbot >/dev/null 2>&1; then
    certbot --nginx -d "$DOMINIO" -m "$EMAIL_CERT" --agree-tos --non-interactive --redirect || \
      echo "!! certbot falhou: confira se o DNS de ${DOMINIO} já aponta para esta VPS"
  else
    echo "!! certbot não encontrado: apt install certbot python3-certbot-nginx"
  fi
else
  echo "!! Nginx não encontrado. O painel está em http://127.0.0.1:8010 (configure seu proxy)."
fi

# 5) Verificação
sleep 3
curl -fsS http://127.0.0.1:8010/saude && echo " <- painel OK"
echo "==> Primeira coleta em andamento. Acompanhe: docker compose logs -f agente"
