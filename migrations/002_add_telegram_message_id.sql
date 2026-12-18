-- Для баз, созданных до появления идемпотентной записи.
-- Добавляет telegram_message_id и уникальный индекс (sender_id, telegram_message_id).

alter table public.messages
    add column if not exists telegram_message_id bigint;

-- Уникальность по паре «пользователь + сообщение Telegram».
-- NULL значения не конфликтуют: старые строки без id остаются как есть.
create unique index if not exists messages_sender_telegram_uidx
    on public.messages (sender_id, telegram_message_id);

-- Ускоряет выборку истории для памяти диалога (get_recent).
create index if not exists messages_history_idx
    on public.messages (sender_id, created_at desc);
