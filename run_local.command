#!/bin/bash
# Локальний запуск TripPack без Docker (SQLite замість PostgreSQL, події пишуться в лог, якщо RabbitMQ немає).
# Подвійний клік у Finder відкриває Термінал і запускає все. Зупинка: Ctrl+C у цьому вікні.
cd "$(dirname "$0")"
set -e
PY=python3
if [ ! -d .venv ]; then
  echo "Створюю віртуальне середовище..."
  $PY -m venv .venv
fi
source .venv/bin/activate
pip install -q --upgrade pip
pip install -q -r services/packing/requirements.txt pytest
mkdir -p .local
export JWT_SECRET="local-dev-secret"
export RABBITMQ_URL="amqp://guest:guest@127.0.0.1:5672/%2F"
export CATALOG_URL="http://127.0.0.1:8003" AUTH_URL="http://127.0.0.1:8001"

echo "Тести сервісів:"
for s in auth packing catalog analytics weather; do (cd services/$s && python -m pytest -q 2>&1 | tail -1 | sed "s/^/  $s: /"); done

trap 'kill 0' EXIT
port=8001
for s in auth packing catalog analytics weather; do
  (cd services/$s && DATABASE_URL="sqlite:///$(pwd)/../../.local/$s.db" ROOT_PATH="/api/$s" \
     uvicorn app.main:app --port $port --log-level warning) &
  port=$((port+1))
done
sleep 3
python dev_gateway.py &
sleep 1
open http://localhost:8080
echo "Готово: http://localhost:8080 (Swagger: /api/packing/docs). Ctrl+C — зупинити."
wait
