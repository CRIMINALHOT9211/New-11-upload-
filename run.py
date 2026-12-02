#!/usr/bin/env python3
"""Compatibility hosting entry point for PRIME GHOST UPLOADER."""
import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
os.chdir(ROOT)
os.environ.setdefault("PYTHONUNBUFFERED", "1")
BOT_ENTRY = os.path.join(ROOT, "modules", "main.py")

print("[PRIME GHOST UPLOADER] Starting Telegram bot...", flush=True)
os.execv(sys.executable, [sys.executable, BOT_ENTRY])
