# Архитектура и техническая реализация

> В скобках на диаграммах — физическая реализация: файл, класс, endpoint. Документ описывает **фактическое** состояние кода, а не замысел.

---

## 1. Слои (гексагональная архитектура)

```mermaid
flowchart TB
    subgraph TR["Транспорт — adapters/ и main.py"]
        T1["HTTP-маршруты<br/>/webhook, /health, /<br/>(main.py)"]
        T2["Telegram-хендлеры<br/>(adapters/telegram/handlers.py)"]
        T3["Клавиатуры и нарезка текста<br/>(keyboards.py, utils.py)"]
    end

    subgraph AP["Приложение — application/"]
        A1["Фасад сервисов<br/>(services.py)"]
        A2["Сценарий «ответить и сохранить»<br/>(use_cases/process_message.py)"]
        A3["Сценарий «статистика»<br/>(use_cases/get_stats.py)"]
    end

    subgraph DM["Домен — domain/ (не зависит ни от чего)"]
        D1["Сущность Message<br/>(entities.py)"]
        D2["Порты IAIAdapter, IMessageRepository<br/>(ports.py)"]
        D3["Ошибки AIUnavailableError, StorageError<br/>(errors.py)"]
    end

    subgraph IN["Инфраструктура — infrastructure/"]
        I1["GroqAdapter<br/>(ai/groq_adapter.py)"]
        I2["OllamaAdapter<br/>(ai/ollama_adapter.py)"]
        I3["FallbackAIAdapter<br/>(ai/resilient_adapter.py)"]
        I4["SupabaseMessageRepository<br/>(db/supabase_repo.py)"]
        I5["Лимиты и антидубль<br/>(rate_limit.py, middleware.py)"]
        I7["Кэш вопросов<br/>(cache.py)"]
        I6["Middleware ошибок<br/>(error_handler.py)"]
    end

    subgraph CF["Конфигурация и тексты"]
        C1["settings<br/>(core/config.py)"]
        C2["Промпты и ответы<br/>(core/prompts.py)"]
        C3["Composition root<br/>(bootstrap.py)"]
    end

    T1 --> A1
    T2 --> A1
    T3 --> T2
    A1 --> A2
    A1 --> A3
    A2 --> D1
    A2 --> D2
    A3 --> D2
    I1 -.->|"реализует порт"| D2
    I2 -.->|"реализует порт"| D2
    I3 -.->|"оборачивает адаптеры"| I1
    I3 -.->|"оборачивает адаптеры"| I2
    I4 -.->|"реализует порт"| D2
    T1 --> I5
    T2 --> I5
    T2 --> I6
    C3 --> I1
    C3 --> I2
    C3 --> I4
    C1 --> C3
    C2 --> I1
    C2 --> I2
    A2 --> I7
```

**Правило зависимости:** стрелки идут только внутрь. `domain/` не импортирует ни `supabase`, ни `aiogram`, ни `groq` — поэтому use cases тестируются фейками без сети (см. `tests/test_business_logic.py`).

---

## 2. Один транспорт вместо двух

До рефакторинга существовали два независимых пути: вебхук в `main.py` и хендлеры aiogram, которые никто не вызывал (а внутри них — прямая запись в Supabase, из-за которой сообщение сохранялось дважды).

Сейчас один путь (хендлеры собираются фабрикой `build_router(services)`, поэтому тесты поднимают изолированный `Dispatcher`):

```mermaid
sequenceDiagram
    autonumber
    participant TG as Telegram
    participant FA as FastAPI main.py
    participant DP as aiogram Dispatcher
    participant H as handlers.py
    participant UC as use case
    participant DB as Supabase

    TG->>FA: POST /webhook
    FA->>FA: секрет, дедуп, лимиты, бюджет
    FA->>DP: feed_webhook_update
    DP->>H: команда или текст
    H->>UC: execute
    UC->>DB: upsert users, insert messages
    UC-->>H: ответ
    H->>TG: sendMessage
```

Плюсы: единая проверка безопасности, единые лимиты, единая запись в БД, никакого дублирования логики.

---

## 3. Как обрабатывается запрос (техническая трассировка)

```mermaid
flowchart LR
    A["update.message.text<br/>(JSON от Telegram)"] --> B["types.Update.model_validate<br/>(aiogram)"]
    B --> C["Dispatcher → handle_ai<br/>(adapters/telegram/handlers.py)"]
    C --> D["DomainMessage(user_id, text, username)<br/>(domain/entities.py)"]
    D --> E["ProcessMessageUseCase.execute<br/>(application/use_cases)"]
    E --> F["FallbackAIAdapter.generate_response<br/>(infrastructure/ai)"]
    E --> H1["История диалога<br/>(get_recent, AI_HISTORY_DEPTH)"]
    E --> H2["Кэш вопросов<br/>(cache.py)"]
    F --> G["GroqAdapter или OllamaAdapter"]
    G --> H["AsyncGroq.chat.completions.create<br/>или POST /api/chat"]
    H --> I["SupabaseMessageRepository.save<br/>(infrastructure/db)"]
    I --> J["users upsert + messages insert<br/>(PostgREST)"]
    E --> K["split_text → message.answer<br/>(adapters/telegram)"]
```

Все сетевые вызовы асинхронные: `AsyncGroq`, `httpx.AsyncClient`, Supabase SDK (синхронный, но короткие запросы на бесплатном тарифе). Раньше в `GroqAdapter` использовался синхронный клиент внутри `async def` — это блокировало event loop и подвешивало весь сервис на время ответа модели.

---

## 4. Состояния сервиса

```mermaid
stateDiagram-v2
    state "healthy: AI и Telegram готовы" as H
    state "degraded: нет AI или нет токена" as D
    state "webhook 503: бот не инициализирован" as X

    [*] --> H
    [*] --> D: нет GROQ_API_KEY или BOT_TOKEN
    D --> H: ключи добавлены и сервис перезапущен
    D --> X: пришёл update при отсутствии Dispatcher
    H --> D: ключ отозван или пул провайдеров пуст
```

`GET /health` возвращает `status`, `ai`, `storage`, `telegram`, `free_tier_budget_left` — удобно и для UptimeRobot, и для человека.

---

## 5. Деплой

```mermaid
flowchart TB
    subgraph DEV["Разработка"]
        D1["uvicorn на localhost:8000<br/>(main:app)"]
        D2["cloudflared tunnel<br/>публичный https-адрес"]
        D1 --> D2
    end

    subgraph PROD["Продакшн — Render free"]
        P1["Render web service<br/>(python 3.11, buildCommand pip install)"]
        P2["Переменные окружения<br/>(render.yaml: sync false = секреты в панели)"]
        P3["Внешний пингер<br/>GET /health каждые 10 мин"]
        P1 --- P2
        P3 -.->|"не даёт заснуть"| P1
    end

    subgraph EXT["Внешние бесплатные сервисы"]
        E1["Telegram Bot API<br/>setWebhook на /webhook"]
        E2["Groq Cloud<br/>LLM по HTTPS"]
        E3["Supabase<br/>Postgres + PostgREST"]
    end

    D2 -.->|"тестовый вебхук"| E1
    E1 -->|"update"| P1
    P1 -->|"chat/completions"| E2
    P1 -->|"insert/select"| E3
```

Шаги деплоя — в [README](../README.md#деплой-на-render-бесплатный-тариф).

Docker-вариант: `Dockerfile` (python:3.11-slim, непривилегированный пользователь, `$PORT` из окружения). `render.yaml` использует нативный Python-рантайм — он холодно стартует быстрее, чем сборка образа.

---

## 6. Устойчивость и деградация

| Отказ | Обнаружение | Реакция | Вид для пользователя |
|---|---|---|---|
| Groq 429 / таймаут | исключение в `GroqAdapter` | пробуем Ollama, затем `GRACEFUL_FALLBACK` | «попробуй через минуту» |
| Ollama лежит | `httpx` connection error | отказ | тот же текст |
| Supabase недоступен | `StorageError` в логах | ответ всё равно отправляется | ответ есть, история не пишется |
| Telegram 400 на длинном тексте | длина > 4000 | нарезка | несколько сообщений подряд |
| Неизвестное исключение в хендлере | `ErrorHandlingMiddleware` | лог + `None` | ничего (Telegram не зависает) |
| Секрет не совпал | сравнение заголовка | 403 | ничего |
| Дубликат update | кэш `update_id` | `duplicate` | ничего (ответ уже был) |

Принцип: **любая деградация заканчивается человеческим текстом**, а не HTTP 500.

---

## 7. Компромиссы, которые сделаны осознанно

| Решение | Почему | Цена |
|---|---|---|
| Состояние лимитов в памяти процесса | Redis — это платный сервис | нельзя масштабировать на 2+ инстанса |
| Supabase SDK вызывается синхронно | простота, запросы короткие | риск блокировки при медленной сети |
| Нет очереди сообщений | на 80 запросов в сутки не нужна | при всплеске возможны таймауты |
| Нет миграций (SQL вручную) | Supabase free без CLI-пайплайна | схема живёт в этом репозитории, а не в БД |
| Один бот — один процесс | Render free = 1 инстанс | горизонтального масштабирования нет |

---

## 8. Локальная разработка

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
python -m pytest -q                 # 16 тестов, без сети
python -m debug_config              # проверка, что окружение подхватилось (секреты замаскированы)
python -m uvicorn main:app --reload --port 8000
```

Проверить вебхук локально, не имея публичного адреса:

```bash
curl -X POST localhost:8000/webhook \
  -H "Content-Type: application/json" \
  -H "X-Telegram-Bot-Api-Secret-Token: <секрет>" \
  -d '{"update_id":1,"message":{"message_id":1,"date":0,"chat":{"id":1,"type":"private"},"from":{"id":1,"is_bot":false,"first_name":"T"},"text":"привет"}}'
```

Если `BOT_TOKEN` не задан, ответ будет 503 — это ожидаемое поведение, а не баг.

---

## 9. Схема базы и миграции

Схема версионируется SQL-файлами в [`migrations/`](../migrations):

| Файл | Что делает |
|---|---|
| `001_init.sql` | создаёт `users` и `messages`, уникальность `(sender_id, telegram_message_id)`, индексы, включает RLS |
| `002_add_telegram_message_id.sql` | для баз, созданных раньше: добавляет колонку и уникальный индекс |

Применяются вручную в SQL Editor Supabase — бесплатный тариф не даёт CI-пайплайна миграций. Отдельный документ с моделью данных: [DATA-MODEL.md](DATA-MODEL.md).

---

## 10. Контракт API и зависимости

**Контракт.** Источник правды — приложение FastAPI. Зафиксированный контракт лежит в [`openapi.yaml`](../openapi.yaml) и проверяется тестами: расхождение ломает CI. Swagger UI — `/docs`, схема — `/openapi.json`. Обновление: `python -m scripts.export_openapi`.

**Почему `aiogram<3.33`.** Версия 3.33 добавила `rich_text_union`, который строит тип `Annotated[list[RichTextUnion], FailFast(), Tag("list")]`, а `FailFast()` не хешируем. CPython 3.11 при сборке `Union` из `Annotated`-веток прогоняет метаданные через `set()` → `TypeError: unhashable type: 'FailFast'` прямо при импорте. Проверено на 3.30–3.32 (работают) и 3.33 (падает). Дополнительно aiogram 3.32 требует `pydantic<2.13` — поэтому в требованиях зафиксировано `<2.12`. Пин снимается после переезда на Python 3.12 (см. [IMPROVEMENTS.md](IMPROVEMENTS.md#2-aiogram-что-сделано-и-что-даёт-апгрейд)).

**Версии-«заложники»:**

| Пакет | Ограничение | Причина |
|---|---|---|
| `aiogram` | `<3.33` | описано выше |
| `pydantic` | `>=2.11.7,<2.12` | нижняя граница — требование supabase, верхняя — совместимость с aiogram 3.32 |
| Python | `3.11` | совместимость всей связки; 3.12 проверяется в CI информативно |

---

## 11. Что смотреть при инциденте

1. `GET /health` — жив ли сервис, есть ли AI и бюджет.
2. Логи Render, искать: `Groq недоступен`, `Все AI-провайдеры недоступны`, `Supabase insert error`, `Общий бюджет AI исчерпан`.
3. Telegram: `python -m scripts.set_webhook --info` — куда реально смотрит бот и были ли ошибки доставки.
4. `GET /health/deep` — доступна ли база (этот же эндпоинт будит Render и не даёт Supabase уйти в паузу).
5. Supabase → Table editor → `messages` — есть ли свежие строки.
