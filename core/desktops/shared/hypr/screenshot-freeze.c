/* Freeze overlay: show each screen's capture at native pixels, drag a box, save the crop. */
#include <gtk/gtk.h>
#include <gtk-layer-shell.h>
#include <gdk/gdk.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

typedef struct {
    GdkPixbuf *pixbuf;
    GtkWidget *window;
    GtkWidget *area;
    double start_x, start_y, end_x, end_y;
    int dragging;
    int has_selection;
} Screen;

static Screen *screens;
static int screen_count;
static char *pictures_dir;
static int saved;

static int selection_rect(Screen *screen, double *left, double *top, double *width, double *height) {
    if (!screen->dragging && !screen->has_selection) {
        return 0;
    }
    *left = MIN(screen->start_x, screen->end_x);
    *top = MIN(screen->start_y, screen->end_y);
    *width = ABS(screen->end_x - screen->start_x);
    *height = ABS(screen->end_y - screen->start_y);
    return *width >= 1 && *height >= 1;
}

static gboolean on_draw(GtkWidget *widget, cairo_t *cr, gpointer data) {
    Screen *screen = data;
    int width = gtk_widget_get_allocated_width(widget);
    int height = gtk_widget_get_allocated_height(widget);
    int pix_width = gdk_pixbuf_get_width(screen->pixbuf);
    int pix_height = gdk_pixbuf_get_height(screen->pixbuf);
    double scale_x = (double)pix_width / MAX(width, 1);
    double scale_y = (double)pix_height / MAX(height, 1);

    cairo_surface_t *surface = gdk_cairo_surface_create_from_pixbuf(screen->pixbuf, 1, NULL);
    cairo_surface_set_device_scale(surface, scale_x, scale_y);
    cairo_set_source_surface(cr, surface, 0, 0);
    cairo_pattern_set_filter(cairo_get_source(cr), CAIRO_FILTER_NEAREST);
    cairo_paint(cr);
    cairo_surface_destroy(surface);

    double left, top, sel_width, sel_height;
    cairo_set_source_rgba(cr, 0, 0, 0, 0.35);
    if (!selection_rect(screen, &left, &top, &sel_width, &sel_height)) {
        cairo_paint(cr);
        return FALSE;
    }
    cairo_rectangle(cr, 0, 0, width, top);
    cairo_rectangle(cr, 0, top + sel_height, width, height - top - sel_height);
    cairo_rectangle(cr, 0, top, left, sel_height);
    cairo_rectangle(cr, left + sel_width, top, width - left - sel_width, sel_height);
    cairo_fill(cr);

    cairo_set_line_width(cr, 3);
    cairo_set_source_rgba(cr, 0, 0, 0, 0.9);
    cairo_rectangle(cr, left, top, sel_width, sel_height);
    cairo_stroke(cr);
    cairo_set_line_width(cr, 1.5);
    cairo_set_source_rgba(cr, 1, 1, 1, 1);
    cairo_rectangle(cr, left, top, sel_width, sel_height);
    cairo_stroke(cr);
    return FALSE;
}

static void save_selection(Screen *screen) {
    double left, top, width, height;
    if (!selection_rect(screen, &left, &top, &width, &height)) {
        return;
    }
    int widget_width = gtk_widget_get_allocated_width(screen->area);
    int widget_height = gtk_widget_get_allocated_height(screen->area);
    double scale_x = (double)gdk_pixbuf_get_width(screen->pixbuf) / MAX(widget_width, 1);
    double scale_y = (double)gdk_pixbuf_get_height(screen->pixbuf) / MAX(widget_height, 1);
    int crop_x = MAX(0, (int)(left * scale_x + 0.5));
    int crop_y = MAX(0, (int)(top * scale_y + 0.5));
    int crop_width = MAX(1, (int)(width * scale_x + 0.5));
    int crop_height = MAX(1, (int)(height * scale_y + 0.5));
    crop_width = MIN(crop_width, gdk_pixbuf_get_width(screen->pixbuf) - crop_x);
    crop_height = MIN(crop_height, gdk_pixbuf_get_height(screen->pixbuf) - crop_y);
    GdkPixbuf *cropped = gdk_pixbuf_new_subpixbuf(
        screen->pixbuf, crop_x, crop_y, crop_width, crop_height);

    time_t now = time(NULL);
    struct tm local;
    localtime_r(&now, &local);
    char stamp[32];
    strftime(stamp, sizeof stamp, "%Y%m%d-%H%M%S", &local);
    char *path = g_strdup_printf("%s/screenshot-%s.png", pictures_dir, stamp);
    gdk_pixbuf_save(cropped, path, "png", NULL, NULL);

    char *quoted = g_shell_quote(path);
    char *copy = g_strdup_printf("wl-copy --type image/png < %s", quoted);
    if (system(copy) != 0) {
        /* Clipboard is optional. The file is already saved. */
    }
    char *base = g_path_get_basename(path);
    char *note = g_strdup_printf(
        "notify-send -i %s \"Screenshot saved\" \"%s is in Pictures/Screenshots and on the clipboard\"",
        quoted, base);
    if (system(note) != 0) {
        /* Notification is optional. */
    }
    saved = 1;
    g_free(quoted);
    g_free(copy);
    g_free(note);
    g_free(base);
    g_free(path);
    g_object_unref(cropped);
}

static gboolean on_press(GtkWidget *widget, GdkEventButton *event, gpointer data) {
    Screen *screen = data;
    if (event->button != 1) {
        gtk_main_quit();
        return TRUE;
    }
    screen->dragging = 1;
    screen->start_x = event->x;
    screen->start_y = event->y;
    screen->end_x = event->x;
    screen->end_y = event->y;
    gtk_widget_queue_draw(screen->area);
    return TRUE;
}

static gboolean on_motion(GtkWidget *widget, GdkEventMotion *event, gpointer data) {
    Screen *screen = data;
    if (!screen->dragging) {
        return TRUE;
    }
    screen->end_x = event->x;
    screen->end_y = event->y;
    gtk_widget_queue_draw(screen->area);
    return TRUE;
}

static gboolean on_release(GtkWidget *widget, GdkEventButton *event, gpointer data) {
    Screen *screen = data;
    if (event->button != 1 || !screen->dragging) {
        return TRUE;
    }
    screen->end_x = event->x;
    screen->end_y = event->y;
    double left, top, width, height;
    /* Measure the rectangle while the drag is still active: selection_rect()
       reports no selection once dragging is cleared and nothing is selected. */
    int valid = selection_rect(screen, &left, &top, &width, &height);
    screen->dragging = 0;
    if (!valid) {
        gtk_widget_queue_draw(screen->area);
        return TRUE;
    }
    screen->has_selection = 1;
    save_selection(screen);
    gtk_main_quit();
    return TRUE;
}

static gboolean on_key(GtkWidget *widget, GdkEventKey *event, gpointer data) {
    if (event->keyval == GDK_KEY_Escape) {
        gtk_main_quit();
    }
    return TRUE;
}

static GdkMonitor *monitor_at(int x, int y) {
    GdkDisplay *display = gdk_display_get_default();
    int count = gdk_display_get_n_monitors(display);
    for (int i = 0; i < count; i++) {
        GdkMonitor *monitor = gdk_display_get_monitor(display, i);
        GdkRectangle geometry;
        gdk_monitor_get_geometry(monitor, &geometry);
        if (geometry.x == x && geometry.y == y) {
            return monitor;
        }
    }
    return count == 1 ? gdk_display_get_monitor(display, 0) : NULL;
}

static void show_screen(Screen *screen, const char *path, int x, int y) {
    GError *error = NULL;
    screen->pixbuf = gdk_pixbuf_new_from_file(path, &error);
    if (!screen->pixbuf) {
        fprintf(stderr, "could not load %s: %s\n", path, error ? error->message : "unknown");
        exit(1);
    }
    screen->window = gtk_window_new(GTK_WINDOW_TOPLEVEL);
    gtk_layer_init_for_window(GTK_WINDOW(screen->window));
    gtk_layer_set_layer(GTK_WINDOW(screen->window), GTK_LAYER_SHELL_LAYER_OVERLAY);
    gtk_layer_set_keyboard_mode(GTK_WINDOW(screen->window), GTK_LAYER_SHELL_KEYBOARD_MODE_EXCLUSIVE);
    GdkMonitor *monitor = monitor_at(x, y);
    if (monitor) {
        gtk_layer_set_monitor(GTK_WINDOW(screen->window), monitor);
    }
    gtk_layer_set_anchor(GTK_WINDOW(screen->window), GTK_LAYER_SHELL_EDGE_TOP, TRUE);
    gtk_layer_set_anchor(GTK_WINDOW(screen->window), GTK_LAYER_SHELL_EDGE_BOTTOM, TRUE);
    gtk_layer_set_anchor(GTK_WINDOW(screen->window), GTK_LAYER_SHELL_EDGE_LEFT, TRUE);
    gtk_layer_set_anchor(GTK_WINDOW(screen->window), GTK_LAYER_SHELL_EDGE_RIGHT, TRUE);
    gtk_layer_set_exclusive_zone(GTK_WINDOW(screen->window), -1);

    screen->area = gtk_drawing_area_new();
    gtk_widget_add_events(
        screen->area,
        GDK_BUTTON_PRESS_MASK | GDK_BUTTON_RELEASE_MASK | GDK_POINTER_MOTION_MASK);
    g_signal_connect(screen->area, "draw", G_CALLBACK(on_draw), screen);
    g_signal_connect(screen->area, "button-press-event", G_CALLBACK(on_press), screen);
    g_signal_connect(screen->area, "button-release-event", G_CALLBACK(on_release), screen);
    g_signal_connect(screen->area, "motion-notify-event", G_CALLBACK(on_motion), screen);
    g_signal_connect(screen->window, "key-press-event", G_CALLBACK(on_key), screen);
    gtk_container_add(GTK_CONTAINER(screen->window), screen->area);
    gtk_widget_show_all(screen->window);
}

int main(int argc, char **argv) {
    gtk_init(&argc, &argv);
    if (argc < 3) {
        fprintf(stderr, "usage: screenshot-freeze WORKDIR PICTURES\n");
        return 1;
    }
    pictures_dir = argv[2];
    char *list_path = g_strdup_printf("%s/monitors.txt", argv[1]);
    FILE *list = fopen(list_path, "r");
    if (!list) {
        perror(list_path);
        return 1;
    }
    char line[256];
    while (fgets(line, sizeof line, list)) {
        screen_count++;
    }
    rewind(list);
    screens = calloc(screen_count, sizeof(Screen));
    int index = 0;
    while (fgets(line, sizeof line, list)) {
        int x = 0, y = 0;
        sscanf(line, "%d %d", &x, &y);
        char *path = g_strdup_printf("%s/%d.png", argv[1], index);
        show_screen(&screens[index], path, x, y);
        g_free(path);
        index++;
    }
    fclose(list);

    const char *preview = getenv("SCREENSHOT_FREEZE_PREVIEW_SELECTION");
    if (preview && screen_count > 0) {
        double left, top, width, height;
        if (sscanf(preview, "%lf,%lf %lfx%lf", &left, &top, &width, &height) == 4) {
            screens[0].dragging = 1;
            screens[0].start_x = left;
            screens[0].start_y = top;
            screens[0].end_x = left + width;
            screens[0].end_y = top + height;
            gtk_widget_queue_draw(screens[0].area);
        }
    }

    gtk_main();
    return saved ? 0 : 0;
}
