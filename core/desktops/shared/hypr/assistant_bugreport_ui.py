#!/usr/bin/env python3
"""Bug report dialog for the local assistant."""
import subprocess
import threading


class BugReportDialog:
    def __init__(self, owner, module, Gtk, GLib, Gdk=None):
        self.owner = owner
        self.br = module
        self.Gtk, self.GLib, self.Gdk = Gtk, GLib, Gdk
        self.session = module.Session(owner.bugreport_core)
        self.closed = False
        self.buffers = {}
        self.operation = None

        self.win = Gtk.Dialog(title="Report a bug", transient_for=owner.win, modal=True)
        self.win.set_default_size(680, 620)
        self.win.connect("response", lambda *_: self.close())
        self.win.connect("delete-event", self._deleted)
        self.content = self.win.get_content_area()
        self.content.set_spacing(8)
        self.content.set_border_width(12)

        self.status = self.label(module.CONSENT)
        self.content.pack_start(self.status, False, False, 0)
        self.description_label = self.label("What happened? (optional)")
        self.content.pack_start(self.description_label, False, False, 0)
        self.description = self.editor("", editable=True)
        self.description_scroll = self.scroll(self.description, 120)
        self.content.pack_start(self.description_scroll, False, False, 0)

        self.notebook = Gtk.Notebook()
        self.notebook.set_scrollable(True)
        self.content.pack_start(self.notebook, True, True, 0)

        self.review = Gtk.Box(spacing=8)
        self.redact_button = self.button("Remove personal data again", self.apply_edits)
        self.save_button = self.button("Save privately", self.save)
        self.copy_summary_button = self.button("Copy summary", self.copy_summary)
        self.copy_log_button = self.button("Copy selected section", self.copy_selected)
        self.review.pack_start(self.redact_button, False, False, 0)
        self.review.pack_start(self.save_button, False, False, 0)
        self.copy_row = Gtk.Box(spacing=8)
        self.copy_row.pack_start(self.copy_summary_button, False, False, 0)
        self.copy_row.pack_start(self.copy_log_button, False, False, 0)
        self.github_button = self.button("Open GitHub issue…", self.open_github)
        self.github_button.set_tooltip_text(
            "Opens a prefilled GitHub page with only the redacted summary. "
            "Review it and submit it yourself; attach saved logs separately.")
        self.copy_row.pack_start(self.github_button, False, False, 0)
        self.content.pack_start(self.review, False, False, 0)
        self.content.pack_start(self.copy_row, False, False, 0)
        self.share_status = self.label("")
        self.content.pack_start(self.share_status, False, False, 0)

        actions = Gtk.Box(spacing=8)
        self.confirm_button = self.button("Confirm and collect", self.confirm)
        self.cancel_button = self.button("Cancel", self.close)
        actions.pack_end(self.cancel_button, False, False, 0)
        actions.pack_end(self.confirm_button, False, False, 0)
        self.content.pack_start(actions, False, False, 0)
        self.win.show_all()
        self.notebook.hide()
        self.review.hide()
        self.copy_row.hide()

    def label(self, text):
        label = self.Gtk.Label(label=text, xalign=0)
        label.set_line_wrap(True)
        label.set_max_width_chars(75)
        return label

    def button(self, text, callback):
        button = self.Gtk.Button(label=text)
        button.connect("clicked", lambda *_: callback())
        return button

    def editor(self, text, editable=True):
        view = self.Gtk.TextView()
        view.set_wrap_mode(self.Gtk.WrapMode.WORD_CHAR)
        view.set_editable(editable)
        view.get_buffer().set_text(text)
        return view

    def scroll(self, child, height=-1):
        scroll = self.Gtk.ScrolledWindow()
        scroll.set_policy(self.Gtk.PolicyType.NEVER, self.Gtk.PolicyType.AUTOMATIC)
        if height > 0:
            scroll.set_min_content_height(height)
        scroll.add(child)
        return scroll

    @staticmethod
    def get(buffer):
        return buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)

    def confirm(self):
        if self.closed or not self.session.approve():
            return False
        description = self.get(self.description.get_buffer())
        self.description.get_buffer().set_text("")
        self.description_label.hide()
        self.description_scroll.hide()
        self.confirm_button.set_sensitive(False)
        self.confirm_button.hide()
        self.status.set_text("Collecting and removing personal data…")

        owner = self.owner
        port, model = owner.port, owner.model
        summarize = None
        if port is not None and model is not None:
            operation = owner.bugreport_operation()
            self.operation = operation

            def summarize(messages, cancel):
                parts = []
                if cancel.is_set():
                    return ""
                owner.bugreport_chat(port, model, messages, operation, parts.append)
                return "".join(parts)

        def work():
            report, error = None, None
            try:
                report = self.session.collect(description)
                self.GLib.idle_add(self._progress)
                report = self.session.summarize(report, description, summarize)
            except Exception as exc:
                error = exc
            self.GLib.idle_add(self._finished, report, error)

        threading.Thread(target=work, daemon=True).start()
        return True

    def _progress(self):
        if not self.closed and self.operation is not None:
            self.status.set_text("Writing a summary with the local model…")
        return False

    def _finished(self, report, error):
        if self.closed or self.session.state == "cancelled":
            return False
        if error is not None or report is None:
            self.status.set_text("Could not create the bug report. Close this window and try again.")
            return False
        note = "Review the report. Summary and logs are separate. Personal data is removed again before saving, copying or opening GitHub."
        if report.notes:
            note += "\n\nSome sources could not be read fully:\n" + "\n".join(
                "• " + item for item in report.notes)
        self.status.set_text(note)
        self._page("summary", "Summary", report.summary)
        for name, text in report.logs.items():
            self._page(name, name + ".log", text)
        self.notebook.show_all()
        self.review.show_all()
        self.copy_row.show_all()
        self.cancel_button.set_label("Close")
        return False

    def _page(self, key, title, text):
        view = self.editor(text, editable=True)
        if key != "summary":
            view.set_monospace(True)
        self.buffers[key] = view.get_buffer()
        self.notebook.append_page(self.scroll(view), self.Gtk.Label(label=title))

    def _report(self):
        report = self.session.report
        if self.closed or report is None:
            return None
        return report.update(
            self.get(self.buffers["summary"]),
            {name: self.get(buffer) for name, buffer in self.buffers.items() if name != "summary"})

    def apply_edits(self):
        report = self._report()
        if report is None:
            return None
        values = {"summary": report.summary, **report.logs}
        for key, buffer in self.buffers.items():
            if self.get(buffer) != values[key]:
                buffer.set_text(values[key])
        return report

    def save(self):
        report = self.apply_edits()
        if report is None:
            return None
        try:
            directory = self.br.save_report(report)
        except (OSError, self.br.ReportError) as exc:
            self.share_status.set_text("Could not save the report: " + report.redactor(str(exc)))
            return None
        self.share_status.set_text(
            "Saved privately to " + str(directory)
            + ". The summary is summary.md; separate logs are in the logs folder.")
        return directory

    def _copy(self, text):
        clipboard = self.Gtk.Clipboard.get(self.Gdk.SELECTION_CLIPBOARD)
        clipboard.set_text(text, -1)
        clipboard.store()
        self.share_status.set_text("Copied the redacted text.")
        return True

    def copy_summary(self):
        report = self.apply_edits()
        return self._copy(report.summary) if report is not None else False

    def copy_selected(self):
        report = self.apply_edits()
        if report is None:
            return False
        index = self.notebook.get_current_page()
        keys = list(self.buffers)
        if index < 0 or index >= len(keys):
            return False
        key = keys[index]
        return self._copy(report.summary if key == "summary" else report.logs[key])

    def open_github(self):
        report = self.apply_edits()
        if report is None:
            return None
        try:
            url, shortened = self.br.issue_url(report)
            proc = subprocess.Popen(["xdg-open", url], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    shell=False, start_new_session=True)
            threading.Thread(target=proc.wait, daemon=True).start()
        except (OSError, self.br.ReportError) as exc:
            self.share_status.set_text("Could not open GitHub: " + report.redactor(str(exc)))
            return None
        message = ("Opened a prefilled GitHub issue with the summary only. Nothing has been submitted. "
                   "Save the report to attach its logs yourself.")
        if shortened:
            message += " The summary was shortened to fit the link; copy the full summary if needed."
        self.share_status.set_text(message)
        return url

    def _deleted(self, *_):
        self.close()
        return True

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.operation is not None:
            self.operation.cancel()
        self.session.cancel()
        for buffer in self.buffers.values():
            buffer.set_text("")
        self.buffers.clear()
        self.win.destroy()
