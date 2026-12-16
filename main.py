import os

from app import createApp
from app.socket import socketio

app = createApp()

if __name__ == "__main__":
    host, port = os.getenv("HOST") or "127.0.0.1", int(os.getenv("PORT") or 5101)
    print(f"Live Messenger is running at http://{host}:{port}", flush=True)
    # This server is for your own machine. Online, use gunicorn.conf.py instead.
    socketio.run(app, host=host, port=port, allow_unsafe_werkzeug=True)
