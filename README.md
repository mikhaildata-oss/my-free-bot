# My Free Bot — AI-ассистент в Telegram на бесплатном стеке

Telegram-бот, который отвечает на вопросы с помощью LLM, сохраняет историю в базу и работает **без единого рубля регулярных расходов**: бесплатные тарифы Groq, Supabase и Render + локальная Ollama как резерв.

Проект — пример того, что «бесплатно» может быть инженерным решением, а не компромиссом: вместо обхода лимитов провайдеров здесь **управление квотами** — персональные лимиты, общий бюджет бота, деградация вместо ошибки. Подробнее: [docs/FREE-TIER.md](docs/FREE-TIER.md).

---

## Что умеет

| Возможность | Статус | Где смотреть |
|---|---|---|
| Отвечает на любой текст через LLM (Groq, бесплатный тариф) | ✅ работает | `infrastructure/ai/groq_adapter.py` |
| Резервный провайдер — локальная Ollama (без квот) | ✅ работает (нужен `OLLAMA_HOST`) | `infrastructure/ai/resilient_adapter.py` |
| Сохраняет вопрос и ответ в Supabase одной записью | ✅ работает | `infrastructure/db/supabase_repo.py` |
| Помнит последние шаги диалога (память диалога) | ✅ работает | `application/use_cases/process_message.py` |
| Кэш повторяющихся вопросов — не тратит квоту AI | ✅ работает | `infrastructure/cache.py` |
| `/delete_me` — удаление своей истории | ✅ работает | `adapters/telegram/handlers.py` |
| `/health/deep` — проверка БД одним запросом | ✅ работает | `main.py` |
| Команды `/start`, `/help`, `/stats` и inline-кнопки | ✅ работает | `adapters/telegram/handlers.py` |
| Персональные лимиты и общий бюджет AI-квоты | ✅ работает | `infrastructure/middleware.py`, `rate_limit.py` |
| Защита вебхука секретом и защита от дублей | ✅ работает | `main.py` |
| Режимы «творческий/точный» | ⏳ в бэклоге | — |
| Оплата, подписки, реклама | ❌ не планируется | — |

---

## Стек

| Слой | Технология | Зачем |
|---|---|---|
| Язык | **Python 3.11** | стабильные колёса для всех зависимостей |
| HTTP | **FastAPI + Uvicorn** | приём вебхука Telegram, `/health` для мониторинга |
| Telegram | **aiogram 3.x** (`<3.33`, см. [почему](docs/ARCHITECTURE.md#10-контракт-api-и-зависимости)) | команды, кнопки, отправка ответов |
| LLM | **Groq SDK** (`openai/gpt-oss-20b`) | быстрый бесплатный инференс |
| LLM-резерв | **Ollama** через `httpx` | локально, без квот и ключей |
| БД | **Supabase** (Postgres + REST SDK) | история сообщений, бесплатный тариф |
| Конфиг | **pydantic-settings** | типизированные переменные окружения |
| Логи | **loguru** | читаемые логи для Render |
| Деплой | **Render** / **Docker** | вебхук должен жить на публичном HTTPS |
| Локальная разработка | **cloudflared** | публичный туннель к локальному серверу |

> ⚠️ С 16.08.2026 Groq снял `llama-3.1-8b-instant` с бесплатного тарифа — поэтому модель по умолчанию `openai/gpt-oss-20b`. Актуальные лимиты и модели: [docs/FREE-TIER.md](docs/FREE-TIER.md).

---

## Быстрый старт

```bash
git clone https://github.com/mikhaildata-oss/my-free-bot.git
cd my-free-bot

python3.11 -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env        # заполни BOT_TOKEN, GROQ_API_KEY, SUPABASE_URL, SUPABASE_KEY
python -m uvicorn main:app --host 0.0.0.0 --port 8000
```

Проверка, что сервис поднялся:

```bash
curl -s localhost:8000/health
# {"status":"healthy","ai":"groq:openai/gpt-oss-20b","storage":"supabase","telegram":true,...}
```

Telegram должен знать, куда слать сообщения. Локально нужен публичный HTTPS:

```bash
cloudflared tunnel --url http://localhost:8000        # выдаст https://<случайное>.trycloudflare.com
python -m scripts.set_webhook https://<случайное>.trycloudflare.com
```

`cloudflared` в репозиторий не входит (бинарник ~50 МБ): поставь отдельно — `winget install Cloudflare.cloudflared`, `brew install cloudflared` или [скачай релиз](https://github.com/cloudflare/cloudflared/releases).

Без ключей бот не падает: запускается в режиме `degraded`, `/health` об этом честно сообщает.

---

## Деплой на Render (бесплатный тариф)

1. **Supabase**: создай проект → SQL Editor → выполни [`migrations/001_init.sql`](migrations/001_init.sql) (для старой базы — `002_add_telegram_message_id.sql`). Скопируй Project URL и `service_role` key.
2. **Groq**: получи ключ на [console.groq.com/keys](https://console.groq.com/keys) (карта не нужна).
3. **Telegram**: создай бота у [@BotFather](https://t.me/BotFather), забери `BOT_TOKEN`.
4. **Render**: New → Blueprint → подключи репозиторий, `render.yaml` подхватится сам. Заполни секреты (`GROQ_API_KEY`, `SUPABASE_URL`, `SUPABASE_KEY`, `BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`).
5. Зарегистрируй вебхук:
   ```bash
   BOT_TOKEN=... TELEGRAM_WEBHOOK_SECRET=... python -m scripts.set_webhook https://<сервис>.onrender.com
   ```

Render «усыпляет» бесплатный сервис через 15 минут без трафика, и первое сообщение после сна ждёт ~1 минуту. Лечится внешним пингом `/health` раз в 10–14 минут (UptimeRobot, cron-job.org) — этого же достаточно, чтобы Supabase не поставил проект на паузу после 7 дней тишины.

---

## Переменные окружения

| Переменная | Обязательна | По умолчанию | Что делает |
|---|---|---|---|
| `BOT_TOKEN` | да | — | токен Telegram-бота |
| `TELEGRAM_WEBHOOK_SECRET` | настоятельно | — | проверка заголовка `X-Telegram-Bot-Api-Secret-Token` |
| `AI_PROVIDER` | нет | `groq` | `groq` или `ollama` |
| `GROQ_API_KEY` | да (если groq) | — | ключ Groq |
| `GROQ_MODEL` | нет | `openai/gpt-oss-20b` | бесплатная модель Groq |
| `OLLAMA_HOST` | нет | пусто | включает локальный резерв, например `http://localhost:11434` |
| `OLLAMA_MODEL` | нет | `llama3.1:8b` | модель Ollama |
| `SUPABASE_URL` / `SUPABASE_KEY` | нет | — | без них бот отвечает, но не сохраняет историю |
| `SUPABASE_TABLE` | нет | `messages` | таблица сообщений |
| `RATE_LIMIT_PER_MINUTE` / `RATE_LIMIT_PER_DAY` | нет | `6` / `20` | лимит на пользователя |
| `GLOBAL_MINUTE_REQUEST_BUDGET` / `GLOBAL_DAILY_REQUEST_BUDGET` | нет | `8` / `80` | общий бюджет бота на вызовы AI |
| `AI_MAX_TOKENS` / `AI_TEMPERATURE` | нет | `500` / `0.7` | бюджет токенов и «характер» ответа |
| `AI_HISTORY_DEPTH` | нет | `5` | сколько прошлых шагов диалога подставлять в промпт |
| `QUESTION_CACHE_ENABLED` / `QUESTION_CACHE_TTL` / `QUESTION_CACHE_MAX_ITEMS` | нет | `true` / `3600` / `200` | кэш повторяющихся вопросов |

Полный список — `core/config.py`, шаблон — `.env.example`. Проверить, что подхватилось: `python -m debug_config` (ключи маскируются).

---

## Структура репозитория

```
main.py                     FastAPI: /webhook, /health, проверки и лимиты
bootstrap.py                composition root: выбор провайдеров и хранилища
core/                       конфиг (config.py) и тексты бота (prompts.py)
domain/                     сущности, порты, ошибки — без внешних зависимостей
application/                use cases: «ответить и сохранить», «статистика», «удалить историю»
infrastructure/             Groq, Ollama, fallback, Supabase, кэш, лимиты, middleware
adapters/telegram/          aiogram-хендлеры, клавиатуры, нарезка длинных ответов
scripts/set_webhook.py      регистрация/снятие вебхука
scripts/export_openapi.py   экспорт и проверка контракта openapi.yaml
migrations/                 SQL-миграции схемы Supabase (001_init, 002_add_telegram_message_id)
openapi.yaml                зафиксированный контракт API (Swagger)
tests/                      107 тестов: юнит, BDD (features/), контракт
.github/workflows/ci.yml    линтер, тесты, покрытие, контракт
docs/                       продуктовая и техническая документация
```

## Тесты и качество

```bash
pip install -r requirements-dev.txt
python -m pytest -q                                   # 107 тестов: юнит + BDD + контракт
python -m pytest -q --cov --cov-report=term-missing   # покрытие 94% (порог 88%)
ruff check .                                          # линтер
python -m scripts.export_openapi --check              # контракт API актуален
```

Что именно проверяется — в [docs/TESTING.md](docs/TESTING.md):

- **юнит-тесты** — порты и адаптеры, формулы лимитов, деградация без БД;
- **BDD-сценарии** — `tests/features/bot.feature`, текст на русском, 18 сценариев по правилам R1–R18;
- **контрактные тесты** — `openapi.yaml` сверяется с приложением;
- **CI** — `.github/workflows/ci.yml`, Python 3.11 (блокирующе) и 3.12 (информативно).

## API и Swagger

| Что | Где |
|---|---|
| Swagger UI | `/docs` запущенного сервиса |
| Машиночитаемая схема | `/openapi.json` |
| Контракт в репозитории | [`openapi.yaml`](openapi.yaml) |
| Обновить контракт | `python -m scripts.export_openapi` |

Эндпоинты: `GET /` (метаданные), `GET|HEAD /health` (живость и остаток бюджета), `POST /webhook` (Telegram).

---

## Документация

Документация получена **реверс-инжинирингом кода**: сначала разобрана реальная логика, потом описана. Диаграммы на русском языке для нетехнических читателей; в скобках на диаграммах — физическая реализация (файл, endpoint, таблица, поле).

| Документ | Для кого | Содержание |
|---|---|---|
| [docs/PRODUCT.md](docs/PRODUCT.md) | продукт, бизнес | проблема, аудитория, ценность, юнит-экономика $0, метрики, роадмап |
| [docs/BUSINESS-LOGIC.md](docs/BUSINESS-LOGIC.md) | продукт, QA | все сценарии, правила R1–R12, диаграммы потоков и состояний |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | разработчики | слои, гексагональная архитектура, деплой, устойчивость |
| [docs/DATA-MODEL.md](docs/DATA-MODEL.md) | разработчики, аналитики | логическая и физическая модель БД, DDL, SQL для аналитики |
| [docs/FREE-TIER.md](docs/FREE-TIER.md) | все | инженерные и юридические правила жизни на бесплатных тарифах |
| [docs/TESTING.md](docs/TESTING.md) | разработчики, QA | пирамида тестов, BDD, контракт OpenAPI, что не покрыто |
| [docs/IMPROVEMENTS.md](docs/IMPROVEMENTS.md) | продукт, разработчики | бэклог улучшений, состояние aiogram, техдолг |
| [docs/AUDIT.md](docs/AUDIT.md) | разработчики | какие несоответствия были в коде и как устранены |

---

## Ограничения (честно)

- **Один инстанс.** Лимиты и антидубль живут в памяти процесса — на Render free это ровно один инстанс, для масштабирования нужен Redis.
- **Кэш и лимиты живут в памяти процесса.** После рестарта счётчики и кэш обнуляются.
- **Supabase free** — 500 МБ и авто-пауза проекта после 7 дней без запросов; при переполнении история перестанет писаться.
- **Groq free** — квота считается на организацию, поэтому «много ключей» не увеличивает лимит (и это прямо запрещено правилами провайдера).
- Лицензия в репозитории не указана — по умолчанию все права сохранены.
