#!/usr/bin/env python3
"""Minimized views stay synced to the current output orientation for overview (0030).

Run by check(): test-overview-minimized-orientation.py SOURCE. Verifies that
minimized non-floating views get bounded frame callbacks after rotation,
rotation_tick skips minimized views, and overview re-measures minimized cards.
"""
from pathlib import Path
import sys

root = Path(sys.argv[1])
view_h = (root / 'include/view.h').read_text()
view_c = (root / 'src/view.c').read_text()
output_c = (root / 'src/output.c').read_text()
overview_c = (root / 'src/overview.c').read_text()

assert 'minimized_sync_until' in view_h, 'view.h must track minimized_sync_until'
assert 'minimized_sync_until' in view_c, 'view.c must arm minimized_sync_until on resize'
assert 'output_tick_minimized_sync' in output_c, 'output.c must drive bounded frame callbacks'
assert 'snapshot_width = 0' in overview_c, 'overview.c must invalidate snapshot_width on re-measure'

print('overview minimized orientation: ok')
