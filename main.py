import os

from app import createApp
from app.socket import socketio

app = createApp()

if __name__ == "__main__":
    host, port = os.getenv("HOST") or "127.0.0.1", int(os.getenv("PORT") or 5101)
    print(f"Live Messenger is running at http://{host}:{port}", flush=True)
    # Werkzeug's server is fine on your own machine. See "Putting it online" in the README.
    socketio.run(app, host=host, port=port, allow_unsafe_werkzeug=True)
