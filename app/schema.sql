-- Everything the server stores, in SQLite or Postgres. db.py adjusts the few words that differ. It never holds a private key or an unwrapped AES key.

CREATE TABLE IF NOT EXISTS users (
    UserID INTEGER PRIMARY KEY AUTOINCREMENT,
    Username TEXT NOT NULL,
    PasswordHash TEXT,                 -- salted scrypt; NULL for demo users, who cannot log in
    FirstName TEXT NOT NULL,
    LastName TEXT NOT NULL,
    PublicRSAKey TEXT,                 -- JWK, made in the browser
    DemoID TEXT,                       -- set only for the two users of a /demo visit
    ExpiresAt BIGINT                   -- unix seconds, demo users only
);

-- One row per direction, so each side has its own unread counter
CREATE TABLE IF NOT EXISTS connections (
    SenderID INTEGER NOT NULL REFERENCES users(UserID) ON DELETE CASCADE,
    RecipientID INTEGER NOT NULL REFERENCES users(UserID) ON DELETE CASCADE,
    NotificationCounter INTEGER NOT NULL DEFAULT 0,
    LastActivity BIGINT NOT NULL,
    -- What the sender chose to send with. Only for showing to the recipient: browsers never obey it.
    Cipher TEXT NOT NULL DEFAULT 'AES' CHECK (Cipher IN ('AES', 'XOR')),
    PRIMARY KEY (SenderID, RecipientID)
);

-- One AES key, chosen by the sender and wrapped separately for each person
CREATE TABLE IF NOT EXISTS sessions (
    SessionID INTEGER PRIMARY KEY AUTOINCREMENT,
    SenderID INTEGER NOT NULL REFERENCES users(UserID) ON DELETE CASCADE,
    RecipientID INTEGER NOT NULL REFERENCES users(UserID) ON DELETE CASCADE,
    SenderEncryptedAESKey TEXT NOT NULL,
    RecipientEncryptedAESKey TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    MessageID INTEGER PRIMARY KEY AUTOINCREMENT,
    SessionID INTEGER NOT NULL REFERENCES sessions(SessionID) ON DELETE CASCADE,
    ClientID TEXT NOT NULL,            -- made by the sender, so a retry is not stored twice
    DataFormat TEXT NOT NULL CHECK (DataFormat IN ('text', 'file')),
    EncryptedContent TEXT,             -- base64 ciphertext, for text
    Size INTEGER NOT NULL,
    IV TEXT NOT NULL,
    Timestamp BIGINT NOT NULL,
    Cipher TEXT NOT NULL DEFAULT 'AES' CHECK (Cipher IN ('AES', 'XOR')),
    Salt TEXT CHECK ((Cipher = 'XOR') = (Salt IS NOT NULL)),
    UNIQUE (SessionID, ClientID)
);

-- The encrypted files, apart from messages so that listing a chat does not read them
CREATE TABLE IF NOT EXISTS files (
    MessageID INTEGER PRIMARY KEY REFERENCES messages(MessageID) ON DELETE CASCADE,
    Content BLOB NOT NULL
);

-- Two names cannot differ only in capitals
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_name ON users (lower(Username));
CREATE INDEX IF NOT EXISTS idx_sessions_pair ON sessions (SenderID, RecipientID);
CREATE INDEX IF NOT EXISTS idx_users_expiry ON users (ExpiresAt);
