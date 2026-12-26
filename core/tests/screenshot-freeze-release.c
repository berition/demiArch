/* Drives the overlay's real button and motion handlers without a compositor.
   Includes screenshot-freeze.c (path from -DSCREENSHOT_FREEZE_SOURCE) with its main renamed,
   shows the drawing area in a plain GTK window, and sends press, motion and release events.
   Usage: harness PICTURES X1 Y1 X2 Y2 CASE
   CASE drag: a real drag must save one PNG of the dragged size and leave gtk_main.
   CASE reverse: the same drag drawn bottom-right to top-left.
   CASE click: a press and release with no movement must not save and keeps the overlay open.
   Exit 0 on pass, 1 on failure. */
#define main screenshot_freeze_main
#include SCREENSHOT_FREEZE_SOURCE
#undef main

static Screen *probe;
static const char *pics;
static const char *test_case;
static double drag_coords[4];
static int expect_save;
static int result = 1;
static guint watchdog_id;

static void send_button(GdkEventType type, double x, double y) {
    GdkEvent *event = gdk_event_new(type);
    event->button.window = g_object_ref(gtk_widget_get_window(probe->area));
    event->button.send_event = TRUE;
    event->button.time = GDK_CURRENT_TIME;
    event->button.button = 1;
    event->button.x = x;
    event->button.y = y;
    gboolean handled = FALSE;
    g_signal_emit_by_name(
        probe->area,
        type == GDK_BUTTON_PRESS ? "button-press-event" : "button-release-event",
        event, &handled);
    gdk_event_free(event);
}

static void send_motion(double x, double y) {
    GdkEvent *event = gdk_event_new(GDK_MOTION_NOTIFY);
    event->motion.window = g_object_ref(gtk_widget_get_window(probe->area));
    event->motion.send_event = TRUE;
    event->motion.x = x;
    event->motion.y = y;
    gboolean handled = FALSE;
    g_signal_emit_by_name(probe->area, "motion-notify-event", event, &handled);
    gdk_event_free(event);
}

static int saved_pngs(char **only_name) {
    int count = 0;
    GDir *dir = g_dir_open(pics, 0, NULL);
    const char *name;
    while (dir && (name = g_dir_read_name(dir))) {
        if (g_str_has_prefix(name, "screenshot-") && g_str_has_suffix(name, ".png")) {
            count++;
            if (only_name) {
                g_free(*only_name);
                *only_name = g_strdup(name);
            }
        }
    }
    if (dir) {
        g_dir_close(dir);
    }
    return count;
}

static gboolean check_after_release(gpointer data) {
    (void)data;
    watchdog_id = 0;
    char *name = NULL;
    int count = saved_pngs(&name);
    if (expect_save) {
        printf("FAIL %s: overlay still running after the button was released (%d file(s) saved)\n",
               test_case, count);
    } else if (count != 0 || saved) {
        printf("FAIL %s: a click without a drag saved a file\n", test_case);
    } else {
        printf("PASS %s: a click without a drag saves nothing and keeps the overlay open\n", test_case);
        result = 0;
    }
    g_free(name);
    gtk_main_quit();
    return G_SOURCE_REMOVE;
}

static gboolean do_drag(gpointer data) {
    (void)data;
    send_button(GDK_BUTTON_PRESS, drag_coords[0], drag_coords[1]);
    if (drag_coords[0] != drag_coords[2] || drag_coords[1] != drag_coords[3]) {
        send_motion((drag_coords[0] + drag_coords[2]) / 2, (drag_coords[1] + drag_coords[3]) / 2);
        send_motion(drag_coords[2], drag_coords[3]);
    }
    send_button(GDK_BUTTON_RELEASE, drag_coords[2], drag_coords[3]);
    /* If the release did not end the overlay, look at the result shortly after. */
    watchdog_id = g_timeout_add(500, check_after_release, NULL);
    return G_SOURCE_REMOVE;
}

static void check_saved_drag(void) {
    char *name = NULL;
    int count = saved_pngs(&name);
    if (!saved || count != 1) {
        printf("FAIL %s: overlay exited but saved=%d with %d screenshot file(s)\n", test_case, saved, count);
        g_free(name);
        return;
    }
    int stamp_ok = strlen(name) == strlen("screenshot-YYYYMMDD-HHMMSS.png");
    for (size_t i = strlen("screenshot-"); stamp_ok && i < strlen("screenshot-YYYYMMDD-HHMMSS"); i++) {
        char c = name[i];
        stamp_ok = (i == strlen("screenshot-") + 8) ? c == '-' : g_ascii_isdigit(c);
    }
    char *path = g_build_filename(pics, name, NULL);
    GdkPixbuf *crop = gdk_pixbuf_new_from_file(path, NULL);
    int want_width = (int)(ABS(drag_coords[2] - drag_coords[0]) + 0.5);
    int want_height = (int)(ABS(drag_coords[3] - drag_coords[1]) + 0.5);
    if (!stamp_ok) {
        printf("FAIL %s: unexpected file name %s\n", test_case, name);
    } else if (!crop) {
        printf("FAIL %s: %s is not a readable PNG\n", test_case, name);
    } else if (ABS(gdk_pixbuf_get_width(crop) - want_width) > 1 ||
               ABS(gdk_pixbuf_get_height(crop) - want_height) > 1) {
        printf("FAIL %s: crop is %dx%d, dragged area is %dx%d\n", test_case,
               gdk_pixbuf_get_width(crop), gdk_pixbuf_get_height(crop), want_width, want_height);
    } else {
        printf("PASS %s: release ended the overlay and saved %s (%dx%d)\n", test_case, name,
               gdk_pixbuf_get_width(crop), gdk_pixbuf_get_height(crop));
        result = 0;
    }
    if (crop) {
        g_object_unref(crop);
    }
    g_free(path);
    g_free(name);
}

int main(int argc, char **argv) {
    gtk_init(&argc, &argv);
    if (argc != 8) {
        fprintf(stderr, "usage: harness PICTURES X1 Y1 X2 Y2 CASE\n");
        return 2;
    }
    pics = argv[1];
    pictures_dir = argv[1];
    for (int i = 0; i < 4; i++) {
        drag_coords[i] = atof(argv[2 + i]);
    }
    test_case = argv[6];
    expect_save = atoi(argv[7]);

    screens = calloc(1, sizeof(Screen));
    screen_count = 1;
    probe = &screens[0];
    probe->pixbuf = gdk_pixbuf_new(GDK_COLORSPACE_RGB, FALSE, 8, 400, 300);
    gdk_pixbuf_fill(probe->pixbuf, 0xffffffff);
    probe->window = gtk_window_new(GTK_WINDOW_TOPLEVEL);
    gtk_window_set_default_size(GTK_WINDOW(probe->window), 400, 300);
    probe->area = gtk_drawing_area_new();
    gtk_widget_add_events(
        probe->area, GDK_BUTTON_PRESS_MASK | GDK_BUTTON_RELEASE_MASK | GDK_POINTER_MOTION_MASK);
    g_signal_connect(probe->area, "draw", G_CALLBACK(on_draw), probe);
    g_signal_connect(probe->area, "button-press-event", G_CALLBACK(on_press), probe);
    g_signal_connect(probe->area, "button-release-event", G_CALLBACK(on_release), probe);
    g_signal_connect(probe->area, "motion-notify-event", G_CALLBACK(on_motion), probe);
    gtk_container_add(GTK_CONTAINER(probe->window), probe->area);
    gtk_widget_show_all(probe->window);

    g_timeout_add(200, do_drag, NULL);
    gtk_main();
    if (watchdog_id != 0) {
        /* The release ended the overlay before the delayed check ran. */
        g_source_remove(watchdog_id);
        if (expect_save) {
            check_saved_drag();
        } else {
            printf("FAIL %s: a click without a drag closed the overlay\n", test_case);
        }
    }
    return result;
}
