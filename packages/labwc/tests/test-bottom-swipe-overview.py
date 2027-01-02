#!/usr/bin/env python3
"""Compile the bottom swipe's way into the overview against stubs (0013, 0014, 0031).

Run by check(): test-bottom-swipe-overview.py SOURCE. Once claimed, a
bottom-edge swipe never cancels back to the app on release: lifting without
pausing goes to the home screen, while pausing or holding opens the overview.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

source = Path(sys.argv[1])
touch = (source / 'src/input/touch.c').read_text()
defines = '\n'.join(re.findall(r'^#define EDGE_\w+ .*$', touch, re.M))
assert 'EDGE_RECEDE' in defines and 'EDGE_FAR' in defines and 'EDGE_HOLD_REST_MS' in defines, 'EDGE_ defines'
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


fixture = '#include <assert.h>\n#include <math.h>\n#include <stdbool.h>\n#include <stddef.h>\n#include <stdint.h>\n#include "overview-math.h"\n' + defines + r'''
static struct { double height; uint32_t start_time; struct overview_velocity speed; } edge;
''' + function('edge_flicked') + '\n' + function('edge_held') + '\n' + function('edge_end_target') + '\n' + function('edge_overview_travel') + '\n' + function('edge_far_progress') + r'''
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
    /* Far drag or flick past EDGE_FAR_FAST goes home even if held. */
    assert(edge_end_target(recede + 1, false, true) == 2);
    assert(edge_end_target(1000 * EDGE_FAR_FAST, true, false) == 2);
    /* Once claimed, short releases without holding go home instead of canceling. */
    assert(edge_end_target(60, true, false) == 2);
    assert(edge_end_target(30, false, false) == 2);
    assert(edge_end_target(recede - 1, false, false) == 2);
    /* Swiping up and pausing opens the overview. */
    assert(edge_end_target(recede - 1, false, true) == 1);
    assert(edge_end_target(100, false, true) == 1);
    /* A flick is the finger still going fast as it lifts, not how it went
     * while it was down. */
    edge.start_time = 1000;
    overview_velocity_reset(&edge.speed);
    for (int i = 0; i <= 10; i++) {
        overview_velocity_add(&edge.speed, i * 20, 1000 + i * 10);  /* 2000 px/s */
    }
    assert(edge_flicked(1100));
    assert(!edge_held(1100));
    assert(edge_flicked(1180) && !edge_flicked(1181));  /* rested 80 ms: no */
    /* Resting motionless for EDGE_HOLD_REST_MS (140 ms) counts as a hold. */
    assert(!edge_held(1239));
    assert(edge_held(1240));
    /* Slowing below EDGE_HOLD_SPEED counts as a hold once swipe lasts >= EDGE_HOLD_DURATION_MS. */
    edge.start_time = 2000;
    overview_velocity_reset(&edge.speed);
    for (int i = 0; i <= 10; i++) {
        overview_velocity_add(&edge.speed, i * 10, 2000 + i * 10);  /* 1000 px/s */
    }
    for (int i = 1; i <= 6; i++) {
        overview_velocity_add(&edge.speed, 100 + i * 0.5, 2100 + i * 10);  /* 50 px/s */
    }
    assert(!edge_flicked(2160));
    assert(!edge_held(2160));  /* 160 ms < 180 ms */
    for (int i = 7; i <= 9; i++) {
        overview_velocity_add(&edge.speed, 100 + i * 0.5, 2100 + i * 10);  /* 50 px/s */
    }
    assert(edge_held(2190));   /* 190 ms >= 180 ms and 50 px/s < 120 px/s */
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
assert 'edge.start_time = point->swipe.time;' in touch
print('bottom swipe overview: ok')
