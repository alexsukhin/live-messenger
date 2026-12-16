"""All SQL lives here. Every query is parameterised."""
import time

from .db import getDB
from .users import User


def _update(sql, values):
    db = getDB()
    db.execute(sql, values)
    db.commit()


# Users

def insertUser(username, passwordHash, firstName, lastName, demoID=None, expiresAt=None):
    db = getDB()
    cursor = db.execute(
        """INSERT INTO users (Username, PasswordHash, FirstName, LastName, DemoID, ExpiresAt)
        VALUES (?, ?, ?, ?, ?, ?)""",
        (username, passwordHash, firstName, lastName, demoID, expiresAt))
    db.commit()
    return cursor.lastrowid


def getUserByID(userID):
    row = getDB().execute("SELECT * FROM users WHERE UserID = ?", (userID,)).fetchone()
    if row is None:
        return None
    user = User(row)
    return None if user.expired else user


def getUser(username):
    """Looks up a real account. Demo users can never be found by name."""
    row = getDB().execute(
        "SELECT * FROM users WHERE Username = ? AND DemoID IS NULL", (username,)).fetchone()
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
    db = getDB()
    db.executemany(
        "INSERT OR IGNORE INTO connections (SenderID, RecipientID) VALUES (?, ?)",
        [(userID, otherID), (otherID, userID)])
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
    db = getDB()
    cursor = db.execute(
        """INSERT INTO sessions (SenderID, RecipientID, SenderEncryptedAESKey, RecipientEncryptedAESKey)
        VALUES (?, ?, ?, ?)""", (senderID, recipientID, senderKey, recipientKey))
    db.commit()
    return cursor.lastrowid


def getSession(sessionID):
    return getDB().execute("SELECT * FROM sessions WHERE SessionID = ?", (sessionID,)).fetchone()


# Messages

MESSAGE_SELECT = """SELECT m.*, s.SenderID, s.RecipientID, s.SenderEncryptedAESKey, s.RecipientEncryptedAESKey
    FROM messages m JOIN sessions s ON s.SessionID = m.SessionID"""


def insertMessage(chat, clientID, dataFormat, content, filePath, size, cipher, IV, salt):
    """Returns (message ID, whether it is new). A retry returns the first copy."""
    db = getDB()
    cursor = db.execute(
        """INSERT INTO messages (SessionID, ClientID, DataFormat, EncryptedContent, FilePath, Size, Cipher, IV, Salt)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (SessionID, ClientID) DO NOTHING""",
        (chat["SessionID"], clientID, dataFormat, content, filePath, size, cipher, IV, salt))
    new = cursor.rowcount == 1
    if new:
        db.execute(
            """UPDATE connections SET LastActivity = ?
            WHERE (SenderID = ? AND RecipientID = ?) OR (SenderID = ? AND RecipientID = ?)""",
            (int(time.time()), chat["SenderID"], chat["RecipientID"], chat["RecipientID"], chat["SenderID"]))
    db.commit()
    row = db.execute("SELECT MessageID FROM messages WHERE SessionID = ? AND ClientID = ?",
                     (chat["SessionID"], clientID)).fetchone()
    return row["MessageID"], new


def getMessage(messageID):
    return getDB().execute(MESSAGE_SELECT + " WHERE m.MessageID = ?", (messageID,)).fetchone()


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


def getStoredBytes(userID):
    """How much one person has sent."""
    return getDB().execute(
        "SELECT COALESCE(SUM(Size), 0) FROM messages JOIN sessions USING (SessionID) WHERE SenderID = ?",
        (userID,)).fetchone()[0]


# Demo

def countDemos():
    return getDB().execute(
        "SELECT COUNT(DISTINCT DemoID) FROM users WHERE ExpiresAt > ?", (time.time(),)).fetchone()[0]


def getDemoUsers(demoID):
    return getDB().execute("SELECT * FROM users WHERE DemoID = ? ORDER BY UserID", (demoID,)).fetchall()


def getDemoMessages(demoID):
    return getDB().execute(
        MESSAGE_SELECT + " JOIN users u ON u.UserID = s.SenderID WHERE u.DemoID = ? ORDER BY m.MessageID",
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
        """SELECT COUNT(CASE WHEN DemoID = ? THEN 1 END), COALESCE(SUM(CASE WHEN DemoID = ? THEN Size END), 0),
        COALESCE(SUM(Size), 0) FROM messages JOIN sessions USING (SessionID) JOIN users ON UserID = SenderID
        WHERE DemoID IS NOT NULL""", (demoID, demoID)).fetchone())


def deleteExpiredUsers():
    """Deletes expired demo users and everything linked to them. Returns their file names."""
    db, now = getDB(), time.time()
    files = [r[0] for r in db.execute(
        """SELECT m.FilePath FROM messages m JOIN sessions s ON s.SessionID = m.SessionID
        JOIN users u ON u.UserID = s.SenderID
        WHERE u.ExpiresAt <= ? AND m.FilePath IS NOT NULL""", (now,))]
    db.execute("DELETE FROM users WHERE ExpiresAt <= ?", (now,))
    db.commit()
    return files
