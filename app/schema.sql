-- Everything the server stores. It never holds a private key or an unwrapped AES key.

CREATE TABLE IF NOT EXISTS users (
    UserID INTEGER PRIMARY KEY AUTOINCREMENT,
    Username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    PasswordHash TEXT,                 -- salted scrypt; NULL for demo users, who cannot log in
    FirstName TEXT NOT NULL,
    LastName TEXT NOT NULL,
    PublicRSAKey TEXT,                 -- JWK, made in the browser
    DemoID TEXT,                       -- set only for the two users of a /demo visit
    ExpiresAt INTEGER                  -- unix seconds, demo users only
);

-- One row per direction, so each side has its own unread counter
CREATE TABLE IF NOT EXISTS connections (
    SenderID INTEGER NOT NULL REFERENCES users(UserID) ON DELETE CASCADE,
    RecipientID INTEGER NOT NULL REFERENCES users(UserID) ON DELETE CASCADE,
    NotificationCounter INTEGER NOT NULL DEFAULT 0,
    LastActivity INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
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
    FilePath TEXT,                     -- random name in the uploads folder, for files
    Size INTEGER NOT NULL,
    IV TEXT NOT NULL,
    Timestamp INTEGER NOT NULL DEFAULT (strftime('%s', 'now')),
    Cipher TEXT NOT NULL DEFAULT 'AES' CHECK (Cipher IN ('AES', 'XOR')),
    Salt TEXT CHECK ((Cipher = 'XOR') = (Salt IS NOT NULL)),
    UNIQUE (SessionID, ClientID)
);

CREATE INDEX IF NOT EXISTS idx_sessions_pair ON sessions (SenderID, RecipientID);
CREATE INDEX IF NOT EXISTS idx_users_expiry ON users (ExpiresAt);
