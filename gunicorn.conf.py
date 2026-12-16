"""Production server for Linux. Start it with: gunicorn main:app"""
import os

from dotenv import load_dotenv

load_dotenv()

bind = f"{os.getenv('HOST') or '127.0.0.1'}:{os.getenv('PORT') or 5101}"

# One process only. Chat rooms and rate limits are kept in its memory.
workers = 1
worker_class = "gthread"
# Each open chat page holds one thread, and each demo page holds two.
threads = int(os.getenv("THREADS") or 200)
graceful_timeout = 5
