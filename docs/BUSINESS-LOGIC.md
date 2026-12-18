# Бизнес-логика: все сценарии бота

> Как читать диаграммы: **основной текст — по-русски, для нетехнического читателя**. В скобках — физическая реализация: файл, endpoint, таблица, поле. Если в скобках указано `messages.text`, это буквально колонка `text` в таблице `messages`.
>
> Логика восстановлена из кода `main.py`, `adapters/telegram/handlers.py`, `application/`, `infrastructure/`, `core/config.py`.

---

## 1. Карта продукта: что вообще может произойти

```mermaid
flowchart TD
    U["Пользователь в Telegram<br/>(любой чат, любой текст)"] --> W["POST /webhook<br/>(main.py: webhook)"]

    W --> SEC{"Секрет вебхука верный?<br/>(заголовок X-Telegram-Bot-Api-Secret-Token)"}
    SEC -->|"нет"| SEC_NO["403, ничего не происходит<br/>(записи в БД нет)"]
    SEC -->|"да, или секрет не настроен"| DUP{"Этот update уже обрабатывали?<br/>(update_id, кэш 10 минут)"}
    DUP -->|"да"| DUP_YES["Ответ duplicate<br/>(второй записи в messages нет)"]
    DUP -->|"нет"| KIND{"Что прислали?"}

    KIND -->|"команда /start, /help, /stats"| CMD["Обычный ответ на команду<br/>(adapters/telegram/handlers.py)<br/>квота AI не тратится"]
    KIND -->|"нажатие кнопки"| BTN["Ответ на callback<br/>(callback_data: help_usage, help_about, stats)<br/>квота AI не тратится"]
    KIND -->|"обычный текст"| LIM{"Личный лимит не превышен?<br/>(middleware: 6 в минуту, 20 в сутки)"}
    KIND -->|"стикер, фото, голос"| SIL["Молчание<br/>(хендлер для F.text не срабатывает)"]

    LIM -->|"превышен"| LIM_NO["Вежливая просьба подождать<br/>(текст RATE_LIMIT_REPLY или DAILY_LIMIT_REPLY)<br/>в БД не пишем, AI не вызываем"]
    LIM -->|"в норме"| BUD{"Общий бюджет бота есть?<br/>(middleware: 8 в минуту, 80 в сутки)"}
    BUD -->|"исчерпан"| BUD_NO["Сообщение об исчерпании<br/>(BUDGET_EXHAUSTED_REPLY)"]
    BUD -->|"есть"| HIST["Загрузка последних шагов диалога<br/>(messages.get_recent, AI_HISTORY_DEPTH)"]
    HIST --> CACHE{"Такой вопрос уже задавали?<br/>(кэш в памяти процесса)"}
    CACHE -->|"да"| CACHED["Ответ из кэша<br/>(модель не вызывается, квота цела)"]
    CACHE -->|"нет"| GEN["Генерация ответа<br/>(ProcessMessageUseCase.execute)"]

    GEN --> PROVIDER{"Основной AI ответил?<br/>(Groq, openai/gpt-oss-20b)"}
    PROVIDER -->|"нет, ошибка или 429"| FALL{"Есть резервный AI?<br/>(OLLAMA_HOST задан)"}
    FALL -->|"да"| OLL["Запрос в локальную Ollama<br/>(POST /api/chat)"]
    FALL -->|"нет или тоже ошибка"| GRACE["Вежливый отказ<br/>(core/prompts.GRACEFUL_FALLBACK)"]
    PROVIDER -->|"да"| ANSWER["Текст ответа"]

    OLL --> ANSWER
    OLL -->|"тоже ошибка"| GRACE
    GEN --> CACHE_PUT["Запоминание ответа в кэше<br/>(кроме вежливого отказа)"]
    CACHE_PUT --> ANSWER
    CACHED --> ANSWER
    ANSWER --> SAVE["Сохранение пары вопрос+ответ<br/>(upsert users, insert messages)"]
    GRACE --> SAVE
    SAVE --> SEND{"Ответ длиннее 4000 символов?<br/>(settings.telegram_message_limit)"}
    SEND -->|"да"| SPLIT["Нарезка на части<br/>(adapters/telegram/utils.py)"]
    SEND -->|"нет"| ONE["Одно сообщение"]
    SPLIT --> DELIVER["Отправка в Telegram<br/>(sendMessage)"]
    ONE --> DELIVER
    DELIVER --> U2["Пользователь читает ответ"]
```

---

## 2. Сценарий S1 — первое сообщение нового человека

**Что видит пользователь:** пишет «привет» — через 1–3 секунды получает ответ.

**Что происходит внутри:**

1. Telegram присылает `update` с `message.text` и `from.id`.
2. Проходят проверки: секрет → антидубль → лимиты → бюджет.
3. AI генерирует ответ.
4. Бот **заводит пользователя** в справочнике и **пишет пару** «вопрос + ответ» одной строкой.
5. Ответ уходит в чат.

```mermaid
sequenceDiagram
    autonumber
    participant U as Пользователь
    participant TG as Telegram Bot API
    participant API as FastAPI /webhook
    participant DP as aiogram Dispatcher
    participant UC as ProcessMessage
    participant AI as AI Groq или Ollama
    participant DB as Supabase

    U->>TG: «привет»
    TG->>API: POST /webhook с update
    API->>API: проверка секрета и дублей
    API->>API: личный лимит и бюджет AI
    API->>DP: feed_webhook_update
    DP->>UC: execute с Message user_id и text
    UC->>AI: generate_response
    AI-->>UC: текст ответа
    UC->>DB: upsert users по user_id
    UC->>DB: insert messages с text и ai_response
    DB-->>UC: id новой записи
    UC-->>DP: ответ и id
    DP->>TG: sendMessage
    TG-->>U: ответ бота
```

Физическая трассировка: `messages.sender_id = from.id`, `messages.receiver_id = -1`, `messages.text = вопрос`, `messages.ai_response = ответ`, `messages.created_at = messages.ai_generated_at ≈ сейчас`.

---

## 3. Сценарий S2 — повторный вопрос (история)

Пользователь уже есть в базе. Первый шаг «upsert users» ничего не ломает: запись обновляется по `user_id` (`on_conflict="user_id"`), `created_at` перезаписывается текущим временем.

⚠️ **Известное ограничение:** история диалога в промпт **не подставляется** — каждый вопрос обрабатывается изолированно (`ProcessMessageUseCase` передаёт `history=[]`). Функция `ai_history_depth` зарезервирована под будущую память диалога. В базе при этом лежит всё, что нужно для её включения.

---

## 4. Сценарий S3 — команда `/stats`

1. Хендлер `cmd_stats` вызывает `services.get_stats.execute(user_id)`.
2. Use case делает два запроса: `count(*)` по всей таблице и `count(*)` с фильтром `sender_id = user_id`.
3. Пользователь получает «Всего сообщений: N, Твоих сообщений: M».

Лимиты и бюджет AI на этот сценарий **не распространяются** — модель не вызывается.

```mermaid
flowchart LR
    A["/stats"] --> B["GetStatsUseCase<br/>(application/use_cases/get_stats.py)"]
    B --> C["count всех строк<br/>(messages, count=exact)"]
    B --> D["count строк пользователя<br/>(messages where sender_id = from.id)"]
    C --> E["Сообщение в чат<br/>Всего N, твоих M"]
    D --> E
```

Деградация: если Supabase не настроен, возвращается `status: storage_disabled` и нули — бот не падает.

---

## 5. Сценарий S4 — `/help` и кнопки

`/help` присылает справку и три кнопки: «Как использовать», «О боте», «Статистика». Каждая кнопка — свой `callback_data` (`help_usage`, `help_about`, `stats`), обрабатывается отдельным хендлером. Кнопки не тратят квоту AI.

---

## 6. Сценарий S5 — пользователь спамит

**Намерение:** защитить общую квоту от одного активного человека.

```mermaid
flowchart TD
    M["Сообщение пришло"] --> Q1{"Больше 20 сообщений<br/>за сутки от этого user_id?"}
    Q1 -->|"да"| R1["Ответ DAILY_LIMIT_REPLY<br/>квота закончится завтра"]
    Q1 -->|"нет"| Q2{"Больше 6 сообщений<br/>за последнюю минуту?"}
    Q2 -->|"да"| R2["Ответ RATE_LIMIT_REPLY<br/>попроси паузу"]
    Q2 -->|"нет"| Q3{"Бот уже потратил<br/>80 вызовов за сутки?"}
    Q3 -->|"да"| R3["Ответ BUDGET_EXHAUSTED_REPLY<br/>лимит на весь бот"]
    Q3 -->|"нет"| OK["Вызов AI разрешён<br/>(счётчик увеличивается)"]
    R1 --> X["Запись в messages не создаётся"]
    R2 --> X
    R3 --> X
```

Важно: отказ **не сохраняется** в базу, чтобы спам не съедал ещё и место в Supabase. Настройки — `RATE_LIMIT_PER_MINUTE`, `RATE_LIMIT_PER_DAY`, `GLOBAL_*` (`core/config.py`).

---

## 7. Сценарий S6 — провайдер AI недоступен

```mermaid
flowchart TD
    A["Запрос к Groq<br/>(/chat/completions)"] --> B{"Успех?"}
    B -->|"да"| C["Ответ пользователю"]
    B -->|"429 квота / таймаут / сеть"| D{"OLLAMA_HOST задан?"}
    D -->|"нет"| E["GRACEFUL_FALLBACK<br/>попробуй через минуту"]
    D -->|"да"| F["Запрос в Ollama<br/>(POST /api/chat)"]
    F --> G{"Успех?"}
    G -->|"да"| C
    G -->|"нет"| E
    E --> H["Пара всё равно сохраняется<br/>(вопрос + текст отказа)"]
    C --> H
```

Почему так: пользователь никогда не видит «500 Internal Server Error». Он видит человеческий текст, а в базе остаётся след — по нему можно посчитать долю отказов.

---

## 8. Сценарий S7 — Telegram повторяет доставку

Telegram повторяет `POST /webhook`, если не получил ответ быстро. Без защиты это дало бы **две записи** в `messages` и два списания квоты на один вопрос.

Защита: `UpdateDedupCache` (`infrastructure/rate_limit.py`) помнит `update_id` 10 минут; повтор получает `{"status":"duplicate"}` и не доходит до AI.

---

## 9. Жизненный цикл одного сообщения

```mermaid
stateDiagram-v2
    state "Пришло в /webhook" as s1
    state "Отклонено секретом (403)" as s2
    state "Отброшено как дубликат" as s3
    state "Отклонено лимитом пользователя" as s4
    state "Отклонено бюджетом бота" as s5
    state "Ответ AI получен" as s6
    state "Вежливый отказ AI" as s7
    state "Сохранено в messages" as s8
    state "Доставлено пользователю" as s9

    [*] --> s1
    s1 --> s2: секрет не совпал
    s1 --> s3: update_id уже видели
    s1 --> s4: больше 6 в минуту или 20 в сутки
    s1 --> s5: бюджет 80 в сутки исчерпан
    s1 --> s6: провайдер ответил
    s1 --> s7: все провайдеры недоступны
    s6 --> s8: insert в messages
    s7 --> s8: insert в messages
    s8 --> s9: sendMessage
    s9 --> [*]
    s2 --> [*]
    s3 --> [*]
    s4 --> [*]
    s5 --> [*]
```

---

## 10. Сценарий S8 — «бот помнит, о чём говорили»

Перед генерацией ответа бот достаёт из базы последние `AI_HISTORY_DEPTH` шагов (по умолчанию 5) и передаёт их модели как историю.

```mermaid
flowchart LR
    A["Вопрос пользователя"] --> B["get_recent<br/>(messages where sender_id, order by created_at desc)"]
    B --> C["Пара «вопрос + ответ» на каждый шаг<br/>(role user / assistant)"]
    C --> D["Промпт с историей<br/>(GroqAdapter / OllamaAdapter)"]
```

Важно: история **не заменяет** сохранение — новый шаг всё равно пишется одной записью. Если база недоступна, история пустая и бот просто отвечает без контекста.

## 11. Сценарий S9 — повторный вопрос не тратит квоту

Кэш сравнивает нормализованный текст (регистр, пробелы, знаки в конце). При совпадении модель не вызывается, но пара всё равно сохраняется — статистика и `/stats` остаются честными.

```mermaid
flowchart TD
    Q["Текст вопроса"] --> N["Нормализация<br/>нижний регистр, пробелы, пунктуация"]
    N --> K{"Есть в кэше<br/>и не истёк TTL?"}
    K -->|"да"| HIT["Ответ из кэша<br/>(AI не вызывается)"]
    K -->|"нет"| MISS["Запрос к модели"]
    MISS --> SAVE["Ответ в кэш<br/>(TTL 3600 с, максимум 200 записей)"]
    HIT --> R["Ответ пользователю"]
    SAVE --> R
```

Отдельное правило: **вежливый отказ не кэшируется**. Иначе временный сбой провайдера «залипал» бы на час и врал пользователям.

## 12. Сценарий S10 — удаление своей истории

1. `/delete_me` или кнопка «Удалить мою историю» → бот показывает подтверждение с двумя кнопками.
2. `delete_confirm` → удаляются все строки пользователя (`messages where sender_id`), бот сообщает их количество.
3. `delete_cancel` → ничего не меняется.

Удаление необратимо и не затрагивает чужие записи.

## 13. Правила бизнес-логики (реестр)

| № | Правило | Реализация | Проверка |
|---|---|---|---|
| R1 | Обрабатываем только текст | `F.text` в `handlers.py` | нет хендлера для медиа |
| R2 | Команды приоритетнее обычного текста | порядок регистрации + `~F.text.startswith("/")` | `test_commands_do_not_consume_ai_quota` |
| R3 | Вебхук проверяется секретом | `main.webhook` | `test_webhook_rejects_foreign_secret` |
| R4 | Повторный update не обрабатывается | `UpdateDedupCache` | smoke-тест в `main.py` |
| R5 | Лимит пользователя: 6/мин, 20/сутки | `SlidingWindowRateLimiter` | `test_rate_limiter_blocks_after_threshold` |
| R6 | Общий бюджет: 8/мин, 80/сутки | `GlobalBudgetLimiter` | `test_webhook_enforces_global_budget` |
| R7 | Квота тратится только на запросы к AI | `_is_ai_request` | `test_commands_do_not_consume_ai_quota` |
| R8 | При сбое основного AI пробуем резервный | `FallbackAIAdapter` | `test_fallback_switches_to_secondary_provider` |
| R9 | Если все AI недоступны — человеческий отказ | `GRACEFUL_FALLBACK` | `test_fallback_returns_polite_message` |
| R10 | Вопрос и ответ сохраняются вместе | `SupabaseMessageRepository.save` | `test_process_message_saves_pair_question_and_answer` |
| R11 | Без БД бот продолжает отвечать | `repo=None` в use case | `test_process_message_works_without_storage` |
| R12 | Длинный ответ режется на части | `split_text` | `test_text_splitter_respects_limit` |
| R13 | В промпт подставляются последние шаги диалога | `ProcessMessageUseCase._history` | `test_history_is_passed_to_ai_from_storage` |
| R14 | Повторный вопрос не вызывает модель | `QuestionCache` | `test_repeated_question_is_answered_from_cache_without_ai_call` |
| R15 | Вежливый отказ не кэшируется | `process_message.execute` | `test_cache_does_not_store_graceful_fallback` |
| R16 | Повторный update не создаёт дубль в БД | `upsert ... on_conflict=sender_id,telegram_message_id` | `test_repeated_telegram_update_is_not_duplicated` |
| R17 | `/delete_me` удаляет только свои записи | `DeleteMyDataUseCase` | `test_delete_my_data_removes_only_own_rows` |
| R18 | Лимиты применяются middleware, а не вебхуком | `ThrottlingMiddleware` | `test_throttling_middleware_blocks_when_budget_is_spent` |

---

## 11. Что происходит ночью и в простое

| Ситуация | Поведение | Следствие для пользователя |
|---|---|---|
| Render заснул после 15 минут тишины | первый запрос запускает контейнер | ответ придёт через ~40–60 секунд |
| Supabase поставил проект на паузу | запись вернёт ошибку `StorageError`, ответ всё равно уйдёт | история «пропустит» сообщения |
| Суточная квота Groq кончилась | бюджет бота исчерпан → `BUDGET_EXHAUSTED_REPLY` | «лимит обновится в течение суток» |
| Telegram недоступен | ошибка отправки в логах, запись в БД остаётся | сообщение можно найти в базе |

Круглосуточной гарантии в модели «0 ₽» нет по определению — и это честно написано в интерфейсе, а не скрыто.
