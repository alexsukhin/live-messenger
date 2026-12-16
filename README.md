# Live Messenger

A web messenger with end-to-end encryption. Messages and files are encrypted in the browser, and the server only
stores and passes on ciphertext. Each chat can switch between AES and an XOR cipher I wrote myself. I built it in 2023 for my A Level Computer Science NEA, and have since reworked its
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
side by side with the rows the server stores between them, and deletes itself after 30 minutes. Open a stored message to
see its parts, or change it and pass it on: Bob's browser refuses a changed AES message and opens a changed XOR one
without noticing. This really changes the stored row, and only works on messages in the visitor's own demo.

Settings are optional and listed in `.env.example`. Data is kept in SQLite. To use Postgres, set both `USE_POSTGRES=1`
and `DATABASE_URL`. An address alone does nothing, so one left in `.env` can't change where your data goes, and the app
prints which database it is using when it starts.

To run the tests:

```
.venv\Scripts\pip install -r requirements-dev.txt
.venv\Scripts\python -m pytest
bun test
```

The second command tests the ciphers and needs [Bun](https://bun.sh). The first uses SQLite. To run it on Postgres, set
`TEST_DATABASE_URL` to a database kept for testing. The tests never read `.env` or `DATABASE_URL`.

## How it works

| Part | Files |
| --- | --- |
| Pages and accounts | `app/routes.py`, `app/users.py` |
| JSON routes | `app/views.py` |
| Live messages (Socket.IO) | `app/socket.py` |
| Demo | `app/demo.py`, `app/static/js/demo.js`, `app/static/js/attack.js` |
| Database (SQLite or Postgres) | `app/schema.sql`, `app/queries.py`, `app/db.py`, `app/limits.py` |
| AES encryption | `app/static/js/encryption.js` |
| My XOR cipher | `app/static/js/xor.js` |
| Keys and choices kept in the browser | `app/static/js/indexeddb.js` |
| Sending, receiving and showing a chat | `app/static/js/chat.js` |
| Suggestions (tree and breadth-first search) | `app/static/js/connections.js`, `app/static/js/recommendations.js` |

1. The first time you log in, your browser makes an RSA-2048 key pair. The public key goes to the server. The private
   key is created as non-extractable and stays in IndexedDB.
2. The first message to someone creates an AES-256 key, encrypted once with your public key and once with theirs.
3. Each message or file is encrypted with AES-GCM and a new random IV. A file's name and type are encrypted with it.
4. The server checks that you own the session, stores the ciphertext and passes it to the other person.

## The XOR cipher

Every chat starts with AES. Either person can switch what they send to XOR, the cipher I wrote for the NEA. Both see
which cipher each of them is using, and each message is marked with the one it was sent with, so old messages still open
after a switch.

1. Both people type in a password they agreed on in person.
2. Each message gets a random 16-byte salt and IV. PBKDF2 turns the password and salt into a 16-byte key.
3. The message is padded to whole 16-byte blocks (PKCS#7).
4. Each block is XORed with the encrypted block before it, or the IV for the first one, and then with the key. This is
   CBC mode, with XOR where a real block cipher would go.

**It is not secure.** XOR can be undone by anyone who knows two of its three parts. The server has the IV and the
ciphertext, so the key is `first block of text XOR IV XOR first encrypted block`. Anyone who knows or guesses 16
characters in a row that fill one block, such as a usual greeting or the start of a file, gets the key and with it the
rest of that message. It also has no way to notice changes: flipping a bit of the ciphertext flips the same bit of the
text, so a message can be altered without the password and still opens. The padding gives away part of the key every time. `tests/cipher.test.js` has a test that does
this. A new salt gives each message its own key, so one broken message does not open the others. PBKDF2 also runs only
1,000 rounds, as in the original, so a short password can be guessed quickly.

AES does not have these problems: knowing the text and its ciphertext does not help to find the key, and GCM refuses a
message that was changed. That is why it is the default.

**Wrong passwords.** About 1 in 256 wrong passwords leaves padding that looks right, so padding can't be used to tell.
Each message starts with an HMAC-SHA-256 of the salt, sender and recipient, made with a second key from the same PBKDF2
output. If it doesn't match, the password is wrong. This second key stays safe even if the XOR key is worked out. The
check leaves out the text on purpose, because the original cipher had no protection against changes and the demo shows
what that means.

**The server's part.** It stores the cipher name and salt, and never gets the password or anything that gives it away
directly. The browser keeps the password as a key that scripts can't read back. The server passes on what each person
chose so the other can see it, but a browser only sends with XOR after its own user picks it.

Compared with 2023, the cipher gives the same output for the same key and IV. These things changed:

- The server used to be sent the password's SHA-256 hash, which was what the key was made from, so it could read
  everything.
- Padding is now checked when it is removed, and a wrong password gives a message and not garbled text.
- The cipher is saved with each message. It used to be taken from the session, so a switch in the middle could mislabel
  messages.
- The key was repeated using the length of the data and not of the key. This never showed, because both were 16 bytes.

## Decisions

- **AES-GCM, not AES-CBC.** CBC hides a message but does not show that it was altered. GCM refuses to decrypt it. The
  sender, recipient and kind of message are checked too.
- **One AES key per chat and page load, not per message.** It is simple and fast, but it means no forward secrecy.
- **Keys stay in one browser.** There is no backup, so a new browser cannot read old messages. A backup the server could
  open would defeat the point.
- **Every route checks the connection.** Asking for a chat that isn't yours gives the same 404 as one that doesn't exist.
- **Retries are safe.** Each message has an ID made by the browser, so sending it again never stores it twice. If the
  connection drops, messages wait on the page and go in order once it is back. They are lost if you close the page
  first, so it asks before closing.
- **SQLite by default, and plain JavaScript.** Nothing to set up and no build step.

## What it does not protect against

- **Anything sent with XOR.** See above.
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
- The XOR cipher is still here, but its password no longer reaches the server in any form.
- Passwords were plain SHA-256 and are now salted scrypt.
- AES-CBC became AES-GCM, and MySQL became SQLite.
- Routes and socket events now check who is asking, and forms are protected against CSRF.
- Changing your password logs out your other browsers.
- Encrypted files are kept in the database. They can be up to 5 MB each and 100 MB per person, or 25 MB on Postgres.
- The interface keeps the original look without Bootstrap, and now works on a phone. The demo and the tests are new.

Databases from the 2023 version can't be carried over. Ones made since the move to SQLite are upgraded when the app
starts, which also moves their files into the database. After that, older versions of the app can't open them.

## Render and Neon

`render.yaml` sets up one free web service on [Render](https://render.com), with its data in a free Postgres database on
[Neon](https://neon.com). Render's free plan deletes local files whenever it restarts, so nothing is kept there.

1. On Neon, make a project in the region nearest to you. Press Connect, turn connection pooling off, and copy the
   connection string. The app keeps its own small pool of connections, so it doesn't need Neon's. The pooled one should
   work too.
2. Push this repo to GitHub. On Render choose New, then Blueprint, and pick the repo.
3. Paste the connection string when Render asks for `DATABASE_URL`. Render makes `SECRET_KEY` itself. Keep it the same, or
   everyone is logged out.
4. If Neon isn't in Frankfurt, change `region` in `render.yaml` first to the nearest one.
5. Wait for the deploy, then open the address and try `/demo`. The tables are made on the first start.

**Sleeping.** Render stops the service after 15 quiet minutes and takes about a minute to wake it. Neon stops after 5.
Open pages say so, reconnect by themselves and send anything that was waiting. `/health` never uses the database, and
nothing checks the database on a timer, so Neon can sleep while the service is up.

**Limits.** On Postgres each person can store 25 MB, all accounts 300 MB and all demos 60 MB, which leaves room in a free
1 GB database. People see a message when a limit is reached. An expired demo can't be opened by anyone, and its rows are
deleted on the next visit to the site.

## Putting it online elsewhere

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
| `DATA_DIR` | For SQLite, a folder that survives restarts and deploys |
| `USE_POSTGRES`, `DATABASE_URL` | `1` and the address, to use Postgres instead |
| `CLIENT_IP_HEADER` | The host's own header for the visitor's address, if `X-Forwarded-For` has more than one proxy |
| `HOST`, `PORT` | Where the proxy connects. Often `0.0.0.0` and a port the host chooses |
| `ALLOW_SIGNUP` | `0` to stop new accounts. The demo and existing accounts still work |
| `THREADS` | How many connections can be open at once (200). A chat page uses one, a demo page two |

The host must provide:

- **HTTPS.** Browsers only allow encryption on secure pages.
- **WebSockets** through its proxy. Without them chats still work, but more slowly.
- **One running copy**, not several. Chat rooms and rate limits are kept in memory.
- **A disk that is kept**, unless you use Postgres. It must be a local disk, not a network share.
- **No direct way past the proxy**, or visitors could fake their address and avoid the rate limits.

`/health` replies `{"status": "ok"}` when the app is running. It does not check the database.

Each address can try to log in 10 times a minute and 60 times an hour, and sign up 20 times an hour. A demo holds up to
100 messages and 3 MB, and all demos together up to 200 visits and 100 MB (60 MB on Postgres).

## Credits

By Alexander Sukhin. The typeface is [Gabarito](https://github.com/naipefoundry/gabarito), under the SIL Open
Font License.
