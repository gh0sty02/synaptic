-- Saved chats: every chat and message, for signed-in users and guests.
-- Safe to run more than once.

CREATE TABLE IF NOT EXISTS chats (
    id          TEXT PRIMARY KEY,
    user_id     TEXT,
    guest_id    TEXT,
    title       TEXT NOT NULL,
    expires_at  TIMESTAMPTZ,                    -- set for guest chats only
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK ((user_id IS NULL) <> (guest_id IS NULL))
);

CREATE INDEX IF NOT EXISTS chats_user_idx ON chats (user_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS chats_guest_idx ON chats (guest_id);
CREATE INDEX IF NOT EXISTS chats_expiry_idx ON chats (expires_at) WHERE expires_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS messages (
    id          BIGSERIAL PRIMARY KEY,
    chat_id     TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role        TEXT NOT NULL CHECK (role IN ('human', 'ai')),
    content     TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('complete', 'stopped', 'failed', 'withdrawn')),
    sources     JSONB,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS messages_chat_idx ON messages (chat_id, id);

-- One row per client address: how many free questions a guest has used in this window.
CREATE TABLE IF NOT EXISTS guest_questions (
    address       TEXT PRIMARY KEY,
    window_start  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    asked         INTEGER NOT NULL
);
