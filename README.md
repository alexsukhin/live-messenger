# Live Messenger

A web messenger with end-to-end encryption. Messages and files are encrypted in the browser, and the server only
stores and passes on ciphertext. I built it in 2023 for my A Level Computer Science NEA, and have since reworked its
security and interface.

[Watch the original demo video](https://www.youtube.com/watch?v=veE5JJDMINc) or
[read the NEA write-up](https://docs.google.com/document/d/1JwZWgNTPHxD1kzsmO1MAc2wr47BnGrvV4W-An7VltHU/edit?usp=sharing).
Both describe the 2023 version.

![A chat between two people, with the list of chats on the left](docs/chat.png)

The demo, with a message turning into ciphertext as it crosses the server:

![Alice and Bob side by side, with the rows the server stores between them](docs/demo.png)

<img src="docs/chat-phone.png" width="260" alt="The same chat on a phone"> <img src="docs/login-phone.png" width="260" alt="The login page on a phone">

## Run it

Needs Python 3.12. On Windows:

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

Open http://localhost:5101. The database is created on the first run. `/demo` needs no account: it puts Alice and Bob
side by side with the rows the server stores between them, and deletes itself after 30 minutes.

Settings are optional and listed in `.env.example`. To run the tests:

```
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
```

## How it works

| Part | Files |
| --- | --- |
| Pages and accounts | `app/routes.py`, `app/users.py` |
| JSON routes | `app/views.py` |
| Live messages (Socket.IO) | `app/socket.py` |
| Demo | `app/demo.py` |
| Database (SQLite) | `app/schema.sql`, `app/queries.py`, `app/db.py` |
| Encryption and key storage | `app/static/js/encryption.js`, `app/static/js/indexeddb.js` |
| Sending, receiving and showing a chat | `app/static/js/chat.js` |
| Suggestions (tree and breadth-first search) | `app/static/js/connections.js`, `app/static/js/recommendations.js` |

1. The first time you log in, your browser makes an RSA-2048 key pair. The public key goes to the server. The private
   key is created as non-extractable and stays in IndexedDB.
2. The first message to someone creates an AES-256 key, encrypted once with your public key and once with theirs.
3. Each message or file is encrypted with AES-GCM and a new random IV. A file's name and type are encrypted with it.
4. The server checks that you own the session, stores the ciphertext and passes it to the other person.

## Decisions

- **AES-GCM, not CBC.** CBC hides a message but does not show that it was altered. GCM refuses to decrypt it. The
  sender, recipient and kind of message are checked too.
- **One AES key per chat and page load, not per message.** It is simple and fast, but it means no forward secrecy.
- **Keys stay in one browser.** There is no backup, so a new browser cannot read old messages. A backup the server could
  open would defeat the point.
- **Every route checks the connection.** Asking for a chat that isn't yours gives the same 404 as one that doesn't exist.
- **Retries are safe.** Each message has an ID made by the browser, so sending it again never stores it twice.
- **SQLite and plain JavaScript.** Nothing to set up and no build step.

## What it does not protect against

- **The server itself.** It hands out the public keys and the JavaScript, so a dishonest server could swap either.
  Comparing the code at the top of a chat reveals a swapped key, but not changed JavaScript.
- **Forged messages.** Messages are not signed. Anyone with your public key and control of the server could make one
  that appears to come from a contact.
- **Stolen keys.** There is no forward secrecy, so someone who gets into your browser can read all the messages it can.
- **Metadata.** The server sees who talks to whom, when, and how long each message is.
- **Unwanted contact.** Anyone who knows your username can add you, and your contacts can see who your other contacts are.

This is a student project that has not been audited, so don't
use it for anything that matters.

## What changed since the NEA

- The 2023 version sent a copy of each private key to the server, so the server could have read everything. The route
  and the column are gone.
- It had its own XOR cipher as a second option. That was good practice for writing a cipher but not secure, so it has
  been removed. It is still in the git history.
- Passwords were plain SHA-256 and are now salted scrypt.
- AES-CBC became AES-GCM, and MySQL became SQLite.
- Routes and socket events now check who is asking, and forms are protected against CSRF.
- Changing your password logs out your other browsers.
- Files have random names outside the web root. They can be up to 5 MB each and 100 MB per person.
- The interface keeps the original look without Bootstrap, and now works on a phone. The demo and the tests are new.

Databases from the 2023 version can't be carried over.

## Putting it online

On Linux, with the packages from `requirements.txt` installed:

```
gunicorn main:app
```

This reads `gunicorn.conf.py`, which runs one process with many threads. Set these as environment variables, or in a
`.env` file:

| Setting | Online |
| --- | --- |
| `SECRET_KEY` | At least 32 random characters. `.env.example` has a command that makes one. |
| `SECURE_COOKIES` | `1` |
| `TRUST_PROXY` | `1`, if one proxy sits in front and sets `X-Forwarded-For`, `-Proto` and `-Host` |
| `DATA_DIR` | A folder that survives restarts and deploys |
| `HOST`, `PORT` | Where the proxy connects. Often `0.0.0.0` and a port the host chooses |
| `ALLOW_SIGNUP` | `0` to stop new accounts. The demo and existing accounts still work |
| `THREADS` | How many connections can be open at once (200). A chat page uses one, a demo page two |

The host must provide:

- **HTTPS.** Browsers only allow encryption on secure pages.
- **WebSockets** through its proxy. Without them chats still work, but more slowly.
- **One running copy**, not several. Chat rooms and rate limits are kept in memory.
- **A disk that is kept**, for the SQLite database and encrypted files. It must be a local disk, not a network share.
- **No direct way past the proxy**, or visitors could fake their address and avoid the rate limits.

`/health` replies `{"status": "ok"}` when the app and database are working.

Each address can try to log in 10 times a minute and 60 times an hour, and sign up 20 times an hour. A demo holds up to
100 messages and 3 MB, and all demos together up to 200 visits and 100 MB.

## Credits

By Alexander Sukhin. The typeface is [Gabarito](https://github.com/naipefoundry/gabarito), under the SIL Open
Font License.
