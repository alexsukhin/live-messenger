"""All SQL lives here, and works in both SQLite and Postgres. Every query is parameterised."""
import time

from .db import getDB
from .users import User


def _update(sql, values):
    db = getDB()
    db.execute(sql, values)
    db.commit()


def _insert(sql, values):
    """Returns the new row's ID."""
    db = getDB()
    [row] = db.execute(sql, values).fetchall()
    db.commit()
    return row[0]


# Users

def insertUser(username, passwordHash, firstName, lastName, demoID=None, expiresAt=None):
    return _insert(
        """INSERT INTO users (Username, PasswordHash, FirstName, LastName, DemoID, ExpiresAt)
        VALUES (?, ?, ?, ?, ?, ?) RETURNING UserID""",
        (username, passwordHash, firstName, lastName, demoID, expiresAt))


def getUserByID(userID):
    row = getDB().execute("SELECT * FROM users WHERE UserID = ?", (userID,)).fetchone()
    if row is None:
        return None
    user = User(row)
    return None if user.expired else user


def getUser(username):
    """Looks up a real account. Demo users can never be found by name."""
    row = getDB().execute(
        "SELECT * FROM users WHERE lower(Username) = ? AND DemoID IS NULL", (username.lower(),)).fetchone()
    return User(row) if row else None


def getUserByLogin(loginID):
    """Finds the user a login cookie belongs to, unless their password has changed since."""
    userID = loginID.partition(".")[0]
    user = getUserByID(int(userID)) if userID.isdecimal() else None
    return user if user and user.get_id() == loginID else None


def updateUsername(userID, username):
    _update("UPDATE users SET Username = ? WHERE UserID = ?", (username, userID))


def updateName(userID, firstName, lastName):
    _update("UPDATE users SET FirstName = ?, LastName = ? WHERE UserID = ?", (firstName, lastName, userID))


def updatePassword(userID, passwordHash):
    _update("UPDATE users SET PasswordHash = ? WHERE UserID = ?", (passwordHash, userID))


def updateRSAPublicKey(userID, publicKey):
    _update("UPDATE users SET PublicRSAKey = ? WHERE UserID = ?", (publicKey, userID))


# Connections

def insertConnection(userID, otherID):
    """Adds both directions, so each person sees the other."""
    db, now = getDB(), int(time.time())
    db.executemany(
        "INSERT INTO connections (SenderID, RecipientID, LastActivity) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
        [(userID, otherID, now), (otherID, userID, now)])
    db.commit()


def connectionExists(userID, otherID):
    return getDB().execute(
        "SELECT 1 FROM connections WHERE SenderID = ? AND RecipientID = ?",
        (userID, otherID)).fetchone() is not None


def shareConnection(userID, otherID):
    """True if the two users have a contact in common."""
    return getDB().execute(
        """SELECT 1 FROM connections a JOIN connections b ON a.RecipientID = b.SenderID
        WHERE a.SenderID = ? AND b.RecipientID = ?""", (userID, otherID)).fetchone() is not None


def getConnections(userID):
    rows = getDB().execute(
        """SELECT UserID, Username, FirstName, LastName FROM connections
        JOIN users ON UserID = RecipientID WHERE SenderID = ?""", (userID,)).fetchall()
    return [{"userID": r["UserID"], "username": r["Username"],
             "firstName": r["FirstName"], "lastName": r["LastName"]} for r in rows]


def getChatUsers(userID):
    """Contacts, most recent first."""
    rows = getDB().execute(
        """SELECT UserID, Username, FirstName, LastName, NotificationCounter, LastActivity
        FROM connections JOIN users ON UserID = RecipientID
        WHERE SenderID = ? ORDER BY LastActivity DESC, UserID DESC""", (userID,)).fetchall()
    return [{"userID": r["UserID"], "username": r["Username"], "firstName": r["FirstName"],
             "lastName": r["LastName"], "notificationCounter": r["NotificationCounter"],
             "lastActivity": r["LastActivity"]} for r in rows]


def incrementNotificationCounter(userID, fromID):
    _update("""UPDATE connections SET NotificationCounter = NotificationCounter + 1
            WHERE SenderID = ? AND RecipientID = ?""", (userID, fromID))


def resetNotificationCounter(userID, fromID):
    _update("UPDATE connections SET NotificationCounter = 0 WHERE SenderID = ? AND RecipientID = ?",
            (userID, fromID))


def getCipher(userID, otherID):
    """What userID last chose to send to otherID with."""
    row = getDB().execute(
        "SELECT Cipher FROM connections WHERE SenderID = ? AND RecipientID = ?", (userID, otherID)).fetchone()
    return row["Cipher"]


def updateCipher(userID, otherID, cipher):
    _update("UPDATE connections SET Cipher = ? WHERE SenderID = ? AND RecipientID = ?", (cipher, userID, otherID))


# Sessions

def insertSession(senderID, recipientID, senderKey, recipientKey):
    return _insert(
        """INSERT INTO sessions (SenderID, RecipientID, SenderEncryptedAESKey, RecipientEncryptedAESKey)
        VALUES (?, ?, ?, ?) RETURNING SessionID""", (senderID, recipientID, senderKey, recipientKey))


def getSession(sessionID):
    return getDB().execute("SELECT * FROM sessions WHERE SessionID = ?", (sessionID,)).fetchone()


# Messages

MESSAGE_SELECT = """SELECT m.*, s.SenderID, s.RecipientID, s.SenderEncryptedAESKey, s.RecipientEncryptedAESKey
    FROM messages m JOIN sessions s ON s.SessionID = m.SessionID"""


def insertMessage(chat, clientID, dataFormat, content, size, cipher, IV, salt):
    """Returns (message ID, whether it is new). A retry returns the first copy."""
    db, now = getDB(), int(time.time())
    text, file = (None, content) if dataFormat == "file" else (content, None)
    new = db.execute(
        """INSERT INTO messages (SessionID, ClientID, DataFormat, EncryptedContent, Size, Cipher, IV, Salt, Timestamp)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (SessionID, ClientID) DO NOTHING RETURNING MessageID""",
        (chat["SessionID"], clientID, dataFormat, text, size, cipher, IV, salt, now)).fetchall()
    if new:
        if file is not None:
            db.execute("INSERT INTO files (MessageID, Content) VALUES (?, ?)", (new[0]["MessageID"], file))
        db.execute(
            """UPDATE connections SET LastActivity = ?
            WHERE (SenderID = ? AND RecipientID = ?) OR (SenderID = ? AND RecipientID = ?)""",
            (now, chat["SenderID"], chat["RecipientID"], chat["RecipientID"], chat["SenderID"]))
    db.commit()
    row = db.execute("SELECT MessageID FROM messages WHERE SessionID = ? AND ClientID = ?",
                     (chat["SessionID"], clientID)).fetchone()
    return row["MessageID"], bool(new)


def getMessage(messageID):
    return getDB().execute(MESSAGE_SELECT + " WHERE m.MessageID = ?", (messageID,)).fetchone()


def getFile(messageID):
    row = getDB().execute("SELECT Content FROM files WHERE MessageID = ?", (messageID,)).fetchone()
    return row["Content"] if row else None


def getChatMessages(userID, otherID, limit=200):
    rows = getDB().execute(
        MESSAGE_SELECT + """ WHERE (s.SenderID = ? AND s.RecipientID = ?) OR (s.SenderID = ? AND s.RecipientID = ?)
        ORDER BY m.MessageID DESC LIMIT ?""", (userID, otherID, otherID, userID, limit)).fetchall()
    return [messageFor(userID, row) for row in reversed(rows)]


def messageFor(userID, row):
    """The message as one person receives it, with the AES key wrapped for them only."""
    mine = row["SenderID"] == userID
    return {
        "messageID": row["MessageID"], "sessionID": row["SessionID"], "clientID": row["ClientID"],
        "senderID": row["SenderID"], "recipientID": row["RecipientID"],
        "dataFormat": row["DataFormat"], "content": row["EncryptedContent"],
        "cipher": row["Cipher"], "IV": row["IV"], "salt": row["Salt"],
        "timestamp": row["Timestamp"],
        "encryptedAESKey": row["SenderEncryptedAESKey"] if mine else row["RecipientEncryptedAESKey"],
    }


# What each person has stored. Every message and session counts for a little more than its content, as it does on disk.
STORED = """(SELECT SenderID, 0 AS Messages, 1024 AS Bytes FROM sessions
    UNION ALL SELECT SenderID, 1, Size + 512 FROM messages JOIN sessions USING (SessionID)) AS stored
    JOIN users ON UserID = SenderID"""


def getStoredBytes(userID):
    """Returns (bytes from one person, bytes from all real accounts)."""
    return tuple(getDB().execute(
        f"""SELECT COALESCE(SUM(CASE WHEN UserID = ? THEN Bytes END), 0), COALESCE(SUM(Bytes), 0)
        FROM {STORED} WHERE DemoID IS NULL""", (userID,)).fetchone())


# Demo

def countDemos():
    return getDB().execute(
        "SELECT COUNT(DISTINCT DemoID) FROM users WHERE ExpiresAt > ?", (int(time.time()),)).fetchone()[0]


def getDemoUsers(demoID):
    return getDB().execute("SELECT * FROM users WHERE DemoID = ? ORDER BY UserID", (demoID,)).fetchall()


def getDemoMessages(demoID):
    """Every message in a demo, with only the start of each file."""
    return getDB().execute(
        """SELECT m.*, s.SenderID, s.RecipientID, substr(f.Content, 1, 160) AS FileStart
        FROM messages m JOIN sessions s ON s.SessionID = m.SessionID JOIN users u ON u.UserID = s.SenderID
        LEFT JOIN files f ON f.MessageID = m.MessageID WHERE u.DemoID = ? ORDER BY m.MessageID""",
        (demoID,)).fetchall()


def changeDemoMessage(demoID, messageID, content, size):
    """Overwrites a stored text with one of the same size. Only matches a message sent inside this demo."""
    db = getDB()
    cursor = db.execute(
        """UPDATE messages SET EncryptedContent = ?
        WHERE MessageID = ? AND Size = ? AND DataFormat = 'text' AND SessionID IN
            (SELECT SessionID FROM sessions JOIN users ON UserID = SenderID WHERE DemoID = ?)""",
        (content, messageID, size, demoID))
    db.commit()
    return cursor.rowcount == 1


def getDemoUsage(demoID):
    """Returns (messages in this demo, bytes in this demo, bytes in all demos)."""
    return tuple(getDB().execute(
        f"""SELECT COALESCE(SUM(CASE WHEN DemoID = ? THEN Messages END), 0),
        COALESCE(SUM(CASE WHEN DemoID = ? THEN Bytes END), 0), COALESCE(SUM(Bytes), 0)
        FROM {STORED} WHERE DemoID IS NOT NULL""", (demoID, demoID)).fetchone())


def deleteExpiredUsers():
    """Deletes expired demo users and everything linked to them."""
    _update("DELETE FROM users WHERE ExpiresAt <= ?", (int(time.time()),))


def getNextExpiry():
    """When the next demo ends, or None."""
    return getDB().execute("SELECT MIN(ExpiresAt) FROM users").fetchone()[0]
