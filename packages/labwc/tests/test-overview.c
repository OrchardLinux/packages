/* SPDX-License-Identifier: GPL-2.0-only */
#include <assert.h>
#include <stdio.h>
#include "overview-math.h"

static struct overview_grid
grid(int count, double width, double height)
{
    /* Maximised windows have the shape of the free area; gap 24, label 44. */
    return overview_grid(count, width, height, width / height, 24, 44);
}

int main(void)
{
    /* iPad landscape below the bar: 3 in 2 + 1, 8 in 3 + 3 + 2, 15 in 5 x 3 */
    struct overview_grid g = grid(3, 1024, 730);
    assert(g.cols == 2 && g.rows == 2);
    assert(overview_grid_row_length(&g, 3, 0) == 2 && overview_grid_row_length(&g, 3, 1) == 1);
    g = grid(8, 1024, 730);
    assert(g.cols == 3 && g.rows == 3 && overview_grid_row_length(&g, 8, 2) == 2);
    g = grid(15, 1024, 730);
    assert(g.cols == 5 && g.rows == 3);
    /* iPad portrait: 8 in 3 + 3 + 2 as well */
    g = grid(8, 768, 986);
    assert(g.cols == 3 && g.rows == 3);
    /* One window is not blown up to the whole screen. */
    g = grid(1, 1024, 730);
    assert(g.cols == 1 && g.pic_width <= 1024 * 0.6 + 1 && g.pic_height <= 730 * 0.6 + 1);
    /* Past 20 the cards stop shrinking and rows are added to scroll through. */
    struct overview_grid twenty = grid(20, 1024, 730), more = grid(27, 1024, 730);
    assert(more.cols == twenty.cols && more.pic_width == twenty.pic_width);
    assert(more.rows == (27 + more.cols - 1) / more.cols && more.rows > twenty.rows);
    /* No windows: an empty overview, nothing to place. */
    g = grid(0, 1024, 730);
    assert(g.cols == 0 && g.rows == 0 && g.pic_width == 0 && g.pic_height == 0);
    assert(overview_grid_row_length(&g, 0, 0) == 0);

    /* Four fingers: up or down together, not sideways, not a pinch. */
    assert(overview_swipe_decide(2, -10, 1) == OVERVIEW_SWIPE_WAIT);
    assert(overview_swipe_decide(3, -20, 2) == OVERVIEW_SWIPE_UP);
    assert(overview_swipe_decide(-4, 22, 2) == OVERVIEW_SWIPE_DOWN);
    assert(overview_swipe_decide(18, -20, 0) == OVERVIEW_SWIPE_WAIT); /* diagonal: not yet */
    assert(overview_swipe_decide(45, -5, 0) == OVERVIEW_SWIPE_REJECT);
    assert(overview_swipe_decide(0, -20, -50) == OVERVIEW_SWIPE_REJECT);

    /* Letting go: a flick decides, otherwise the nearer end. */
    assert(overview_swipe_settle(0.2, 2.0) == 1);
    assert(overview_swipe_settle(0.8, -2.0) == 0);
    assert(overview_swipe_settle(0.6, 0.1) == 1);
    assert(overview_swipe_settle(0.4, 0.0) == 0);

    /* A finger's speed: its last 50 ms, from the samples as they are. */
    struct overview_velocity v;
    overview_velocity_reset(&v);
    assert(overview_velocity_get(&v) == 0);
    overview_velocity_add(&v, 500, 1000);
    assert(overview_velocity_get(&v) == 0);               /* one sample: none */
    /* A flick of two events reads its whole speed: 40 px in 16 ms up. */
    overview_velocity_add(&v, 480, 1008);
    overview_velocity_add(&v, 460, 1016);
    assert(overview_velocity_get(&v) == -2500);
    assert(overview_velocity_last_time(&v) == 1016);
    /* Slow at first, fast at the end: only the last 50 ms count. */
    overview_velocity_reset(&v);
    for (int i = 0; i <= 20; i++) {
        overview_velocity_add(&v, 500 - i, 1000 + i * 10);  /* 100 px/s */
    }
    for (int i = 1; i <= 5; i++) {
        overview_velocity_add(&v, 480 - i * 10, 1200 + i * 10); /* 1000 px/s */
    }
    assert(overview_velocity_get(&v) == -1000);
    /* A pause before the last event: the step across it. */
    overview_velocity_reset(&v);
    overview_velocity_add(&v, 500, 1000);
    overview_velocity_add(&v, 490, 1100);
    assert(overview_velocity_get(&v) == -100);
    /* Two events at the same moment: still a speed. */
    overview_velocity_add(&v, 480, 1100);
    assert(overview_velocity_get(&v) == -200);

    /* A lifted card let go: a flick closes it, as does a quarter up. */
    assert(overview_lift_closes(9, 400, 301));           /* flick, 9 px */
    assert(!overview_lift_closes(8, 400, 1000));         /* hardly left its place */
    assert(!overview_lift_closes(50, 400, 299));         /* too slow, too low */
    assert(overview_lift_closes(101, 400, 0));           /* past a quarter */
    assert(!overview_lift_closes(100, 400, -500));       /* coming back down */

    /* Choosing a window: only one off the screen, or nearly, comes back. */
    struct overview_rect area = {0, 38, 1024, 730}, win = {200, 200, 600, 400};
    assert(overview_rect_reachable(win, area));                  /* fully on: stays */
    win.x = 1024 - 300;
    assert(overview_rect_reachable(win, area));                  /* half off: stays */
    win.x = 2000;
    assert(!overview_rect_reachable(win, area));                 /* fully off: moves */
    win.x = 1024 - 30;
    assert(!overview_rect_reachable(win, area));                 /* 30 px sliver: moves */
    win.x = 1024 - 48;
    assert(overview_rect_reachable(win, area));                  /* a strip to grab: stays */
    win = (struct overview_rect){200, 768 - 30, 600, 400};
    assert(!overview_rect_reachable(win, area));                 /* sliver at the bottom */
    win = (struct overview_rect){200, 38 - 400 + 30, 600, 400};
    assert(!overview_rect_reachable(win, area));                 /* sliver under the bar */
    win = (struct overview_rect){10, 50, 20, 20};
    assert(overview_rect_reachable(win, area));                  /* tiny but wholly visible */
    /* Back inside the area: the least move, size kept where it fits. */
    win = (struct overview_rect){1024 - 30, 200, 600, 400};
    struct overview_rect in = overview_rect_bring_inside(win, area);
    assert(in.x == 1024 - 600 && in.y == 200 && in.width == 600 && in.height == 400);
    win = (struct overview_rect){-5000, -5000, 600, 400};
    in = overview_rect_bring_inside(win, area);
    assert(in.x == 0 && in.y == 38 && in.width == 600 && in.height == 400);
    win = (struct overview_rect){3000, 900, 1400, 900};
    in = overview_rect_bring_inside(win, area);
    assert(in.x == 0 && in.y == 38 && in.width == 1024 && in.height == 730);
    puts("overview math: ok");
    return 0;
}
