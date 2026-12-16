# Live Messenger

An end-to-end encrypted web messenger. Messages are scrambled in your browser, so the server can't read what it stores.

**[Try the demo](https://live-messenger.onrender.com/demo)**, no account needed. It can take a minute to wake up.

![Alice and Bob side by side, with the rows the server stores between them](docs/demo.png)

- Live chat, pictures and files, on a computer or phone.
- Switch any chat between AES and an XOR cipher I wrote myself.
- Play the attacker in the demo: change a message on the server. AES refuses it, but XOR lets it through.

XOR is there to show how ciphers work. It is not secure, because anyone who guesses part of a message can work out the key. The app is a student project and has not been audited, so don't use it for anything that matters.

## Run it

You need Python 3.12. On Windows:

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python main.py
```

Then open http://localhost:5101.

Built with Python, Flask, Socket.IO and JavaScript. [How it works, security limits and hosting](docs/details.md).

Made by Alexander Sukhin in 2023 for A Level Computer Science, and reworked since. See the [original video](https://www.youtube.com/watch?v=veE5JJDMINc) and [write-up](https://docs.google.com/document/d/1JwZWgNTPHxD1kzsmO1MAc2wr47BnGrvV4W-An7VltHU/edit?usp=sharing).
