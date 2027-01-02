#!/usr/bin/env python3
"""Per-workspace tiling, scrolling, and windowed layout modes (0031).

Run by check(): test-per-workspace-layout.py SOURCE. Verifies layout hooks,
action parsing without breaking ToggleSnapToRegion, portrait/landscape tiling,
two-finger scrolling gesture hooks, and mode string parsing.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

source = Path(sys.argv[1])

layout_h = (source / 'include/omarchy_layout.h').read_text()
layout_c = (source / 'src/omarchy_layout.c').read_text()
action_c = (source / 'src/action.c').read_text()
touch_c = (source / 'src/input/touch.c').read_text()
interactive_c = (source / 'src/interactive.c').read_text()
seat_c = (source / 'src/seat.c').read_text()
server_c = (source / 'src/server.c').read_text()
xdg_c = (source / 'src/xdg.c').read_text()
meson = (source / 'src/meson.build').read_text()

assert "'omarchy_layout.c'" in meson
assert 'OMARCHY_WS_TILING' in layout_h
assert 'OMARCHY_WS_SCROLLING' in layout_h
assert 'OMARCHY_WS_WINDOWED' in layout_h

# Verify ToggleSnapToRegion still falls through to SnapToRegion.
assert (
    '\tcase ACTION_TYPE_TOGGLE_SNAP_TO_REGION:\n'
    '\tcase ACTION_TYPE_SNAP_TO_REGION:\n'
) in action_c
assert 'ACTION_TYPE_CYCLE_OMARCHY_LAYOUT' in action_c
assert 'ACTION_TYPE_SET_OMARCHY_LAYOUT' in action_c
assert 'ACTION_TYPE_SCROLL_WORKSPACE_LEFT' in action_c
assert 'ACTION_TYPE_SCROLL_WORKSPACE_RIGHT' in action_c

# Verify compositor lifecycle, focus, commit, drag-reorder, and gesture hooks.
assert 'omarchy_layout_pre_theme_init();' in server_c
assert 'omarchy_layout_finish();' in server_c
assert 'omarchy_layout_on_view_focus(view);' in seat_c
assert 'omarchy_layout_on_view_commit(view);' in xdg_c
assert 'view->omarchy_order = view->creation_id;' in xdg_c
assert 'omarchy_layout_on_interactive_finish(view);' in interactive_c
assert 'two_scroll_motion(' in touch_c
assert 'omarchy_layout_scroll_step(' in touch_c

# Verify portrait tiling and fixed-size dialog filtering in omarchy_layout.c.
assert 'bool portrait = u.height > u.width;' in layout_c
assert 'st->min_width == st->max_width' in layout_c

# Compile and run omarchy_mode_to_str and omarchy_mode_parse directly from source.
def extract_func(text, name):
    m = re.search(r'(?:const char \*|bool)\n' + name + r'\([^)]*\)\n\{', text)
    assert m, name
    end = text.index('{', m.start()) + 1
    depth = 1
    while depth:
        if text[end] == '{':
            depth += 1
        elif text[end] == '}':
            depth -= 1
        end += 1
    return text[m.start():end]

fixture = (
    '#include <assert.h>\n'
    '#include <ctype.h>\n'
    '#include <stdbool.h>\n'
    '#include <stddef.h>\n'
    '#include <string.h>\n'
    '#include <strings.h>\n'
    'enum omarchy_ws_mode { OMARCHY_WS_TILING = 0, OMARCHY_WS_SCROLLING = 1, OMARCHY_WS_WINDOWED = 2 };\n'
    + extract_func(layout_c, 'omarchy_mode_to_str') + '\n'
    + extract_func(layout_c, 'omarchy_mode_parse') + '\n'
    + r'''
int main(void) {
    enum omarchy_ws_mode mode;
    assert(strcmp(omarchy_mode_to_str(OMARCHY_WS_TILING), "tiling") == 0);
    assert(strcmp(omarchy_mode_to_str(OMARCHY_WS_SCROLLING), "scrolling") == 0);
    assert(strcmp(omarchy_mode_to_str(OMARCHY_WS_WINDOWED), "windowed") == 0);
    assert(omarchy_mode_parse("tiling", &mode) && mode == OMARCHY_WS_TILING);
    assert(omarchy_mode_parse("SCROLLING", &mode) && mode == OMARCHY_WS_SCROLLING);
    assert(omarchy_mode_parse("windowed", &mode) && mode == OMARCHY_WS_WINDOWED);
    assert(!omarchy_mode_parse("invalid", &mode));
    assert(!omarchy_mode_parse(NULL, &mode));
    return 0;
}
'''
)

with tempfile.TemporaryDirectory() as work:
    c = Path(work) / 'modes.c'
    c.write_text(fixture)
    binary = Path(work) / 'modes'
    subprocess.run(['cc', '-Wall', '-Werror', '-o', str(binary), str(c)], check=True)
    subprocess.run([str(binary)], check=True)

print('per-workspace layout modes: ok')
