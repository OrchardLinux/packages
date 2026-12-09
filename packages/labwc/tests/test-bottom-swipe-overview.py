#!/usr/bin/env python3
"""Compile the bottom swipe's way into the overview against stubs (0013, 0014).

Run by check(): test-bottom-swipe-overview.py SOURCE. The overview follows
the finger, fast or slow, and holds open; going on, the cards shrink on (0 to
1 between EDGE_RECEDE and EDGE_GONE), and letting go past EDGE_FAR is the home
screen. Only letting go can be a flick.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

source = Path(sys.argv[1])
touch = (source / 'src/input/touch.c').read_text()
defines = '\n'.join(re.findall(r'^#define EDGE_\w+ .*$', touch, re.M))
assert 'EDGE_RECEDE' in defines and 'EDGE_FAR' in defines, 'EDGE_ defines'
def function(name):
    """The source of one of touch.c's static functions."""
    match = re.search(r'static \w+\n' + name + r'\([^)]*\)\n\{', touch)
    assert match, name
    end = touch.index('{', match.start()) + 1
    depth = 1
    while depth:
        if touch[end] == '{': depth += 1
        if touch[end] == '}': depth -= 1
        end += 1
    return touch[match.start():end]


fixture = '#include <assert.h>\n#include <math.h>\n#include <stdbool.h>\n#include <stddef.h>\n#include "overview-math.h"\n' + defines + r'''
static struct { double height; struct overview_velocity speed; } edge;
''' + function('edge_end_target') + '\n' + function('edge_flicked') + '\n' + function('edge_overview_travel') + '\n' + function('edge_far_progress') + r'''
int main(void) {
    edge.height = 1000;
#define NEAR(a, b) (fabs((a) - (b)) < 1e-6)
    /* The overview's own gestures open it over 0.3 of the height (300). */
    assert(NEAR(edge_overview_travel(90), 150));
    assert(NEAR(edge_overview_travel(180), 300));  /* open at 0.18 */
    assert(edge_overview_travel(400) >= 300);      /* holds open beyond */
    assert(EDGE_OPEN < EDGE_RECEDE && EDGE_RECEDE <= EDGE_FAR && EDGE_FAR < EDGE_GONE);
    /* Past the overview the cards shrink on, 0 to 1. */
    double recede = 1000 * EDGE_RECEDE, gone = 1000 * EDGE_GONE;
    assert(edge_far_progress(recede - 10) == 0);
    assert(NEAR(edge_far_progress((recede + gone) / 2), 0.5));
    assert(edge_far_progress(gone + 10) == 1);
    /* Where it ends decides: once the cards shrink on (EDGE_FAR) the home
     * screen, a flick from EDGE_FAR_FAST; below, the overview; a fast drag
     * that hardly went is nothing. */
    assert(edge_end_target(recede + 1, false) == 2 && edge_end_target(1000 * EDGE_FAR_FAST, true) == 2);
    assert(edge_end_target(recede - 1, false) == 1 && edge_end_target(250, true) == 1);
    assert(edge_end_target(100, true) == 1);
    assert(edge_end_target(60, true) == 0);
    assert(edge_end_target(30, false) == 1);   /* slow: the overview settles it */
    /* A flick is the finger still going fast as it lifts, not how it went
     * while it was down. */
    overview_velocity_reset(&edge.speed);
    for (int i = 0; i <= 10; i++) {
        overview_velocity_add(&edge.speed, i * 20, 1000 + i * 10);  /* 2000 px/s */
    }
    assert(edge_flicked(1100));
    assert(edge_flicked(1180) && !edge_flicked(1181));  /* rested 80 ms: no */
    for (int i = 1; i <= 6; i++) {
        overview_velocity_add(&edge.speed, 200 + i * 2, 1100 + i * 10);  /* 200 px/s */
    }
    assert(!edge_flicked(1160));                   /* fast, then slowed down */
    return 0;
}
'''
with tempfile.TemporaryDirectory() as work:
    c = Path(work) / 'edge.c'
    c.write_text(fixture)
    binary = Path(work) / 'edge'
    subprocess.run(['cc', '-Wall', '-Werror', '-I', str(source / 'include'), '-o', str(binary), str(c), '-lm'],
                   check=True)
    subprocess.run([str(binary)], check=True)
config = (source / 'src/config/rcxml.c').read_text()
assert '"bottomSwipeOverview"' in config and '"bottomSwipeFarCommand"' not in config
print('bottom swipe overview: ok')
