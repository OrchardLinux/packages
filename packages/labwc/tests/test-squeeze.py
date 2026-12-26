#!/usr/bin/env python3
"""Run the hidden apps' squeeze (0028) with a made-up clock, windows and cgroups.

Run by check(): test-squeeze.py SOURCE. The real src/squeeze.c, compiled into a
fixture that stands in for the scene, the event loop, the thread and the files
it reads. What the kernel reclaims, and what that does to an app, needs a device.
"""
from pathlib import Path
import subprocess
import sys
import tempfile

source = Path(sys.argv[1]).resolve()
fixture = r'''
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <pixman.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>

#define MIB (1ull << 20)
enum { FRONT, APP, WINDOW2, NR_VIEWS };

static uint64_t clock_msec, timer_at;
static int nr_jobs;
static void *(*job)(void *);
static unsigned long long size[NR_VIEWS]; /* data of the app at pid 100 + i */
static int writes[NR_VIEWS];
static bool refuse, plentiful, foreign;
static void (*during_pause)(void);

static int fake_open(const char *path, int flags);
static ssize_t fake_read(int fd, void *buf, size_t len);
static ssize_t fake_write(int fd, const void *buf, size_t len);
static int fake_close(int fd) { return 0; }
static int fake_clock_gettime(clockid_t id, struct timespec *now)
{
    *now = (struct timespec){ clock_msec / 1000, clock_msec % 1000 * 1000000 };
    return 0;
}
static int fake_nanosleep(const struct timespec *t, struct timespec *left)
{
    clock_msec += t->tv_sec * 1000 + t->tv_nsec / 1000000;
    if (during_pause) during_pause();
    return 0;
}
static int fake_pthread_create(pthread_t *thread, const pthread_attr_t *attr,
    void *(*start)(void *), void *data)
{
    job = start;
    return 0;
}
static int fake_pthread_detach(pthread_t thread) { return 0; }
static int fake_setpriority(int which, id_t who, int prio) { return 0; }
#define open fake_open
#define read fake_read
#define write fake_write
#define close fake_close
#define clock_gettime fake_clock_gettime
#define nanosleep fake_nanosleep
#define pthread_create fake_pthread_create
#define pthread_detach fake_pthread_detach
#define setpriority fake_setpriority
#include "SQUEEZE_C"
#undef open
#undef read
#undef write
#undef close

struct server server;
static struct session_lock_manager lock;
static struct wlr_scene_tree trees[NR_VIEWS];
static struct wlr_surface surfaces[NR_VIEWS];
static struct wlr_scene_output *const on_output = (void *)1;
static struct view views[NR_VIEWS], *roots[NR_VIEWS];
static bool drawn[NR_VIEWS];

static pid_t get_pid(struct view *view)
{
    int i = view - views;
    return 100 + (i == WINDOW2 ? APP : i);
}
static const struct view_impl impl = { .get_pid = get_pid };

struct view *view_get_root(struct view *view) { return roots[view - views]; }

void wlr_scene_node_for_each_buffer(struct wlr_scene_node *node,
    wlr_scene_buffer_iterator_func_t found, void *data)
{
    for (int i = 0; i < NR_VIEWS; i++) {
        struct wlr_scene_buffer buffer = {
            .primary_output = drawn[i] ? on_output : NULL };
        if (node == &trees[i].node) found(&buffer, 0, 0, data);
    }
}
void wlr_surface_for_each_surface(struct wlr_surface *surface,
    wlr_surface_iterator_func_t found, void *data)
{
    found(surface, 0, 0, data);
}
void _wlr_log(enum wlr_log_importance verbosity, const char *format, ...) {}
struct wl_event_source *wl_event_loop_add_timer(struct wl_event_loop *loop,
    wl_event_loop_timer_func_t func, void *data)
{
    assert(func == handle_timer);
    return (void *)1;
}
int wl_event_source_timer_update(struct wl_event_source *source, int msec)
{
    assert(msec > 0);
    timer_at = clock_msec + msec;
    return 0;
}

/* Files: 1 is meminfo, 10 + i, 20 + i and 30 + i are app i's. */
static int fake_open(const char *path, int flags)
{
    int pid;
    if (!strcmp(path, "/proc/meminfo")) return 1;
    if (sscanf(path, "/proc/%d/cgroup", &pid) == 1) return 10 + pid - 100;
    int i = -1;
    char file[32];
    assert(sscanf(path, "/sys/fs/cgroup/user.slice/app.slice/app-%d.scope/%31s",
        &i, file) == 2);
    if (!strcmp(file, "memory.stat")) return 20 + i;
    assert(!strcmp(file, "memory.reclaim"));
    return 30 + i;
}
static ssize_t fake_read(int fd, void *buf, size_t len)
{
    if (fd == 1) {
        return snprintf(buf, len, "MemTotal: 1000000 kB\nMemFree: 9 kB\n"
            "MemAvailable: %d kB\n", plentiful ? 500000 : 300000);
    } else if (fd < 20) {
        return snprintf(buf, len, foreign ? "0::/user.slice/session.slice/x.scope\n"
            : "0::/user.slice/app.slice/app-%d.scope/inner\n", fd - 10);
    }
    /* Files and pinned GPU buffers, which cannot go, are most of it. */
    return snprintf(buf, len, "anon 7\nfile 900000000\nshmem 500000000\n"
        "inactive_anon %llu\nactive_anon %llu\ninactive_file 400000000\n"
        "unevictable 500000000\n", size[fd - 20] / 4 * 3, size[fd - 20] / 4);
}
static ssize_t fake_write(int fd, const void *buf, size_t len)
{
    assert(fd >= 30 && atoll(buf) == 8 * MIB);
    /* The app's data alone: its code is slow to read back. */
    assert(strstr(buf, " swappiness=max"));
    writes[fd - 30]++;
    if (refuse) return -1;
    size[fd - 30] -= 8 * MIB;
    return len;
}

/* A new session: the front app covers the screen, the other is minimized. */
static void reset(void)
{
    wl_list_init(&server.views);
    server.session_lock_manager = &lock;
    server.input_mode = LAB_INPUT_STATE_PASSTHROUGH;
    lock.locked = refuse = plentiful = foreign = false;
    during_pause = NULL;
    timer = NULL;
    armed_for = timer_at = 0;
    delay_msec = -1;
    nr_jobs = 0;
    clock_msec += 1000000;
    for (int i = NR_VIEWS - 1; i >= 0; i--) {
        views[i] = (struct view){ .impl = &impl, .mapped = i != WINDOW2,
            .surface = &surfaces[i], .scene_tree = &trees[i],
            .output = (void *)&trees, .current = { 0, 0, 100, 100 } };
        roots[i] = &views[i];
        drawn[i] = i == FRONT;
        trees[i].node.enabled = drawn[i];
        size[i] = 200 * MIB;
        writes[i] = 0;
        pixman_region32_fini(&surfaces[i].opaque_region);
        pixman_region32_init_rect(&surfaces[i].opaque_region, 0, 0, 100, 100);
        wl_list_insert(&server.views, &views[i].link);
    }
}

/* Frames are drawn only when something changes: here, one at the start. */
static void run(int seconds)
{
    uint64_t end = clock_msec + seconds * 1000;
    squeeze_hidden_apps_later();
    while (timer_at && timer_at <= end) {
        if (timer_at > clock_msec) clock_msec = timer_at;
        timer_at = 0;
        handle_timer(NULL);
        if (job) {
            void *(*start)(void *) = job;
            job = NULL;
            nr_jobs++;
            start(NULL);
        }
    }
    if (clock_msec < end) clock_msec = end;
}

static void app_returns(void)
{
    if (writes[APP] == 5) {
        drawn[APP] = true;
        squeeze_hidden_apps_later();
    }
}
static void overview_opens(void)
{
    if (writes[APP] == 5) {
        server.input_mode = LAB_INPUT_STATE_OVERVIEW;
        squeeze_hidden_apps_later();
    }
}

int main(void)
{
    /* Hidden: left alone for 10 s, then 70% goes; the front app keeps all. */
    reset();
    run(9);
    assert(nr_jobs == 0);
    run(11);
    assert(nr_jobs == 1 && writes[APP] == 17 && size[APP] == 64 * MIB);
    assert(writes[FRONT] == 0);
    /* It stayed small: nothing more to do. */
    run(3 * 3600);
    assert(nr_jobs == 1);

    /* Next to no data left to take: nothing is asked for. */
    reset();
    size[APP] = 9 * MIB;
    run(3 * 3600);
    assert(writes[APP] == 0);

    /* Grown back each time: again after a minute, 7 times in all, and then
     * no timer is left to wake an idle screen. */
    reset();
    run(20);
    size[APP] = 200 * MIB;
    run(30);
    assert(nr_jobs == 1);
    run(40);
    assert(nr_jobs == 2);
    for (int i = 0; i < 200; i++) {
        size[APP] = 200 * MIB;
        run(60);
    }
    assert(nr_jobs == 7);
    timer_at = 0;
    armed_for = 0;
    handle_timer(NULL);
    assert(!timer_at);

    /* Drawn again and hidden again: it starts over. */
    drawn[APP] = true;
    run(20);
    drawn[APP] = false;
    size[APP] = 200 * MIB;
    run(20);
    assert(nr_jobs == 8);

    /* Coming back, or the overview, stops it at once. */
    reset();
    during_pause = app_returns;
    run(20);
    assert(nr_jobs == 1 && writes[APP] == 5);
    reset();
    during_pause = overview_opens;
    run(20);
    assert(nr_jobs == 1 && writes[APP] == 5);

    /* Behind another app's maximized window it is hidden too... */
    reset();
    drawn[APP] = true;
    run(30);
    assert(nr_jobs == 0);
    views[FRONT].maximized = VIEW_AXIS_BOTH;
    trees[FRONT].node.enabled = true;
    run(30);
    assert(nr_jobs == 1 && writes[FRONT] == 0);
    /* ...but not behind one that is see-through, or its own dialog. */
    reset();
    drawn[APP] = true;
    views[FRONT].maximized = VIEW_AXIS_BOTH;
    pixman_region32_clear(&surfaces[FRONT].opaque_region);
    run(30);
    assert(nr_jobs == 0);
    reset();
    drawn[APP] = true;
    views[FRONT].maximized = VIEW_AXIS_BOTH;
    roots[FRONT] = &views[APP];
    run(30);
    assert(nr_jobs == 0);

    /* An app with another window still drawn is in use. */
    reset();
    views[WINDOW2].mapped = drawn[WINDOW2] = true;
    run(60);
    assert(nr_jobs == 0);

    /* Not while locked or in the overview, with memory to spare, for
     * something that is not an app of its own, or turned off. */
    reset();
    lock.locked = true;
    run(60);
    assert(nr_jobs == 0);
    reset();
    server.input_mode = LAB_INPUT_STATE_OVERVIEW;
    run(60);
    assert(nr_jobs == 0);
    reset();
    plentiful = true;
    run(60);
    assert(nr_jobs == 0);
    reset();
    foreign = true;
    run(60);
    assert(nr_jobs == 0);
    reset();
    setenv("LABWC_SQUEEZE_HIDDEN_MS", "0", 1);
    run(60);
    assert(nr_jobs == 0 && !timer_at);
    unsetenv("LABWC_SQUEEZE_HIDDEN_MS");

    /* The kernel finds nothing to take: three tries, not a loop. */
    reset();
    refuse = true;
    run(20);
    assert(nr_jobs == 1 && writes[APP] == 3);
    puts("squeeze: hidden, covered, again, back, overview, lock, in use, plenty, off and refused OK");
}
'''.replace('SQUEEZE_C', str(source / 'src/squeeze.c'))
with tempfile.TemporaryDirectory(prefix='squeeze-') as tmp:
    root = Path(tmp)
    (root / 'test.c').write_text(fixture)
    (root / 'config.h').write_text('#define HAVE_XWAYLAND 0\n#define HAVE_NLS 0\n#define HAVE_LIBSFDO 0\n')
    flags = subprocess.check_output(
        ['pkg-config', '--cflags', '--libs', 'wlroots-0.20', 'wayland-server', 'pixman-1', 'xkbcommon'], text=True).split()
    subprocess.run(['cc', '-DWLR_USE_UNSTABLE', '-Wall', '-Werror', '-I' + str(root), '-I' + str(source / 'include'),
                    str(root / 'test.c'), '-o', str(root / 'test'), *flags], check=True)
    subprocess.run([str(root / 'test')], check=True)
