# TripPack — «Речі в поїздку»

Мікросервісний застосунок для складання списків речей у поїздку з категоризацією за типами поїздок.
Дисципліна «Мікросервісна архітектура та розподілені системи», ХНУРЕ, 2026.
Команда TripPack, гр. ІТШІ-23-1.

## Команда

| Учасник | Роль | Зона відповідальності |
|---|---|---|
| Разумовська Анна Сергіївна | тімлід / Scrum-майстер, архітектор, DevOps | `services/auth` (a), `services/_common`, `gateway`, `infra`, `docker-compose.yml`, `k8s` (namespace, secrets, postgres, rabbitmq, gateway, HPA, Ingress, моніторинг), каркас `frontend` (вхід, профіль) |
| Вінніков Іван Денисович | backend / frontend | `services/packing` (b, разом зі спільним доступом — пункт «e» методички), `services/analytics` (d); фронтенд: «Мої поїздки», «Шаблони», «Аналітика» |
| Радченко Олексій Сергійович | backend / frontend | `services/catalog` (c), `services/weather` (власний додатковий сервіс); фронтенд: «Каталог речей», блоки погоди та «Ще можна взяти» |

Dockerfile, k8s-маніфест і тести сервісу веде його власник. Зміни потрапляють у `main` через pull request з рев’ю іншого учасника; зміни в `services/_common`, `docker-compose.yml` і контрактах подій — лише після рев’ю тімліда. Власники закріплені у файлі [`.github/CODEOWNERS`](.github/CODEOWNERS).

## Склад

| Компонент | Технологія | Призначення |
|---|---|---|
| `services/auth` | Python 3.12, FastAPI | реєстрація, вхід, JWT (access + refresh з ротацією), профіль, ролі user/admin |
| `services/packing` | FastAPI | поїздки, списки речей, «спаковано», копіювання, шаблони, автозаповнення, спільний доступ |
| `services/catalog` | FastAPI | категорії речей, типи поїздок, рекомендований набір речей, класифікація речі |
| `services/analytics` | FastAPI + споживач RabbitMQ | статистика та поради щодо оптимізації списків (дані лише з подій) |
| `services/weather` | FastAPI, без БД | прогноз погоди на дати поїздки за містом (Open-Meteo, кеш, поради щодо речей) |
| `gateway` | nginx | API Gateway (`/api/<сервіс>/...`) + статичний фронтенд |
| `frontend` | HTML + JS | один вебзастосунок, кожен пункт меню звертається до окремого сервісу |
| PostgreSQL 16 | | одна інстанція, окрема схема й окремий користувач на кожен сервіс |
| RabbitMQ 3.13 | | обмінник `trippack.events` (topic) для асинхронних подій |
| Prometheus + Grafana | | метрики `/metrics` кожного сервісу, готовий дашборд «TripPack — мікросервіси» |

## Запуск у Docker

```bash
cp .env.example .env          # задайте JWT_SECRET
docker compose up --build
```

* застосунок: http://localhost:8080 (перший зареєстрований користувач отримує роль admin)
* Swagger кожного сервісу: http://localhost:8080/api/auth/docs, `/api/packing/docs`, `/api/catalog/docs`, `/api/analytics/docs`, `/api/weather/docs`
* RabbitMQ: http://localhost:15672 · Grafana: http://localhost:3000 (admin / admin)

## Розгортання в k3s

```bash
./k8s/deploy.sh      # збирає образи, імпортує їх у k3s і застосовує маніфести з k8s/
```

## Тести

```bash
cd services/packing && pip install -r requirements.txt pytest && pytest -q   # аналогічно для auth, catalog, analytics, weather
```

Спільні модулі (`security.py`, `db.py`, `events.py`, `metrics.py`) лежать у `services/_common` і копіюються
в кожен сервіс скриптом `scripts_sync_common.sh`, щоб кожен образ збирався незалежно.
