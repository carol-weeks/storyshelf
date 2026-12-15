#!/usr/bin/env python3
"""Story Shelf - write, read and publish stories, poems and novels.

Built with GTK3 for NixOS and designed for screen reader (Orca) and
keyboard-only use. Every control has a label and a keyboard shortcut,
nothing depends on colour or mouse, and works can be read aloud.

Publishing builds an accessible static website (plain semantic HTML plus
works.json). It can be shared on the network from inside the app, or the
folder can be uploaded to any free web host so everyone can read it.
"""
import copy
import functools
import html
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import urllib.request
import uuid

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import app_voices  # noqa: E402
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402

APP_ID = "org.nixos.StoryShelf"
KINDS = {"story": "Story", "poem": "Poem", "novel": "Novel"}
PLURAL = {"story": "Stories", "poem": "Poems", "novel": "Novels"}


# ----------------------------------------------------------------- helpers
def set_name(widget, name, desc=None):
    acc = widget.get_accessible()
    if acc:
        acc.set_name(name)
        if desc:
            acc.set_description(desc)


def message(parent, text, kind=Gtk.MessageType.INFO):
    dlg = Gtk.MessageDialog(transient_for=parent, modal=True, message_type=kind,
                            buttons=Gtk.ButtonsType.OK, text=text)
    dlg.run()
    dlg.destroy()


def confirm(parent, text):
    dlg = Gtk.MessageDialog(transient_for=parent, modal=True,
                            message_type=Gtk.MessageType.QUESTION,
                            buttons=Gtk.ButtonsType.YES_NO, text=text)
    ok = dlg.run() == Gtk.ResponseType.YES
    dlg.destroy()
    return ok


def labelled(text, widget):
    lab = Gtk.Label.new_with_mnemonic(text)
    lab.set_xalign(0)
    lab.set_mnemonic_widget(widget)
    return lab


def local_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:
        return "localhost"
    finally:
        s.close()


def word_count(text):
    return len(text.split())


# ------------------------------------------------------------------- store
class Store:
    def __init__(self):
        self.root = os.path.join(GLib.get_user_data_dir(), "storyshelf")
        self.wdir = os.path.join(self.root, "works")
        os.makedirs(self.wdir, exist_ok=True)
        self.cfg_path = os.path.join(self.root, "config.json")
        self.cfg = {"author": "", "library_title": "My Story Shelf",
                    "site_dir": os.path.join(self.root, "public"),
                    "port": 8080, "last_url": "",
                    "online_repo": "storyshelf-library", "online_url": ""}
        try:
            with open(self.cfg_path, encoding="utf-8") as f:
                self.cfg.update(json.load(f))
        except Exception:
            pass

    def save_cfg(self):
        with open(self.cfg_path, "w", encoding="utf-8") as f:
            json.dump(self.cfg, f, indent=2)

    def path(self, wid):
        return os.path.join(self.wdir, wid + ".json")

    def load(self, wid):
        with open(self.path(wid), encoding="utf-8") as f:
            return json.load(f)

    def all(self):
        out = []
        for fn in os.listdir(self.wdir):
            if fn.endswith(".json"):
                try:
                    out.append(self.load(fn[:-5]))
                except Exception:
                    pass
        return sorted(out, key=lambda w: w.get("title", "").lower())

    def save(self, w):
        w["updated"] = int(time.time())
        tmp = self.path(w["id"]) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(w, f, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path(w["id"]))

    def delete(self, wid):
        try:
            os.remove(self.path(wid))
        except FileNotFoundError:
            pass

    def new_work(self, kind):
        return {"id": uuid.uuid4().hex[:12], "title": "", "kind": kind,
                "author": self.cfg.get("author", ""), "summary": "",
                "chapters": [{"title": "", "text": ""}],
                "published": False, "updated": 0}


# ---------------------------------------------------------- site publishing
CSS = """
body{font-family:Georgia,serif;font-size:1.25rem;line-height:1.7;max-width:42rem;
margin:0 auto;padding:1rem;background:#fff;color:#111}
a{color:#0033cc}a:focus{outline:3px solid #000;background:#ffe066}
.skip{position:absolute;left:-999px}.skip:focus{left:0;top:0;background:#fff;padding:.5rem}
.poem{white-space:pre-line}
@media (prefers-color-scheme:dark){body{background:#111;color:#eee}a{color:#8ab4ff}}
"""


def page(title, body):
    return ("<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body>"
            "<a class=\"skip\" href=\"#main\">Skip to content</a>"
            f"<main id=\"main\">{body}</main></body></html>")


def text_html(kind, text):
    if kind == "poem":
        return f"<div class=\"poem\">{html.escape(text)}</div>"
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return "".join(f"<p>{html.escape(' '.join(p.split()))}</p>" for p in paras)


def work_page(w):
    t = html.escape(w["title"])
    b = ["<p><a href=\"index.html\">Back to the library</a></p>",
         f"<article><h1>{t}</h1>",
         f"<p>{KINDS[w['kind']]} by {html.escape(w.get('author') or 'Anonymous')}</p>"]
    if w.get("summary"):
        b.append(f"<p><em>{html.escape(w['summary'])}</em></p>")
    chs = w["chapters"]
    if w["kind"] == "novel" and len(chs) > 1:
        b.append("<nav aria-label=\"Chapters\"><h2>Chapters</h2><ol>")
        for i, c in enumerate(chs, 1):
            b.append(f"<li><a href=\"#ch{i}\">{html.escape(c['title'] or 'Chapter %d' % i)}</a></li>")
        b.append("</ol></nav>")
    for i, c in enumerate(chs, 1):
        b.append(f"<section id=\"ch{i}\">")
        if w["kind"] == "novel":
            b.append(f"<h2>{html.escape(c['title'] or 'Chapter %d' % i)}</h2>")
        b.append(text_html(w["kind"], c["text"]) + "</section>")
    b.append("</article><p><a href=\"index.html\">Back to the library</a></p>")
    return page(w["title"], "".join(b))


def build_site(store):
    site = store.cfg["site_dir"]
    os.makedirs(site, exist_ok=True)
    pub = [w for w in store.all() if w.get("published")]
    for fn in os.listdir(site):
        if fn.startswith("work-") and fn.endswith(".html"):
            os.remove(os.path.join(site, fn))
    for w in pub:
        with open(os.path.join(site, "work-%s.html" % w["id"]), "w", encoding="utf-8") as f:
            f.write(work_page(w))
    lt = store.cfg["library_title"]
    b = [f"<h1>{html.escape(lt)}</h1>",
         f"<p>{len(pub)} published works. Select a title to read it.</p>"]
    for kind in KINDS:
        items = [w for w in pub if w["kind"] == kind]
        if items:
            b.append(f"<section><h2>{PLURAL[kind]}</h2><ul>")
            for w in items:
                b.append(f"<li><a href=\"work-{w['id']}.html\">{html.escape(w['title'])}</a>"
                         f" by {html.escape(w.get('author') or 'Anonymous')}</li>")
            b.append("</ul></section>")
    with open(os.path.join(site, "index.html"), "w", encoding="utf-8") as f:
        f.write(page(lt, "".join(b)))
    with open(os.path.join(site, "works.json"), "w", encoding="utf-8") as f:
        json.dump({"library": lt, "works": pub}, f, ensure_ascii=False, indent=1)
    return len(pub)


# ------------------------------------------------------- online publishing
NOREPLY = "365268830+carol-weeks@users.noreply.github.com"


def _run(args, cwd=None, check=True):
    r = subprocess.run(args, cwd=cwd, capture_output=True, text=True, timeout=300)
    if check and r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "%s failed" % args[0])
    return r


def publish_online(store):
    """Upload the website folder to a free GitHub Pages site and return its link."""
    for tool in ("git", "gh"):
        if not shutil.which(tool):
            raise RuntimeError("The %s program is missing, so the website cannot be uploaded." % tool)
    build_site(store)
    owner = _run(["gh", "api", "user", "-q", ".login"]).stdout.strip()
    repo = store.cfg.get("online_repo") or "storyshelf-library"
    full = "%s/%s" % (owner, repo)
    work = os.path.join(store.root, "online")
    if not os.path.isdir(os.path.join(work, ".git")):
        shutil.rmtree(work, ignore_errors=True)
        if _run(["gh", "repo", "view", full], check=False).returncode != 0:
            _run(["gh", "repo", "create", full, "--public",
                  "--description", "Stories, poems and novels published with Story Shelf"])
        os.makedirs(work)
        _run(["git", "init", "-q", "-b", "main"], cwd=work)
        _run(["git", "remote", "add", "origin", "https://github.com/%s.git" % full], cwd=work)
        _run(["git", "pull", "-q", "origin", "main"], cwd=work, check=False)
    _run(["git", "config", "user.name", store.cfg.get("author") or owner], cwd=work)
    _run(["git", "config", "user.email", NOREPLY], cwd=work)
    for fn in os.listdir(work):
        if fn.startswith("work-") or fn in ("index.html", "works.json"):
            os.remove(os.path.join(work, fn))
    site = store.cfg["site_dir"]
    for fn in os.listdir(site):
        if fn.startswith("work-") or fn in ("index.html", "works.json"):
            shutil.copy(os.path.join(site, fn), work)
    open(os.path.join(work, ".nojekyll"), "w").close()
    _run(["git", "add", "-A"], cwd=work)
    if _run(["git", "diff", "--cached", "--quiet"], cwd=work, check=False).returncode != 0:
        _run(["git", "commit", "-q", "-m", "Update the library"], cwd=work)
    _run(["git", "push", "-q", "-u", "origin", "main"], cwd=work)
    if _run(["gh", "api", "repos/%s/pages" % full], check=False).returncode != 0:
        _run(["gh", "api", "-X", "POST", "repos/%s/pages" % full,
              "-f", "source[branch]=main", "-f", "source[path]=/"])
    url = "https://%s.github.io/%s/" % (owner.lower(), repo)
    store.cfg["online_url"] = url
    store.save_cfg()
    return url


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class Server:
    def __init__(self):
        self.httpd = None

    @property
    def running(self):
        return self.httpd is not None

    def start(self, directory, port):
        handler = functools.partial(QuietHandler, directory=directory)
        self.httpd = ThreadingHTTPServer(("0.0.0.0", port), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        if self.httpd:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None


# ------------------------------------------------------------------ reader
class Reader(Gtk.Window):
    def __init__(self, parent, work):
        super().__init__(title="Reading: " + work["title"], transient_for=parent)
        self.work, self.idx, self.size, self.proc = work, 0, 18, None
        self.set_default_size(760, 600)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_border_width(8)
        self.add(box)
        head = Gtk.Label(label="%s, %s by %s" % (work["title"], KINDS[work["kind"]],
                                                 work.get("author") or "Anonymous"))
        head.set_xalign(0)
        head.set_line_wrap(True)
        head.set_selectable(True)
        box.pack_start(head, False, False, 0)

        bar = Gtk.Box(spacing=6)
        box.pack_start(bar, False, False, 0)
        self.prev_b = Gtk.Button.new_with_mnemonic("_Previous Chapter")
        self.next_b = Gtk.Button.new_with_mnemonic("_Next Chapter")
        self.chap_c = Gtk.ComboBoxText()
        for i, c in enumerate(work["chapters"], 1):
            self.chap_c.append_text(c["title"] or "Chapter %d" % i)
        set_name(self.chap_c, "Chapter")
        self.chap_c.set_active(0)
        self.chap_c.connect("changed", self.on_combo)
        self.prev_b.connect("clicked", lambda b: self.go(self.idx - 1))
        self.next_b.connect("clicked", lambda b: self.go(self.idx + 1))
        multi = len(work["chapters"]) > 1
        if multi:
            for w in (self.prev_b, self.chap_c, self.next_b):
                bar.pack_start(w, False, False, 0)
        self.read_b = Gtk.Button.new_with_mnemonic("Read _Aloud")
        self.stop_b = Gtk.Button.new_with_mnemonic("_Stop Reading")
        big = Gtk.Button.new_with_mnemonic("_Larger Text")
        small = Gtk.Button.new_with_mnemonic("S_maller Text")
        close = Gtk.Button.new_with_mnemonic("_Close")
        self.read_b.connect("clicked", self.read_aloud)
        self.stop_b.connect("clicked", lambda b: self.stop_speech())
        big.connect("clicked", lambda b: self.resize(2))
        small.connect("clicked", lambda b: self.resize(-2))
        close.connect("clicked", lambda b: self.destroy())
        for w in (self.read_b, self.stop_b, big, small, close):
            bar.pack_start(w, False, False, 0)

        box.pack_start(app_voices.voice_row("_Voice for all my apps:", before=self.stop_speech,
                                            get_rate=lambda: 160), False, False, 0)

        self.tv = Gtk.TextView(editable=False, cursor_visible=True,
                               wrap_mode=Gtk.WrapMode.WORD,
                               left_margin=14, right_margin=14,
                               top_margin=10, bottom_margin=10)
        set_name(self.tv, "Text of " + work["title"], "Use arrow keys to read line by line")
        self.css = Gtk.CssProvider()
        self.tv.get_style_context().add_provider(self.css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        sw = Gtk.ScrolledWindow()
        sw.add(self.tv)
        box.pack_start(sw, True, True, 0)
        self.status = Gtk.Label(xalign=0)
        box.pack_start(self.status, False, False, 0)

        self.connect("key-press-event", self.on_key)
        self.connect("destroy", lambda w: self.stop_speech())
        self.resize(0)
        self.show_chapter()
        self.show_all()
        self.tv.grab_focus()

    def on_key(self, w, ev):
        if ev.keyval == Gdk.KEY_Escape:
            self.destroy()
            return True
        if ev.state & Gdk.ModifierType.CONTROL_MASK:
            if ev.keyval in (Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
                self.resize(2)
                return True
            if ev.keyval in (Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
                self.resize(-2)
                return True
        return False

    def resize(self, d):
        self.size = max(10, min(48, self.size + d))
        self.css.load_from_data(("textview, textview text { font-size: %dpt; }" % self.size).encode())
        self.status.set_text("Text size %d" % self.size)

    def on_combo(self, combo):
        i = combo.get_active()
        if i >= 0 and i != self.idx:
            self.go(i)

    def go(self, i):
        if 0 <= i < len(self.work["chapters"]):
            self.stop_speech()
            self.idx = i
            self.chap_c.set_active(i)
            self.show_chapter()
        else:
            self.status.set_text("No more chapters in that direction")

    def chapter_text(self):
        c = self.work["chapters"][self.idx]
        title = c["title"] or ("Chapter %d" % (self.idx + 1) if self.work["kind"] == "novel" else self.work["title"])
        return title + "\n\n" + c["text"]

    def show_chapter(self):
        self.tv.get_buffer().set_text(self.chapter_text())
        self.tv.get_buffer().place_cursor(self.tv.get_buffer().get_start_iter())
        self.prev_b.set_sensitive(self.idx > 0)
        self.next_b.set_sensitive(self.idx < len(self.work["chapters"]) - 1)
        self.status.set_text("Chapter %d of %d, %d words" % (
            self.idx + 1, len(self.work["chapters"]), word_count(self.chapter_text())))

    def read_aloud(self, *a):
        self.stop_speech()
        self.proc = app_voices.start(self.chapter_text(), 160)
        self.status.set_text("Reading aloud. Press Alt S to stop.")

    def stop_speech(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
        self.proc = None


# ------------------------------------------------------------------ editor
class Editor(Gtk.Dialog):
    def __init__(self, parent, work):
        super().__init__(title="Writing: " + (work["title"] or "New " + KINDS[work["kind"]]),
                         transient_for=parent, modal=True)
        self.work = copy.deepcopy(work)
        self.idx, self.loading = 0, False
        self.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        self.add_button("_Save", Gtk.ResponseType.ACCEPT)
        self.set_default_size(780, 640)
        area = self.get_content_area()
        area.set_spacing(6)
        area.set_border_width(8)

        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        area.pack_start(grid, False, False, 0)
        self.title_e = Gtk.Entry(text=work["title"], hexpand=True)
        self.author_e = Gtk.Entry(text=work.get("author", ""), hexpand=True)
        self.sum_e = Gtk.Entry(text=work.get("summary", ""), hexpand=True)
        self.kind_c = Gtk.ComboBoxText()
        for k, v in KINDS.items():
            self.kind_c.append(k, v)
        self.kind_c.set_active_id(work["kind"])
        self.kind_c.connect("changed", self.on_kind)
        for r, (txt, w) in enumerate([("_Title:", self.title_e), ("_Author:", self.author_e),
                                      ("T_ype:", self.kind_c), ("S_ummary:", self.sum_e)]):
            grid.attach(labelled(txt, w), 0, r, 1, 1)
            grid.attach(w, 1, r, 1, 1)
            set_name(w, txt.replace("_", "").rstrip(":"))

        self.chapbox = Gtk.Box(spacing=6)
        area.pack_start(self.chapbox, False, False, 0)
        self.chap_c = Gtk.ComboBoxText()
        set_name(self.chap_c, "Chapter")
        self.chap_c.connect("changed", self.on_chapter)
        self.ctitle_e = Gtk.Entry(hexpand=True)
        set_name(self.ctitle_e, "Chapter title")
        add_b = Gtk.Button.new_with_mnemonic("Add Chapte_r")
        rem_b = Gtk.Button.new_with_mnemonic("Remo_ve Chapter")
        add_b.connect("clicked", self.add_chapter)
        rem_b.connect("clicked", self.remove_chapter)
        self.chapbox.pack_start(labelled("C_hapter:", self.chap_c), False, False, 0)
        self.chapbox.pack_start(self.chap_c, False, False, 0)
        self.chapbox.pack_start(labelled("Chapter t_itle:", self.ctitle_e), False, False, 0)
        self.chapbox.pack_start(self.ctitle_e, True, True, 0)
        self.chapbox.pack_start(add_b, False, False, 0)
        self.chapbox.pack_start(rem_b, False, False, 0)

        self.body_label = Gtk.Label.new_with_mnemonic("Te_xt:")
        self.body_label.set_xalign(0)
        area.pack_start(self.body_label, False, False, 0)
        self.tv = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD, left_margin=8, right_margin=8,
                               accepts_tab=False)
        self.body_label.set_mnemonic_widget(self.tv)
        set_name(self.tv, "Text", "Write your work here. Blank lines start new paragraphs.")
        sw = Gtk.ScrolledWindow()
        sw.add(self.tv)
        area.pack_start(sw, True, True, 0)
        area.show_all()
        self.refresh_combo()
        self.load_chapter(0)
        self.on_kind(self.kind_c)
        self.title_e.grab_focus()

    def on_kind(self, combo):
        self.chapbox.set_visible(combo.get_active_id() == "novel")

    def refresh_combo(self):
        self.loading = True
        self.chap_c.remove_all()
        for i in range(len(self.work["chapters"])):
            self.chap_c.append_text("Chapter %d" % (i + 1))
        self.chap_c.set_active(self.idx)
        self.loading = False

    def store_chapter(self):
        buf = self.tv.get_buffer()
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        self.work["chapters"][self.idx] = {"title": self.ctitle_e.get_text().strip(), "text": text}

    def load_chapter(self, i):
        self.idx = i
        c = self.work["chapters"][i]
        self.ctitle_e.set_text(c["title"])
        self.tv.get_buffer().set_text(c["text"])

    def on_chapter(self, combo):
        i = combo.get_active()
        if self.loading or i < 0 or i == self.idx:
            return
        self.store_chapter()
        self.load_chapter(i)

    def add_chapter(self, *a):
        self.store_chapter()
        self.work["chapters"].append({"title": "", "text": ""})
        self.idx = len(self.work["chapters"]) - 1
        self.refresh_combo()
        self.load_chapter(self.idx)
        self.ctitle_e.grab_focus()

    def remove_chapter(self, *a):
        if len(self.work["chapters"]) < 2:
            message(self, "A novel needs at least one chapter.")
            return
        if confirm(self, "Remove chapter %d?" % (self.idx + 1)):
            del self.work["chapters"][self.idx]
            self.idx = min(self.idx, len(self.work["chapters"]) - 1)
            self.refresh_combo()
            self.load_chapter(self.idx)

    def result(self):
        self.store_chapter()
        w = self.work
        w["title"] = self.title_e.get_text().strip()
        w["author"] = self.author_e.get_text().strip()
        w["summary"] = self.sum_e.get_text().strip()
        w["kind"] = self.kind_c.get_active_id()
        if w["kind"] != "novel" and len(w["chapters"]) > 1:
            w["chapters"] = [{"title": "", "text": "\n\n".join(c["text"] for c in w["chapters"])}]
        return w

    def run_valid(self):
        while True:
            resp = self.run()
            if resp != Gtk.ResponseType.ACCEPT:
                return None
            if not self.title_e.get_text().strip():
                message(self, "Please give your work a title.", Gtk.MessageType.WARNING)
                self.title_e.grab_focus()
                continue
            return self.result()


# ------------------------------------------------------------ online browse
class OnlineDialog(Gtk.Dialog):
    def __init__(self, parent, store):
        super().__init__(title="Browse an Online Library", transient_for=parent, modal=True)
        self.store, self.parent_win, self.works = store, parent, []
        self.add_button("_Close", Gtk.ResponseType.CLOSE)
        self.set_default_size(720, 520)
        area = self.get_content_area()
        area.set_spacing(6)
        area.set_border_width(8)
        row = Gtk.Box(spacing=6)
        area.pack_start(row, False, False, 0)
        self.url_e = Gtk.Entry(text=store.cfg.get("last_url", ""), hexpand=True,
                               activates_default=False)
        self.url_e.connect("activate", self.connect_url)
        go = Gtk.Button.new_with_mnemonic("_Connect")
        go.connect("clicked", self.connect_url)
        row.pack_start(labelled("Library _address:", self.url_e), False, False, 0)
        row.pack_start(self.url_e, True, True, 0)
        row.pack_start(go, False, False, 0)
        set_name(self.url_e, "Library address", "For example http://192.168.1.5:8080")
        self.model = Gtk.ListStore(str, str, str)
        self.tree = Gtk.TreeView(model=self.model)
        for i, t in enumerate(("Title", "Author", "Type")):
            self.tree.append_column(Gtk.TreeViewColumn(t, Gtk.CellRendererText(), text=i))
        set_name(self.tree, "Online works")
        self.tree.connect("row-activated", lambda *a: self.read())
        sw = Gtk.ScrolledWindow()
        sw.add(self.tree)
        area.pack_start(sw, True, True, 0)
        row2 = Gtk.Box(spacing=6)
        area.pack_start(row2, False, False, 0)
        rb = Gtk.Button.new_with_mnemonic("_Read")
        sb = Gtk.Button.new_with_mnemonic("Save a C_opy to My Shelf")
        rb.connect("clicked", lambda b: self.read())
        sb.connect("clicked", lambda b: self.save_copy())
        row2.pack_start(rb, False, False, 0)
        row2.pack_start(sb, False, False, 0)
        self.status = Gtk.Label(xalign=0)
        area.pack_start(self.status, False, False, 0)
        area.show_all()
        self.url_e.grab_focus()

    def connect_url(self, *a):
        url = self.url_e.get_text().strip()
        if not url:
            return
        if not url.startswith("http"):
            url = "http://" + url
        if not url.endswith(".json"):
            url = url.rstrip("/") + "/works.json"
        self.status.set_text("Connecting...")
        try:
            with urllib.request.urlopen(url, timeout=10) as r:
                data = json.loads(r.read().decode("utf-8"))
            self.works = data["works"]
        except Exception as e:
            self.status.set_text("Could not connect: %s" % e)
            message(self, "Could not load that library: %s" % e, Gtk.MessageType.ERROR)
            return
        self.store.cfg["last_url"] = self.url_e.get_text().strip()
        self.store.save_cfg()
        self.model.clear()
        for w in self.works:
            self.model.append([w["title"], w.get("author") or "Anonymous", KINDS.get(w["kind"], "Story")])
        self.status.set_text("%s: %d works found" % (data.get("library", "Library"), len(self.works)))
        self.tree.grab_focus()

    def current(self):
        model, it = self.tree.get_selection().get_selected()
        if not it:
            message(self, "Choose a work from the list first.")
            return None
        return self.works[model.get_path(it).get_indices()[0]]

    def read(self):
        w = self.current()
        if w:
            Reader(self, w)

    def save_copy(self):
        w = self.current()
        if w:
            c = copy.deepcopy(w)
            c["id"], c["published"] = uuid.uuid4().hex[:12], False
            self.store.save(c)
            self.status.set_text("Saved a copy of %s to your shelf" % c["title"])


# ----------------------------------------------------------------- library
class Library(Gtk.ApplicationWindow):
    FILTERS = [("all", "All works"), ("story", "Stories"), ("poem", "Poems"),
               ("novel", "Novels"), ("published", "Published"), ("draft", "Drafts")]

    def __init__(self, app):
        super().__init__(application=app, title="Story Shelf")
        self.store, self.server = Store(), Server()
        self.set_default_size(820, 580)
        self.accel = Gtk.AccelGroup()
        self.add_accel_group(self.accel)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.add(box)
        box.pack_start(self.build_menu(), False, False, 0)

        row = Gtk.Box(spacing=6, margin_start=8, margin_end=8)
        box.pack_start(row, False, False, 0)
        self.filter_c = Gtk.ComboBoxText()
        for k, v in self.FILTERS:
            self.filter_c.append(k, v)
        self.filter_c.set_active(0)
        self.filter_c.connect("changed", lambda c: self.refresh())
        set_name(self.filter_c, "Show")
        row.pack_start(labelled("_Show:", self.filter_c), False, False, 0)
        row.pack_start(self.filter_c, False, False, 0)

        self.model = Gtk.ListStore(str, str, str, str, str, int)
        self.tree = Gtk.TreeView(model=self.model)
        for i, t in enumerate(("Title", "Author", "Type", "Status", "Chapters"), 1):
            col = Gtk.TreeViewColumn(t, Gtk.CellRendererText(), text=i)
            col.set_resizable(True)
            self.tree.append_column(col)
        self.tree.set_search_column(1)
        set_name(self.tree, "Your works",
                 "List of your stories, poems and novels. Enter reads, Delete removes.")
        self.tree.connect("row-activated", lambda *a: self.read())
        self.tree.connect("key-press-event", self.on_tree_key)
        sw = Gtk.ScrolledWindow(margin_start=8, margin_end=8)
        sw.add(self.tree)
        box.pack_start(sw, True, True, 0)

        bar = Gtk.Box(spacing=6, margin_start=8, margin_end=8)
        box.pack_start(bar, False, False, 0)
        for label, fn in [("New _Story", lambda b: self.new("story")),
                          ("New P_oem", lambda b: self.new("poem")),
                          ("New N_ovel", lambda b: self.new("novel")),
                          ("_Read", lambda b: self.read()),
                          ("_Edit", lambda b: self.edit()),
                          ("_Publish or Unpublish", lambda b: self.toggle_publish()),
                          ("_Delete", lambda b: self.delete())]:
            b = Gtk.Button.new_with_mnemonic(label)
            b.connect("clicked", fn)
            bar.pack_start(b, False, False, 0)
        self.status = Gtk.Label(xalign=0, margin_start=8, margin_bottom=6)
        box.pack_start(self.status, False, False, 0)
        self.connect("destroy", lambda w: self.server.stop())
        self.refresh()
        self.show_all()
        self.tree.grab_focus()

    # menu
    def build_menu(self):
        bar = Gtk.MenuBar()

        def top(label):
            item = Gtk.MenuItem.new_with_mnemonic(label)
            menu = Gtk.Menu()
            item.set_submenu(menu)
            bar.append(item)
            return menu

        def add(menu, label, fn, key=None, mods=Gdk.ModifierType.CONTROL_MASK):
            it = Gtk.MenuItem.new_with_mnemonic(label)
            it.connect("activate", lambda i: fn())
            if key:
                it.add_accelerator("activate", self.accel, key, mods, Gtk.AccelFlags.VISIBLE)
            menu.append(it)
            return it

        m = top("_File")
        add(m, "New _Story", lambda: self.new("story"), Gdk.KEY_n)
        add(m, "New _Poem", lambda: self.new("poem"), Gdk.KEY_n, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
        add(m, "New _Novel", lambda: self.new("novel"), Gdk.KEY_k)
        add(m, "_Read", self.read, Gdk.KEY_r)
        add(m, "_Edit", self.edit, Gdk.KEY_e)
        add(m, "_Delete", self.delete)
        add(m, "E_xport as Text...", self.export)
        add(m, "_Quit", self.get_application().quit, Gdk.KEY_q)
        m = top("_Publish")
        add(m, "_Publish or Unpublish Selected Work", self.toggle_publish, Gdk.KEY_p)
        self.serve_item = add(m, "Start _Sharing on the Network", self.toggle_server, Gdk.KEY_h)
        add(m, "Publish _Online and Get My Website Link", self.go_online, Gdk.KEY_o)
        add(m, "Show My _Website Link", self.show_link, Gdk.KEY_l)
        add(m, "Re_build Website", self.rebuild, Gdk.KEY_b, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
        add(m, "Set Website _Folder...", self.set_folder)
        add(m, "Set My Author _Name and Library Title...", self.set_identity)
        m = top("_Library")
        add(m, "_Browse an Online Library...", self.browse, Gdk.KEY_b)
        m = top("_Help")
        add(m, "_Keyboard Help", self.help)
        return bar

    def say(self, text):
        self.status.set_text(text)

    def on_tree_key(self, w, ev):
        if ev.keyval == Gdk.KEY_Delete:
            self.delete()
            return True
        return False

    def refresh(self, select=None):
        mode = self.filter_c.get_active_id() or "all"
        self.model.clear()
        row_to_select = None
        for w in self.store.all():
            if mode in KINDS and w["kind"] != mode:
                continue
            if mode == "published" and not w.get("published"):
                continue
            if mode == "draft" and w.get("published"):
                continue
            it = self.model.append([w["id"], w["title"], w.get("author") or "Anonymous",
                                    KINDS[w["kind"]], "Published" if w.get("published") else "Draft",
                                    len(w["chapters"])])
            if w["id"] == select:
                row_to_select = it
        if row_to_select is None:
            row_to_select = self.model.get_iter_first()
        if row_to_select:
            self.tree.get_selection().select_iter(row_to_select)
            self.tree.set_cursor(self.model.get_path(row_to_select))
        self.say("%d works shown" % len(self.model))

    def selected(self):
        model, it = self.tree.get_selection().get_selected()
        if not it:
            message(self, "There is nothing selected. Create a work first or choose one from the list.")
            return None
        return self.store.load(model[it][0])

    # actions
    def new(self, kind):
        self.open_editor(self.store.new_work(kind))

    def read(self):
        w = self.selected()
        if w:
            Reader(self, w)

    def edit(self):
        w = self.selected()
        if w:
            self.open_editor(w)

    def open_editor(self, w):
        dlg = Editor(self, w)
        res = dlg.run_valid()
        dlg.destroy()
        if res:
            self.store.save(res)
            if res.get("published"):
                build_site(self.store)
                self.sync_online()
            self.refresh(res["id"])
            self.say("Saved %s" % res["title"])

    def toggle_publish(self):
        w = self.selected()
        if not w:
            return
        w["published"] = not w.get("published")
        self.store.save(w)
        n = build_site(self.store)
        self.refresh(w["id"])
        self.sync_online()
        if w["published"]:
            if self.store.cfg.get("online_url"):
                where = "It will be on your website in a minute or two: %s" % self.store.cfg["online_url"]
            elif self.server.running:
                where = "Readers on your network can open %s" % self.url()
            else:
                where = ("To get a link you can share with anyone, choose Publish Online "
                         "from the Publish menu, or press Control O.")
            message(self, "%s is now published. The library has %d published works. %s" % (w["title"], n, where))
        else:
            message(self, "%s is no longer published." % w["title"])

    def delete(self):
        w = self.selected()
        if w and confirm(self, "Delete %s permanently?" % w["title"]):
            self.store.delete(w["id"])
            build_site(self.store)
            self.sync_online()
            self.refresh()
            self.say("Deleted %s" % w["title"])

    def export(self):
        w = self.selected()
        if not w:
            return
        dlg = Gtk.FileChooserDialog(title="Export as text", transient_for=self,
                                    action=Gtk.FileChooserAction.SAVE)
        dlg.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_Save", Gtk.ResponseType.ACCEPT)
        dlg.set_current_name(re.sub(r"\W+", "_", w["title"]) + ".txt")
        dlg.set_do_overwrite_confirmation(True)
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            parts = [w["title"], "by " + (w.get("author") or "Anonymous"), ""]
            for i, c in enumerate(w["chapters"], 1):
                if w["kind"] == "novel":
                    parts += [c["title"] or "Chapter %d" % i, ""]
                parts += [c["text"], ""]
            with open(dlg.get_filename(), "w", encoding="utf-8") as f:
                f.write("\n".join(parts))
            self.say("Exported to " + dlg.get_filename())
        dlg.destroy()

    # publishing
    def url(self):
        return "http://%s:%d/" % (local_ip(), self.store.cfg["port"])

    def rebuild(self):
        n = build_site(self.store)
        self.say("Website rebuilt with %d published works in %s" % (n, self.store.cfg["site_dir"]))

    def toggle_server(self):
        if self.server.running:
            self.server.stop()
            self.serve_item.set_label("Start _Sharing on the Network")
            self.serve_item.set_use_underline(True)
            self.say("Sharing stopped")
            return
        build_site(self.store)
        try:
            self.server.start(self.store.cfg["site_dir"], self.store.cfg["port"])
        except OSError as e:
            message(self, "Could not start sharing: %s" % e, Gtk.MessageType.ERROR)
            return
        self.serve_item.set_label("Stop _Sharing on the Network")
        self.serve_item.set_use_underline(True)
        message(self, "Sharing is on. Anyone on your network can read your published works at %s. "
                      "To share with the whole world, upload the website folder %s to a web host."
                % (self.url(), self.store.cfg["site_dir"]))

    def sync_online(self):
        """Quietly update the online website after a change, once it has been set up."""
        if self.store.cfg.get("online_url"):
            self.go_online(quiet=True)

    def go_online(self, quiet=False):
        if getattr(self, "_uploading", False):
            self._upload_again = True
            return
        self._uploading, self._upload_again = True, False
        self.say("Uploading your website. Please wait.")

        def work():
            try:
                url, err = publish_online(self.store), None
            except Exception as e:
                url, err = None, str(e)
            GLib.idle_add(done, url, err)

        def done(url, err):
            self._uploading = False
            if err:
                self.say("Upload failed")
                message(self, "Could not upload your website: %s" % err, Gtk.MessageType.ERROR)
            elif quiet:
                self.say("Website updated at %s" % url)
            else:
                self.say("Website is online")
                self.show_link(first=True)
            if self._upload_again:
                self.go_online(quiet=True)
            return False

        threading.Thread(target=work, daemon=True).start()

    def show_link(self, first=False):
        url = self.store.cfg.get("online_url")
        if not url:
            message(self, "Your website is not online yet. Choose Publish Online from the Publish "
                          "menu, or press Control O, to get a link you can share.")
            return
        dlg = Gtk.Dialog(title="My website link", transient_for=self, modal=True)
        dlg.add_button("_Close", Gtk.ResponseType.CLOSE)
        box = dlg.get_content_area()
        box.set_spacing(8)
        box.set_border_width(10)
        text = (("Your stories are online. " if first else "")
                + "Anyone can read your published works at this link. "
                "A new website can take a few minutes to start working.")
        info = Gtk.Label(label=text, xalign=0, wrap=True, max_width_chars=60)
        box.add(info)
        entry = Gtk.Entry(text=url, editable=False, hexpand=True)
        set_name(entry, "Website link", text)
        box.add(labelled("Website _link:", entry))
        box.add(entry)
        row = Gtk.Box(spacing=6)
        copy_b = Gtk.Button.new_with_mnemonic("_Copy Link")
        open_b = Gtk.Button.new_with_mnemonic("_Open in Web Browser")
        row.pack_start(copy_b, False, False, 0)
        row.pack_start(open_b, False, False, 0)
        box.add(row)

        def do_copy(b):
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(url, -1)
            info.set_text("The link is copied. Paste it with Control V into an email or message.")
            self.say("Link copied")

        copy_b.connect("clicked", do_copy)
        open_b.connect("clicked", lambda b: Gtk.show_uri_on_window(self, url, Gdk.CURRENT_TIME))
        dlg.show_all()
        entry.grab_focus()
        dlg.run()
        dlg.destroy()

    def set_folder(self):
        dlg = Gtk.FileChooserDialog(title="Choose website folder", transient_for=self,
                                    action=Gtk.FileChooserAction.SELECT_FOLDER)
        dlg.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_Choose", Gtk.ResponseType.ACCEPT)
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            self.store.cfg["site_dir"] = dlg.get_filename()
            self.store.save_cfg()
            self.say("Website folder is now " + dlg.get_filename())
        dlg.destroy()

    def set_identity(self):
        dlg = Gtk.Dialog(title="Author name and library title", transient_for=self, modal=True)
        dlg.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("_OK", Gtk.ResponseType.ACCEPT)
        grid = Gtk.Grid(column_spacing=8, row_spacing=6, margin=10)
        a = Gtk.Entry(text=self.store.cfg["author"], hexpand=True, activates_default=True)
        t = Gtk.Entry(text=self.store.cfg["library_title"], hexpand=True, activates_default=True)
        for r, (txt, w) in enumerate([("_Author name:", a), ("_Library title:", t)]):
            grid.attach(labelled(txt, w), 0, r, 1, 1)
            grid.attach(w, 1, r, 1, 1)
            set_name(w, txt.replace("_", "").rstrip(":"))
        dlg.get_content_area().add(grid)
        dlg.set_default_response(Gtk.ResponseType.ACCEPT)
        dlg.show_all()
        if dlg.run() == Gtk.ResponseType.ACCEPT:
            self.store.cfg["author"] = a.get_text().strip()
            self.store.cfg["library_title"] = t.get_text().strip() or "My Story Shelf"
            self.store.save_cfg()
            build_site(self.store)
            self.say("Saved")
        dlg.destroy()

    def browse(self):
        dlg = OnlineDialog(self, self.store)
        dlg.run()
        dlg.destroy()
        self.refresh()

    def help(self):
        message(self,
                "Story Shelf keyboard help.\n"
                "Enter on a work reads it. Control N new story, Control Shift N new poem, "
                "Control K new novel. Control E edit, Control R read, Delete removes. "
                "Control P publishes or unpublishes. Control H starts or stops network sharing. "
                "Control O puts your website online and gives you a link to share. "
                "Control L shows that link again. "
                "Control B browses an online library. "
                "In the reader: Alt A reads aloud, Alt S stops, Control plus and minus change "
                "text size, Escape closes. Every button also has an underlined letter, use Alt plus that letter.")


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_activate(self):
        win = self.props.active_window or Library(self)
        win.present()


if __name__ == "__main__":
    App().run()
