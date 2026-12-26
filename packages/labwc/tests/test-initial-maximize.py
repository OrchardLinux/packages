#!/usr/bin/env python3
"""Initial maximize window-rule evaluation at xdg initial commit (0028).

Run by check(): test-initial-maximize.py SOURCE. Verifies that
ON_FIRST_MAP Maximize/UnMaximize window rules without title filters are
pre-evaluated before the first xdg_toplevel configure, skipping child dialogs.
"""
from pathlib import Path
import sys

source = Path(sys.argv[1])
action_c = (source / 'src/action.c').read_text()
rules_c = (source / 'src/window-rules.c').read_text()
xdg_c = (source / 'src/xdg.c').read_text()

assert 'actions_initial_maximize(' in action_c
assert 'ACTION_TYPE_MAXIMIZE' in action_c and 'ACTION_TYPE_UNMAXIMIZE' in action_c

start = rules_c.index('\nwindow_rules_get_initial_maximize(')
rules_body = rules_c[start:rules_c.index('\n}\n', start)]
assert 'LAB_WINDOW_RULE_EVENT_ON_FIRST_MAP' in rules_body
assert 'if (rule->title)' in rules_body
assert 'actions_initial_maximize(&rule->actions, axis)' in rules_body

assert 'window_rules_get_initial_maximize(view)' in xdg_c
assert '!toplevel->requested.fullscreen && !toplevel->parent' in xdg_c
print('initial maximize: ok')
