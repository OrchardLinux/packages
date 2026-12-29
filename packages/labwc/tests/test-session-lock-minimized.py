#!/usr/bin/env python3
"""Unlocking a session lock must not unminimize a minimized view (0027).

Run by check(): test-session-lock-minimized.py SOURCE. Returning to the home
screen minimizes open views; locking from the home screen and unlocking must
not restore focus to a minimized view and pop it back over the home screen.
"""
from pathlib import Path
import sys

session_lock = (Path(sys.argv[1]) / 'src/session-lock.c').read_text()

unlock_start = session_lock.index('\nhandle_lock_unlock(')
unlock_body = session_lock[unlock_start:session_lock.index('\n}\n', unlock_start)]
assert '!manager->last_active_view->minimized' in unlock_body, \
    'handle_lock_unlock must skip minimized last_active_view'

lock_start = session_lock.index('\nhandle_new_session_lock(')
lock_body = session_lock[lock_start:session_lock.index('\n}\n', lock_start)]
assert '!server.active_view->minimized' in lock_body, \
    'handle_new_session_lock must not save a minimized active_view'

print('session lock minimized view: ok')
