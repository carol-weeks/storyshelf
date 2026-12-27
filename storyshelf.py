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
import hashlib
import html
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

import app_voices  # noqa: E402
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer  # noqa: E402

APP_ID = "org.nixos.StoryShelf"
KINDS = {"story": "Story", "poem": "Poem", "novel": "Novel", "song": "Song"}
PLURAL = {"story": "Stories", "poem": "Poems", "novel": "Novels", "song": "Songs"}
SONG_HELP = ("Write your song here, one line of the song on each line. Put the name of each "
             "part on its own line in square brackets, like [Verse 1] or [Chorus]. "
             "The Add Verse and Add Chorus buttons do this for you.")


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
        # Only this person can read it: it can hold the backup website's key.
        fd = os.open(self.cfg_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.chmod(self.cfg_path, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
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

    def save(self, w, touch=True):
        if touch or not w.get("updated"):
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
        self.drop_autosave(wid)

    # people who sign in
    def people(self):
        return self.cfg.setdefault("people", {})

    @staticmethod
    def _hash(pin, salt):
        return hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), 200000).hex()

    def add_person(self, name, pin=""):
        pid = uuid.uuid4().hex[:10]
        p = {"name": name, "added": int(time.time())}
        if pin:
            p["salt"] = os.urandom(16).hex()
            p["pin"] = self._hash(pin, p["salt"])
        self.people()[pid] = p
        self.save_cfg()
        return pid

    def has_pin(self, pid):
        return bool(self.people()[pid].get("pin"))

    def check_pin(self, pid, pin):
        p = self.people()[pid]
        return not p.get("pin") or self._hash(pin, p["salt"]) == p["pin"]

    def claim(self, pid):
        """Give a person the older works that carry their name, from before sign-in existed."""
        name = self.people()[pid]["name"].strip().lower()
        for w in self.all():
            changed = False
            if not w.get("owner") and author_name(w).strip().lower() == name:
                w["owner"] = pid
                changed = True
            if w.get("published") and not w.get("published_at"):
                w["published_at"] = w.get("updated") or int(time.time())
                changed = True
            if changed:
                self.save(w, touch=False)

    # the activity log: who signed in, saved and published, and when
    def log(self, who, what, work=""):
        rec = {"t": int(time.time()), "who": who, "what": what, "work": work}
        with open(os.path.join(self.root, "activity.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    def read_log(self):
        out = []
        try:
            with open(os.path.join(self.root, "activity.jsonl"), encoding="utf-8") as f:
                for line in f:
                    try:
                        out.append(json.loads(line))
                    except ValueError:
                        pass
        except FileNotFoundError:
            pass
        return out

    # save progress: unsaved writing is copied here every 30 seconds
    def autosave_path(self, wid):
        return os.path.join(self.root, "autosave", wid + ".json")

    def autosave(self, w, pid):
        os.makedirs(os.path.join(self.root, "autosave"), exist_ok=True)
        tmp = self.autosave_path(w["id"]) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"pid": pid, "saved": int(time.time()), "work": w}, f, ensure_ascii=False)
        os.replace(tmp, self.autosave_path(w["id"]))

    def drop_autosave(self, wid):
        try:
            os.remove(self.autosave_path(wid))
        except FileNotFoundError:
            pass

    def autosaves(self, pid):
        d = os.path.join(self.root, "autosave")
        out = []
        for fn in sorted(os.listdir(d)) if os.path.isdir(d) else []:
            if fn.endswith(".json"):
                try:
                    with open(os.path.join(d, fn), encoding="utf-8") as f:
                        a = json.load(f)
                except Exception:
                    continue
                if a.get("pid") == pid:
                    out.append(a)
        return out

    def new_work(self, kind):
        return {"id": uuid.uuid4().hex[:12], "title": "", "kind": kind,
                "author": self.cfg.get("author", ""), "summary": "",
                "chapters": [{"title": "", "text": ""}],
                "published": False, "updated": 0}


# ---------------------------------------------------------- site publishing
CSS = """
:root{--size:1.25rem;--bg:#fff;--fg:#111;--link:#0033cc;--panel:#eef1f6}
:root[data-theme=dark]{--bg:#111;--fg:#f2f2f2;--link:#9ec1ff;--panel:#262a33}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){--bg:#111;--fg:#f2f2f2;--link:#9ec1ff;--panel:#262a33}}
[hidden]{display:none!important}
body{font-family:Georgia,"Times New Roman",serif;font-size:var(--size);line-height:1.7;
max-width:42rem;margin:0 auto;padding:1rem;background:var(--bg);color:var(--fg)}
a{color:var(--link);text-decoration:underline;text-underline-offset:.15em}
a:focus,button:focus{outline:3px solid var(--fg);outline-offset:2px}
a:focus{background:#ffe066;color:#000}
.skip{position:absolute;left:-999px}
.skip:focus{left:.5rem;top:.5rem;background:#ffe066;color:#000;padding:.5rem;z-index:9}
header{border-bottom:2px solid var(--fg);margin-bottom:1rem}
.site-title{font-size:1.4em;font-weight:bold;margin:.5rem 0}
nav ul{list-style:none;padding:0;margin:.3rem 0;display:flex;flex-wrap:wrap;gap:.3rem 1.5rem}
.tools{display:flex;flex-wrap:wrap;gap:.5rem;margin:.5rem 0 1rem}
button{font:inherit;font-size:.8em;min-height:44px;min-width:44px;padding:.3rem .9rem;
border:2px solid var(--fg);border-radius:.4rem;background:var(--panel);color:var(--fg);cursor:pointer}
h1,h2{line-height:1.3}li{margin:.4rem 0}
.meta{font-style:italic}
.link-box{background:var(--panel);padding:.5rem .8rem;border-radius:.4rem;word-break:break-all}
footer{border-top:2px solid var(--fg);margin-top:2rem;padding-top:.5rem;font-size:.9em}
.poem{white-space:pre-line}
@media print{.tools,.skip,nav,#status{display:none}}
"""

# Reading tools for everyone: bigger or smaller text, light or dark colours,
# and reading aloud with the browser's own voice. Screen reader users hear
# every change through the status message. Works without these, too.
JS = r"""
(function(){
var d=document.documentElement;
function get(k){try{return localStorage.getItem(k)}catch(e){return null}}
function put(k,v){try{localStorage.setItem(k,v)}catch(e){}}
var size=parseFloat(get("ss-size"))||1.25,theme=get("ss-theme")||"";
var st=document.getElementById("status");
function say(m){st.textContent="";setTimeout(function(){st.textContent=m},60)}
function dark(){return theme?theme==="dark":matchMedia("(prefers-color-scheme: dark)").matches}
function apply(){d.style.setProperty("--size",size+"rem");
 if(theme)d.setAttribute("data-theme",theme);else d.removeAttribute("data-theme");
 document.getElementById("theme").textContent=dark()?"Light colors":"Dark colors"}
function by(id,f){document.getElementById(id).addEventListener("click",f)}
document.getElementById("tools").hidden=false;
by("bigger",function(){size=Math.min(3,Math.round((size+0.25)*100)/100);put("ss-size",size);apply();
 say("Text size "+Math.round(size/1.25*100)+" percent")});
by("smaller",function(){size=Math.max(0.875,Math.round((size-0.25)*100)/100);put("ss-size",size);apply();
 say("Text size "+Math.round(size/1.25*100)+" percent")});
by("theme",function(){theme=dark()?"light":"dark";put("ss-theme",theme);apply();
 say(theme==="dark"?"Dark colors on":"Light colors on")});
var art=document.querySelector("article"),rb=document.getElementById("read"),sb=document.getElementById("stop");
if(art&&window.speechSynthesis){
 rb.hidden=false;
 by("read",function(){speechSynthesis.cancel();
  var parts=art.querySelectorAll("h1,h2,p,.poem");
  for(var i=0;i<parts.length;i++){var t=parts[i].textContent.trim();
   if(t)speechSynthesis.speak(new SpeechSynthesisUtterance(t))}
  rb.hidden=true;sb.hidden=false;sb.focus();
  var u=new SpeechSynthesisUtterance(" ");u.onend=function(){rb.hidden=false;sb.hidden=true};
  speechSynthesis.speak(u)});
 by("stop",function(){speechSynthesis.cancel();sb.hidden=true;rb.hidden=false;rb.focus();say("Reading stopped")});
}
apply();
})();
"""


def page(title, body, site_title, home="index.html", nav=(), description=""):
    links = "".join(f"<li><a href=\"{html.escape(h)}\">{html.escape(t)}</a></li>" for t, h in nav)
    desc = html.escape(description or title)
    return (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{html.escape(title)}</title><meta name=\"description\" content=\"{desc}\">"
        f"<meta property=\"og:title\" content=\"{html.escape(title)}\">"
        f"<meta property=\"og:description\" content=\"{desc}\">"
        f"<style>{CSS}</style></head><body>"
        "<a class=\"skip\" href=\"#main\">Skip to content</a>"
        f"<header><p class=\"site-title\"><a href=\"{html.escape(home)}\">{html.escape(site_title)}</a></p>"
        + (f"<nav aria-label=\"Site\"><ul>{links}</ul></nav>" if links else "")
        + "<div class=\"tools\" id=\"tools\" role=\"group\" aria-label=\"Reading tools\" hidden>"
        "<button type=\"button\" id=\"read\" hidden>Read aloud</button>"
        "<button type=\"button\" id=\"stop\" hidden>Stop reading</button>"
        "<button type=\"button\" id=\"bigger\">Bigger text</button>"
        "<button type=\"button\" id=\"smaller\">Smaller text</button>"
        "<button type=\"button\" id=\"theme\">Dark colors</button></div>"
        "<p id=\"status\" role=\"status\" aria-live=\"polite\"></p></header>"
        f"<main id=\"main\">{body}</main>"
        "<footer><p>Made with Story Shelf, an app that blind and sighted writers can use. "
        "Every page works with screen readers and the keyboard.</p></footer>"
        f"<script>{JS}</script></body></html>")


def song_html(text):
    """A song: each [Verse] or [Chorus] line becomes a heading screen readers can jump to."""
    out, lines = [], []

    def flush():
        if lines:
            out.append("<div class=\"poem\">%s</div>" % html.escape("\n".join(lines).strip("\n")))
            lines.clear()
    for line in text.splitlines():
        m = re.fullmatch(r"\s*\[(.+?)\]\s*", line)
        if m:
            flush()
            out.append("<h3 class=\"song-part\">%s</h3>" % html.escape(m.group(1).strip()))
        else:
            lines.append(line)
    flush()
    return "".join(out)


def text_html(kind, text):
    if kind == "song":
        return song_html(text)
    if kind == "poem":
        return f"<div class=\"poem\">{html.escape(text)}</div>"
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return "".join(f"<p>{html.escape(' '.join(p.split()))}</p>" for p in paras)


def when(t, with_time=True):
    """A date (and time) in plain words, like December 15, 2026 at 2:05 PM."""
    lt = time.localtime(t)
    day = "%s %d, %d" % (time.strftime("%B", lt), lt.tm_mday, lt.tm_year)
    if not with_time:
        return day
    return "%s at %d:%02d %s" % (day, (lt.tm_hour % 12) or 12, lt.tm_min, "AM" if lt.tm_hour < 12 else "PM")


def author_name(w):
    return (w.get("author") or "").strip() or "Anonymous"


def author_slug(name):
    """Turn an author's name into the part of their website link, like carol-ann-weeks."""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:60].strip("-")
    return s or "anonymous"


# Where each person's published works go. Each person chooses for themselves.
SITE_CHOICES = [("both", "Both websites, the main one and the backup"),
                ("main", "The main website only (GitHub)"),
                ("backup", "The backup website only (Netlify)")]


def person_sites(cfg, pid):
    """Which websites this person's works go to: "main", "backup" or "both"."""
    c = ((cfg.get("people") or {}).get(pid) or {}).get("sites")
    return c if c in ("main", "backup", "both") else "both"


def goes_to(cfg, w, where):
    """True when this work belongs on the "main" or the "backup" website."""
    return person_sites(cfg, w.get("owner")) in (where, "both")


def author_site_url(store, name):
    """The link to an author's own website, with their name in it, like
    https://carol-weeks.github.io/carol-ann-weeks-stories/. Returns (link, is_online).
    Before the first upload the link is a guess based on the library link, or None."""
    slug = author_slug(name)
    info = store.cfg.get("author_sites", {}).get(slug)
    if info:
        return info["url"], True
    lib = store.cfg.get("online_url") or ""
    if lib:
        return lib.rstrip("/").rsplit("/", 1)[0] + "/%s-stories/" % slug, False
    return None, False


def work_page(w, site_title, nav, author_link):
    t = html.escape(w["title"])
    name = html.escape(author_name(w))
    words = sum(word_count(c["text"]) for c in w["chapters"])
    minutes = max(1, round(words / 200))
    b = [f"<article><h1>{t}</h1>",
         f"<p class=\"meta\">{KINDS[w['kind']]} by <a href=\"{html.escape(author_link)}\">{name}</a>. "
         f"{words} words, about {minutes} minute{'s' if minutes != 1 else ''} to read."
         + (f" Published on {when(w['published_at'], False)}." if w.get("published_at") else "")
         + "</p>"]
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
    b.append("</article><p><a href=\"index.html\">Back to all works</a></p>")
    desc = w.get("summary") or "%s by %s" % (w["title"], author_name(w))
    return page("%s by %s" % (w["title"], author_name(w)), "".join(b), site_title, nav=nav,
                description=desc)


def works_list(pub, link_author=None):
    b = []
    for kind in KINDS:
        items = [w for w in pub if w["kind"] == kind]
        if items:
            b.append(f"<section><h2>{PLURAL[kind]}</h2><ul>")
            for w in items:
                by = html.escape(author_name(w))
                if link_author:
                    by = f"<a href=\"{html.escape(link_author(w))}\">{by}</a>"
                date = (", published %s" % when(w["published_at"], False)) if w.get("published_at") else ""
                b.append(f"<li><a href=\"work-{w['id']}.html\">{html.escape(w['title'])}</a>"
                         f" by {by}{date}</li>")
            b.append("</ul></section>")
    return b


def write_site(folder, pages, works, title):
    """Write a site folder from scratch: index.html, one page per work and works.json."""
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    for fn, text in pages.items():
        with open(os.path.join(folder, fn), "w", encoding="utf-8") as f:
            f.write(text)
    with open(os.path.join(folder, "works.json"), "w", encoding="utf-8") as f:
        json.dump({"library": title, "works": works}, f, ensure_ascii=False, indent=1)


def build_site(store):
    """Build the whole library in the website folder, plus one site for each author
    in its authors/<name> folder. Online, each author's site gets its own link."""
    site = store.cfg["site_dir"]
    os.makedirs(site, exist_ok=True)
    where = getattr(store, "where", "main")
    pub = [w for w in store.all() if w.get("published") and goes_to(store.cfg, w, where)]
    lt = store.cfg["library_title"]
    lib_url = store.cfg.get("online_url") or ""
    known = store.cfg.setdefault("author_sites", {})
    authors = {}
    for w in pub:
        authors.setdefault(author_slug(author_name(w)), []).append(w)
    for slug, info in known.items():
        authors.setdefault(slug, [])

    def name_of(slug):
        return author_name(authors[slug][0]) if authors[slug] else known[slug].get("name", slug)

    def link_of(slug):
        return (known.get(slug) or {}).get("url") or "authors/%s/index.html" % slug

    # one site for each author
    adir = os.path.join(site, "authors")
    os.makedirs(adir, exist_ok=True)
    for slug, works in authors.items():
        name = name_of(slug)
        st = "%s's Stories" % name
        own = (known.get(slug) or {}).get("url")
        nav = [("%s's works" % name, "index.html")]
        nav.append(("The whole library", lib_url or "../../index.html"))
        pages = {"work-%s.html" % w["id"]: work_page(w, st, nav, "index.html") for w in works}
        b = [f"<h1>{html.escape(st)}</h1>"]
        if works:
            b.append(f"<p>{len(works)} published work{'s' if len(works) != 1 else ''} by "
                     f"{html.escape(name)}. Choose a title to read it.</p>")
            b += works_list(works)
        else:
            b.append("<p>No works are published here right now. Please come back later.</p>")
            bk = (store.cfg.get("backup") or {}).get("url")
            if where == "main" and bk:
                b.append("<p>Some writers publish only on the backup website: "
                         f"<a href=\"{html.escape(bk)}\">{html.escape(bk)}</a></p>")
        if own:
            b.append("<h2>Share this page</h2><p>The link to these works is:</p>"
                     f"<p class=\"link-box\">{html.escape(own)}</p>")
        pages["index.html"] = page(st, "".join(b), st, nav=nav,
                                   description="Stories, poems, novels and songs by %s" % name)
        write_site(os.path.join(adir, slug), pages, works, st)
    for fn in os.listdir(adir):
        if fn not in authors:
            shutil.rmtree(os.path.join(adir, fn), ignore_errors=True)

    # the whole library
    for fn in os.listdir(site):
        if fn.startswith("work-") and fn.endswith(".html"):
            os.remove(os.path.join(site, fn))
    nav = [("All works", "index.html")]
    for w in pub:
        with open(os.path.join(site, "work-%s.html" % w["id"]), "w", encoding="utf-8") as f:
            f.write(work_page(w, lt, nav, link_of(author_slug(author_name(w)))))
    b = [f"<h1>{html.escape(lt)}</h1>",
         f"<p>{len(pub)} published works. Choose a title to read it, "
         "or choose an author to visit their own page.</p>"]
    with_works = [s for s in authors if authors[s]]
    if with_works:
        b.append("<section><h2>Authors</h2><ul>")
        for slug in sorted(with_works, key=lambda s: name_of(s).lower()):
            n = len(authors[slug])
            b.append(f"<li><a href=\"{html.escape(link_of(slug))}\">{html.escape(name_of(slug))}</a>, "
                     f"{n} work{'s' if n != 1 else ''}</li>")
        b.append("</ul></section>")
    recent = sorted((w for w in pub if w.get("published_at")), key=lambda w: -w["published_at"])[:10]
    if recent:
        b.append("<section><h2>Recently published</h2><ol>")
        for w in recent:
            slug = author_slug(author_name(w))
            b.append(f"<li><a href=\"work-{w['id']}.html\">{html.escape(w['title'])}</a> by "
                     f"<a href=\"{html.escape(link_of(slug))}\">{html.escape(name_of(slug))}</a>, "
                     f"{when(w['published_at'], False)}</li>")
        b.append("</ol></section>")
    b += works_list(pub, lambda w: link_of(author_slug(author_name(w))))
    with open(os.path.join(site, "index.html"), "w", encoding="utf-8") as f:
        f.write(page(lt, "".join(b), lt, nav=nav, description="Stories, poems, novels and songs"))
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


def _upload(full, src, work, author, description):
    """Make the GitHub repository `full` hold exactly the files in `src`, served by GitHub Pages."""
    if not os.path.isdir(os.path.join(work, ".git")):
        shutil.rmtree(work, ignore_errors=True)
        if _run(["gh", "repo", "view", full], check=False).returncode != 0:
            _run(["gh", "repo", "create", full, "--public", "--description", description])
        os.makedirs(work)
        _run(["git", "init", "-q", "-b", "main"], cwd=work)
        _run(["git", "remote", "add", "origin", "https://github.com/%s.git" % full], cwd=work)
        _run(["git", "pull", "-q", "origin", "main"], cwd=work, check=False)
    _run(["git", "config", "user.name", author], cwd=work)
    _run(["git", "config", "user.email", NOREPLY], cwd=work)
    for fn in os.listdir(work):
        if fn != ".git":
            p = os.path.join(work, fn)
            shutil.rmtree(p) if os.path.isdir(p) else os.remove(p)
    shutil.copytree(src, work, dirs_exist_ok=True)
    open(os.path.join(work, ".nojekyll"), "w").close()
    _run(["git", "add", "-A"], cwd=work)
    if _run(["git", "diff", "--cached", "--quiet"], cwd=work, check=False).returncode != 0:
        _run(["git", "commit", "-q", "-m", "Update the website"], cwd=work)
    _run(["git", "push", "-q", "-u", "origin", "main"], cwd=work)
    if _run(["gh", "api", "repos/%s/pages" % full], check=False).returncode != 0:
        _run(["gh", "api", "-X", "POST", "repos/%s/pages" % full,
              "-f", "source[branch]=main", "-f", "source[path]=/"])


def publish_online(store):
    """Put the whole library and each author's own site on free GitHub Pages.
    Returns the library link. Each author's link is in cfg["author_sites"]."""
    for tool in ("git", "gh"):
        if not shutil.which(tool):
            raise RuntimeError("The %s program is missing, so the website cannot be uploaded." % tool)
    owner = _run(["gh", "api", "user", "-q", ".login"]).stdout.strip()
    repo = store.cfg.get("online_repo") or "storyshelf-library"
    base = "https://%s.github.io/" % owner.lower()
    store.cfg["online_url"] = base + repo + "/"
    sites = store.cfg.setdefault("author_sites", {})
    for w in store.all():
        if w.get("published") and goes_to(store.cfg, w, "main"):
            name = author_name(w)
            slug = author_slug(name)
            sites[slug] = {"name": name, "url": base + slug + "-stories/"}
    for pid, p in store.people().items():
        name = (p.get("name") or "").strip()
        if name and person_sites(store.cfg, pid) != "backup" and author_slug(name) not in sites:
            sites[author_slug(name)] = {"name": name, "url": base + author_slug(name) + "-stories/"}
    store.save_cfg()
    build_site(store)
    site = store.cfg["site_dir"]
    me = store.cfg.get("author") or owner
    _upload("%s/%s" % (owner, repo), site, os.path.join(store.root, "online"), me,
            "Stories, poems and novels published with Story Shelf")
    for slug, info in sites.items():
        _upload("%s/%s-stories" % (owner, slug), os.path.join(site, "authors", slug),
                os.path.join(store.root, "online-authors", slug), info["name"],
                "Stories, poems and novels by %s, published with Story Shelf" % info["name"])
    return store.cfg["online_url"]


# ------------------------------------------------- the backup website
# A second copy of the whole library on Netlify (free), so the works can
# still be read if GitHub Pages is down. Netlify was chosen because making
# the account is blind friendly: "Sign up with GitHub" is one button, with no
# picture puzzle (CAPTCHA), and every Story Shelf writer already has GitHub
# for the main website. Story Shelf makes the Netlify site itself, so the
# person only pastes one key. The key stays in config.json on this computer.
# Backups set up earlier on Neocities keep working ("service": "neocities").
NEOCITIES = "https://neocities.org/api/"
NETLIFY = "https://api.netlify.com/api/v1/"
NETLIFY_SIGNUP = "https://app.netlify.com/signup"
NETLIFY_TOKENS = "https://app.netlify.com/user/applications#personal-access-tokens"


class _BackupStore:
    """The same works, built as one site that links only to itself. It holds only
    the works of people who chose the backup website or both websites."""
    where = "backup"

    def __init__(self, store, folder):
        self._store = store
        self.cfg = {k: v for k, v in store.cfg.items() if k not in ("online_url", "author_sites")}
        self.cfg["site_dir"] = folder

    def all(self):
        return self._store.all()


def _neocities(key, call, data=None, files=None):
    """One Neocities API call. files: {path on the site: local file}."""
    headers = {"Authorization": "Bearer " + key, "User-Agent": "StoryShelf"}
    body = None
    if files:
        boundary = uuid.uuid4().hex
        parts = []
        for name, local in files.items():
            with open(local, "rb") as f:
                content = f.read()
            parts.append(("--%s\r\nContent-Disposition: form-data; name=\"%s\"; filename=\"%s\"\r\n"
                          "Content-Type: application/octet-stream\r\n\r\n"
                          % (boundary, name, os.path.basename(name))).encode() + content + b"\r\n")
        body = b"".join(parts) + ("--%s--\r\n" % boundary).encode()
        headers["Content-Type"] = "multipart/form-data; boundary=" + boundary
    elif data is not None:
        body = urllib.parse.urlencode(data, doseq=True).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(NEOCITIES + call, data=body, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            answer = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            answer = json.load(e)
        except ValueError:
            raise RuntimeError("Neocities answered %s" % e.code)
    except OSError as e:
        raise RuntimeError("Could not reach Neocities: %s" % e)
    if answer.get("result") != "success":
        raise RuntimeError(answer.get("message") or "Neocities said no")
    return answer


def backup_check_key(key):
    """Returns the backup website's link for this Neocities API key."""
    name = _neocities(key, "info")["info"]["sitename"]
    return "https://%s.neocities.org/" % name


class NetlifyError(RuntimeError):
    def __init__(self, text, code=None):
        super().__init__(text)
        self.code = code


def _netlify(token, call, method="GET", data=None, body=None, kind=None):
    """One Netlify API call. data is sent as JSON, body as raw bytes of kind."""
    headers = {"Authorization": "Bearer " + token, "User-Agent": "StoryShelf"}
    if data is not None:
        body, kind = json.dumps(data).encode(), "application/json"
    if kind:
        headers["Content-Type"] = kind
    req = urllib.request.Request(NETLIFY + call, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e)
            msg = msg.get("message") or msg.get("errors") or msg
        except ValueError:
            msg = ""
        if e.code == 401:
            raise NetlifyError("Netlify did not accept the key. Check that you copied all of it.", 401)
        raise NetlifyError("Netlify answered %s %s" % (e.code, msg), e.code)
    except OSError as e:
        raise NetlifyError("Could not reach Netlify: %s" % e)
    return json.loads(raw) if raw.strip() else {}


def netlify_name_ok(name):
    """Netlify site names: small letters, numbers and dashes, 3 to 63 long."""
    return bool(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{1,61}[a-z0-9])", name or ""))


def netlify_setup(token, name):
    """Checks the key, then finds this person's site with that name, or makes it.
    Returns the "backup" settings to save."""
    _netlify(token, "user")
    site = None
    try:
        site = _netlify(token, "sites/%s.netlify.app" % name)
    except NetlifyError as e:
        if e.code not in (403, 404):
            raise
    if not site or not site.get("id"):
        try:
            site = _netlify(token, "sites", "POST", {"name": name})
        except NetlifyError as e:
            if e.code == 422:
                raise NetlifyError("Someone else already has the name %s on Netlify. "
                                   "Type a different website name." % name, 422)
            raise
    url = site.get("ssl_url") or site.get("url") or "https://%s.netlify.app" % name
    return {"service": "netlify", "key": token, "site_id": site["id"],
            "name": site.get("name") or name, "url": url.rstrip("/") + "/"}


def _zip_folder(folder):
    import io
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for top, _dirs, names in os.walk(folder):
            for fn in sorted(names):
                full = os.path.join(top, fn)
                z.write(full, os.path.relpath(full, folder).replace(os.sep, "/"))
    return buf.getvalue()


def publish_backup(store):
    """Builds the whole library as one site and makes the Neocities site hold
    exactly those files. Returns the backup website's link."""
    b = store.cfg.get("backup") or {}
    key = b.get("key")
    if not key:
        raise RuntimeError("The backup website is not set up yet.")
    folder = os.path.join(store.root, "backup-site")
    shutil.rmtree(folder, ignore_errors=True)
    build_site(_BackupStore(store, folder))
    if b.get("service") == "netlify":
        # One upload holds the whole site, so works that left are gone too.
        _netlify(key, "sites/%s/deploys" % b["site_id"], "POST",
                 body=_zip_folder(folder), kind="application/zip")
        return b["url"]
    local = {}
    for top, _dirs, names in os.walk(folder):
        for fn in names:
            full = os.path.join(top, fn)
            local[os.path.relpath(full, folder).replace(os.sep, "/")] = full
    remote = [f["path"] for f in _neocities(key, "list")["files"] if not f.get("is_directory")]
    items = sorted(local.items())
    for i in range(0, len(items), 20):
        _neocities(key, "upload", files=dict(items[i:i + 20]))
    gone = [p for p in remote if p not in local and p != "index.html"]
    if gone:
        _neocities(key, "delete", data={"filenames[]": gone})
    return b.get("url") or backup_check_key(key)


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
# ------------------------------------------------------------ spelling help
_speller = None


def speller():
    """Spell Buddy's spelling engine and word store, loaded the first time they are needed."""
    global _speller
    if _speller is None:
        import spell_buddy
        store = spell_buddy.Store()
        engine = spell_buddy.SpellEngine()
        engine.personal = {w.lower() for w in store.personal}
        _speller = (spell_buddy, engine, store)
    return _speller


class SpellCheck(Gtk.Dialog):
    """Goes through a text one doubtful word at a time, using Spell Buddy.
    Words you change are added to Spell Buddy's My Words so you can practise them."""

    def __init__(self, parent, textview):
        super().__init__(title="Check spelling", transient_for=parent, modal=True)
        self.sb, self.engine, self.sbstore = speller()
        self.tv, self.buf = textview, textview.get_buffer()
        self.pos, self.word, self.changes, self.ignore, self.always = 0, None, 0, set(), {}
        self.set_default_size(560, 460)
        area = self.get_content_area()
        area.set_spacing(6)
        area.set_border_width(10)
        self.head = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.spelled = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.context = Gtk.Label(xalign=0, wrap=True, selectable=True, max_width_chars=60)
        for w in (self.head, self.spelled, self.context):
            area.add(w)
        self.model = Gtk.ListStore(str)
        self.sugg = Gtk.TreeView(model=self.model, headers_visible=False)
        self.sugg.append_column(Gtk.TreeViewColumn("Suggestion", Gtk.CellRendererText(), text=0))
        self.sugg.get_selection().connect("changed", self.on_pick)
        self.sugg.connect("row-activated", lambda *a: self.change())
        set_name(self.sugg, "Suggestions", "Choose a word, then press Enter or Change.")
        area.add(labelled("_Suggestions:", self.sugg))
        sw = Gtk.ScrolledWindow(min_content_height=130)
        sw.add(self.sugg)
        area.pack_start(sw, True, True, 0)
        self.entry = Gtk.Entry(hexpand=True, activates_default=False)
        self.entry.connect("activate", lambda e: self.change())
        set_name(self.entry, "Change to", "Type the right spelling yourself, or choose a suggestion.")
        area.add(labelled("Change _to:", self.entry))
        area.add(self.entry)
        grid = Gtk.Grid(column_spacing=6, row_spacing=6)
        area.add(grid)
        for i, (label, fn) in enumerate([("_Change", self.change), ("Change A_ll", lambda: self.change(True)),
                                         ("_Ignore", self.skip), ("Ignore Al_ways", lambda: self.skip(True)),
                                         ("_Add to My Dictionary", self.add_word),
                                         ("_Hear Spelling", self.hear)]):
            b = Gtk.Button.new_with_mnemonic(label)
            b.connect("clicked", lambda b, f=fn: f())
            grid.attach(b, i % 3, i // 3, 1, 1)
        self.add_button("Sto_p Checking", Gtk.ResponseType.CLOSE)
        self.info = ("Dictionary: %s." % self.engine.backend
                     + (" Only common mistakes can be found, because no full dictionary was found."
                        if self.engine.limited else ""))
        area.show_all()
        self.connect("destroy", lambda d: self.sb.app_voices.stop_all())
        self.ok = self.next_word()

    def text(self):
        return self.buf.get_text(self.buf.get_start_iter(), self.buf.get_end_iter(), True)

    def next_word(self):
        text = self.text()
        for m in self.sb.WORD_RE.finditer(text, self.pos):
            w = m.group(0)
            if self.sb.should_skip(text, m.start(), m.end()) or w.lower() in self.ignore \
                    or self.engine.is_correct(w):
                continue
            if w.lower() in self.always:
                self.replace(m.start(), m.end(), self.sb.match_case(w, self.always[w.lower()]))
                continue
            self.show(text, m.start(), m.end())
            return True
        return False

    def show(self, text, start, end):
        self.word, self.start, self.end = text[start:end], start, end
        s, e = self.buf.get_iter_at_offset(start), self.buf.get_iter_at_offset(end)
        self.buf.select_range(s, e)
        self.tv.scroll_to_iter(s, 0.2, False, 0, 0)
        a, b = max(0, text.rfind("\n", 0, start) + 1), text.find("\n", end)
        line = text[a:b if b >= 0 else len(text)].strip()
        if len(line) > 200:
            i = line.find(self.word)
            line = "..." + line[max(0, i - 90):i + len(self.word) + 90] + "..."
        sugg = self.engine.suggestions(self.word)
        self.head.set_text("This word may be spelled wrong: %s" % self.word)
        self.spelled.set_text("It is spelled: %s." % self.sb.spell_out(self.word))
        self.context.set_text("In: %s" % line)
        self.model.clear()
        for x in sugg:
            self.model.append([x])
        self.entry.set_text(sugg[0] if sugg else self.word)
        desc = ("%s may be spelled wrong. Suggestions: %s." % (self.word, ", ".join(sugg))
                if sugg else "%s may be spelled wrong. There are no suggestions." % self.word)
        set_name(self.sugg, "Suggestions", desc)
        if sugg:
            self.sugg.set_cursor(Gtk.TreePath(0))
            self.sugg.grab_focus()
        else:
            self.entry.grab_focus()

    def on_pick(self, sel):
        model, it = sel.get_selected()
        if it:
            self.entry.set_text(model[it][0])

    def replace(self, start, end, new):
        s, e = self.buf.get_iter_at_offset(start), self.buf.get_iter_at_offset(end)
        self.buf.delete(s, e)
        self.buf.insert(self.buf.get_iter_at_offset(start), new)
        self.pos = start + len(new)
        self.changes += 1

    def change(self, everywhere=False):
        new = self.entry.get_text().strip()
        if not new or self.word is None:
            return
        if new != self.word:
            text = self.text()
            a, b = max(0, text.rfind("\n", 0, self.start) + 1), text.find("\n", self.end)
            ctx = text[a:b if b >= 0 else len(text)].strip()
            ctx = ctx[:self.start - a] + new + ctx[self.end - a:]
            self.sbstore.record_miss(new, ctx if len(ctx) <= 160 else "")
            if everywhere:
                self.always[self.word.lower()] = new
            self.replace(self.start, self.end, new)
        else:
            self.pos = self.end
        self.advance()

    def skip(self, always=False):
        if always:
            self.ignore.add(self.word.lower())
        self.pos = self.end
        self.advance()

    def add_word(self):
        w = self.word
        if w.lower() not in {x.lower() for x in self.sbstore.personal}:
            self.sbstore.personal.append(w)
            self.sbstore.save()
        self.engine.personal.add(w.lower())
        self.skip()

    def hear(self):
        w = self.entry.get_text().strip() or self.word
        self.sb.app_voices.start("%s. %s" % (w, self.sb.spell_out(w)))

    def advance(self):
        if not self.next_word():
            self.finish()

    def finish(self):
        self.word = None
        n = self.changes
        message(self, "The spelling check is finished. %s The words you changed are in Spell Buddy's "
                      "My Words, so you can practise them in Spell Buddy." %
                ("No changes were made." if n == 0 else "%d change%s made." % (n, " was" if n == 1 else "s were")))
        self.response(Gtk.ResponseType.CLOSE)


def open_spell_buddy(parent):
    """Open the full Spell Buddy app (Write, Practise, My Words, Settings) in its own window."""
    here = os.path.dirname(os.path.abspath(__file__))
    own = os.path.join(here, "spell-buddy")  # installed next to storyshelf by default.nix
    cmd = [own] if os.access(own, os.X_OK) else [sys.executable, os.path.join(here, "spell_buddy.py")]
    try:
        subprocess.Popen(cmd, start_new_session=True)
    except OSError as e:
        message(parent, "Could not open Spell Buddy: %s" % e, Gtk.MessageType.ERROR)


def open_typing(parent, wid=None, page=None, person=""):
    """Open Training For Writers at one work, or at one step of the guide, for the person who is signed in."""
    name = "training-for-writers-with-sona"
    prog = shutil.which(name) or shutil.which(name, path=os.path.expanduser("~/.nix-profile/bin"))
    if not prog:
        message(parent, "Training For Writers is not installed on this computer. "
                        "It is the training guide of Story Shelf: talking lessons in typing, spelling "
                        "and writing. You can still read the short guide for each step here.")
        return False
    try:
        subprocess.Popen([prog] + (["--work", wid] if wid else []) + (["--open", page] if page else [])
                         + (["--learner", person] if person else []), start_new_session=True)
        return True
    except OSError as e:
        message(parent, "Could not open Training For Writers: %s" % e, Gtk.MessageType.ERROR)
        return False


# The training guide: step, what Training For Writers calls it, how many lessons
# there are, the start of its lines in the progress file, and the guide itself.
GUIDE = [
    ("Learn the keyboard", "keyboard", 100, "quiz.keyboard.",
     "When your fingers know the keys, your mind is free for the story. Learn two keys at a time. "
     "Keep your first fingers on F and J, where you can feel the small bumps. "
     "Be right first. Speed comes later by itself."),
    ("Spell with confidence", "spelling", 100, "quiz.spelling.",
     "Readers trust a writer whose words are spelled well. There are 1000 words here, from short and "
     "easy to very hard. When you write in Story Shelf, F7 checks your spelling."),
    ("Write simple sentences", "simple", 150, "quiz.simple.",
     "A simple sentence has one complete thought: The dog slept. It is the strongest tool that a writer has. "
     "Use one when something important happens."),
    ("Join thoughts: compound sentences", "compound", 150, "quiz.compound.",
     "A compound sentence joins two complete thoughts, often with a comma and a word like and, but, or so: "
     "The dog slept, but the cat did not. It shows that two things belong together."),
    ("Add detail: complex sentences", "complex", 150, "quiz.complex.",
     "A complex sentence adds a part that cannot stand alone: When the rain stopped, the dog woke up. "
     "Use one to tell when, why, or how something happened."),
    ("Longer sentences: compound-complex", "compcomplex", 150, "quiz.compcomplex.",
     "These sentences do both jobs at once. They are good for busy scenes. Do not use too many in a row. "
     "Mix long and short sentences, and your writing will have a nice rhythm."),
    ("Ask, command and exclaim", "purpose", 150, "quiz.purpose.",
     "Questions make a reader wonder. Commands sound strong. Exclamation points are like salt: a little is "
     "good, and a lot is too much."),
    ("Let people talk: quotations and lists", "special", 150, "quiz.special.",
     "Characters come to life when they speak. Learn where the quotation marks and commas go when "
     "somebody talks, and how to write lists, colons and other special punctuation."),
    ("Study little stories", "stories", 100, "story.",
     "Writers learn by reading. Listen to a story, and then answer 5 questions. Ask yourself: who is it "
     "about, what do they want, and what gets in the way?"),
    ("Study short stories", "shorts", 10, "short.",
     "A short story is about one main thing that changes. Notice how it begins, and how soon the trouble starts. "
     "Notice what the writer does not tell you."),
    ("Study poems", "poems", 35, "poem.",
     "A poem says a lot in a few words. Listen for rhyme, for rhythm, and for pictures made of words. "
     "Then write one of your own with New Poem."),
    ("Study song lyrics", "songs", 25, "song.",
     "Songs repeat their most important words in the chorus. Listen for that. When you write a song in "
     "Story Shelf, Add Verse and Add Chorus name the parts for you."),
    ("Study short novels", "novels", 71, "novel.",
     "A novel is built from chapters. Listen to how each chapter ends, and why you want to hear the next one. "
     "Try to end your own chapters that way."),
    ("Practice with your own writing", "shelf", 0, "shelf.",
     "Hear your own works read aloud, answer questions about them, and type them again. Hearing your "
     "writing is one of the best ways to find what you want to change. Nothing you wrote is changed there."),
    ("Write something new", "write", 0, "",
     "Now use what you learned. Start with one person who wants something. Write without stopping, "
     "and fix it later. This step opens a new story here in Story Shelf."),
]


class Training:
    """What a person has done in Training For Writers. This only reads its files."""

    def __init__(self):
        self.root = os.path.join(GLib.get_user_data_dir(), "SonaGroop", "TrainingForWritersWithSona")

    def lines(self, *path):
        try:
            with open(os.path.join(self.root, *path), encoding="utf-8", errors="replace") as f:
                return f.read().splitlines()
        except OSError:
            return []

    def progress(self, name):
        """The numbers that are kept for a person, or {} when there are none yet."""
        name = " ".join(name.split())[:30].strip()
        for ln in self.lines("storyshelf_names.txt"):
            a, _, b = ln.partition("\t")
            if a == name and b:
                name = b.strip()
        safe = "".join(c if re.match(r"[A-Za-z0-9-]", c) else "_" if c in " _" else "" for c in name) or "learner"
        folder = next((d for d in self.folders() if d.lower() == safe.lower()), "")
        out = {}
        for ln in self.lines("learners", folder, "progress.txt") if folder else []:
            k, _, v = ln.partition("=")
            if v.strip().isdigit():
                out[k] = int(v)
        return out

    def folders(self):
        try:
            return os.listdir(os.path.join(self.root, "learners"))
        except OSError:
            return []

    @staticmethod
    def done(progress, start):
        """How many lessons of one step are finished."""
        return sum(1 for k, v in progress.items()
                   if v > 0 and start and k.startswith(start) and k[len(start):].isdigit())


def work_key(w):
    return json.dumps([w["title"].strip(), w.get("summary", "").strip(), w["kind"],
                       [[c["title"].strip(), c["text"]] for c in w["chapters"]]])


class Editor(Gtk.Dialog):
    def __init__(self, parent, work, store=None, pid=None, draft=None):
        super().__init__(title="Writing: " + (work["title"] or "New " + KINDS[work["kind"]]),
                         transient_for=parent, modal=True)
        self.store, self.pid = store, pid
        self.orig = work_key(work)
        work = draft or work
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
        set_name(self.author_e, "Author", "Type the author's name for this work, such as your own "
                 "name or a pen name. It starts with the name of the person who is signed in. "
                 "The work is published under this name, on that author's own website.")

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
        self.songbox = Gtk.Box(spacing=6)
        verse_b = Gtk.Button.new_with_mnemonic("Add V_erse")
        chorus_b = Gtk.Button.new_with_mnemonic("Add Ch_orus")
        bridge_b = Gtk.Button.new_with_mnemonic("Add Bri_dge")
        verse_b.connect("clicked", lambda b: self.add_part("Verse"))
        chorus_b.connect("clicked", lambda b: self.add_part("Chorus"))
        bridge_b.connect("clicked", lambda b: self.add_part("Bridge"))
        for b in (verse_b, chorus_b, bridge_b):
            self.songbox.pack_start(b, False, False, 0)
        area.pack_start(self.songbox, False, False, 0)
        self.tv = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD, left_margin=8, right_margin=8,
                               accepts_tab=False)
        self.body_label.set_mnemonic_widget(self.tv)
        set_name(self.tv, "Text", "Write your work here. Blank lines start new paragraphs.")
        sw = Gtk.ScrolledWindow()
        sw.add(self.tv)
        area.pack_start(sw, True, True, 0)
        srow = Gtk.Box(spacing=6)
        spell_b = Gtk.Button.new_with_mnemonic("Check Spe_lling (F7)")
        spell_b.connect("clicked", lambda b: self.check_spelling())
        buddy_b = Gtk.Button.new_with_mnemonic("Open Spell _Buddy")
        buddy_b.connect("clicked", lambda b: open_spell_buddy(self))
        srow.pack_start(spell_b, False, False, 0)
        srow.pack_start(buddy_b, False, False, 0)
        area.pack_start(srow, False, False, 0)
        self.connect("key-press-event", self.on_key)
        self.save_l = Gtk.Label(xalign=0, wrap=True,
                                label="Your writing is saved automatically every 30 seconds, "
                                      "so nothing is lost if the computer stops.")
        area.pack_start(self.save_l, False, False, 0)
        area.show_all()
        self.songbox.set_no_show_all(True)
        if store and pid:
            self.timer = GLib.timeout_add_seconds(30, self.autosave_tick)
            self.connect("destroy", lambda d: GLib.source_remove(self.timer))
        self.refresh_combo()
        self.load_chapter(0)
        self.on_kind(self.kind_c)
        self.title_e.grab_focus()
        self.last_auto = work_key(self.snapshot())

    def on_key(self, w, ev):
        if ev.keyval == Gdk.KEY_F7:
            self.check_spelling()
            return True
        return False

    def check_spelling(self):
        """Check the text being written (in a novel, the chapter you are on) with Spell Buddy."""
        try:
            dlg = SpellCheck(self, self.tv)
        except Exception as e:
            message(self, "Spell Buddy could not start: %s" % e, Gtk.MessageType.ERROR)
            return
        if not dlg.ok:
            dlg.destroy()
            message(self, "No spelling mistakes were found%s. %s" % (
                " in this chapter" if self.kind_c.get_active_id() == "novel" else "", dlg.info))
            self.tv.grab_focus()
            return
        dlg.run()
        dlg.destroy()
        self.tv.grab_focus()

    def snapshot(self):
        """The writing as it is now, without changing anything."""
        self.store_chapter()
        w = copy.deepcopy(self.work)
        w["title"] = self.title_e.get_text()
        w["summary"] = self.sum_e.get_text()
        w["kind"] = self.kind_c.get_active_id()
        return w

    def autosave_tick(self):
        snap = self.snapshot()
        key = work_key(snap)
        if key != self.last_auto:
            self.store.autosave(snap, self.pid)
            self.last_auto = key
            self.save_l.set_text("Your writing is saved automatically every 30 seconds. "
                                 "Last saved copy: %s." % when(time.time()))
        return True

    def on_kind(self, combo):
        kind = combo.get_active_id()
        self.chapbox.set_visible(kind == "novel")
        self.songbox.set_visible(kind == "song")
        if kind == "song":
            self.body_label.set_text_with_mnemonic("Ly_rics:")
            set_name(self.tv, "Lyrics", SONG_HELP)
        else:
            self.body_label.set_text_with_mnemonic("Te_xt:")
            set_name(self.tv, "Text", "Write your work here. Blank lines start new paragraphs.")

    def add_part(self, part):
        """Puts a [Verse 2], [Chorus] or [Bridge] line at the end of the lyrics."""
        buf = self.tv.get_buffer()
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)
        if part == "Verse":
            n = len(re.findall(r"(?im)^\s*\[verse\b", text)) + 1
            part = "Verse %d" % n
        end = buf.get_end_iter()
        lead = "" if not text.strip() else ("\n" if text.endswith("\n\n") else
                                            "\n\n" if not text.endswith("\n") else "\n")
        buf.insert(end, "%s[%s]\n" % (lead, part))
        buf.place_cursor(buf.get_end_iter())
        self.tv.grab_focus()
        self.save_l.set_text("Added %s. Type its words, one line of the song on each line." % part)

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
                if work_key(self.snapshot()) != self.orig and not confirm(
                        self, "Close without saving? The changes you made will be lost."):
                    continue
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
class SignIn(Gtk.Dialog):
    NEW = "new"

    def __init__(self, parent, store):
        super().__init__(title="Sign in to Story Shelf", transient_for=parent, modal=True)
        self.store = store
        self.add_button("_Quit", Gtk.ResponseType.CANCEL)
        self.add_button("_Sign In", Gtk.ResponseType.ACCEPT)
        self.set_default_response(Gtk.ResponseType.ACCEPT)
        area = self.get_content_area()
        area.set_spacing(8)
        area.set_border_width(10)
        area.add(Gtk.Label(xalign=0, wrap=True, max_width_chars=60, label=(
            "Who is writing today? Each person has their own works and their own website. "
            "Story Shelf keeps a log of who signs in, saves and publishes, and when.")))
        grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        area.add(grid)
        self.who = Gtk.ComboBoxText()
        people = store.people()
        for pid in sorted(people, key=lambda k: people[k]["name"].lower()):
            self.who.append(pid, people[pid]["name"])
        self.who.append(self.NEW, "Someone new")
        self.name_e = Gtk.Entry(hexpand=True, activates_default=True)
        self.pin_e = Gtk.Entry(hexpand=True, activates_default=True, visibility=False,
                               input_purpose=Gtk.InputPurpose.PIN)
        self.name_l = labelled("Your _name:", self.name_e)
        self.pin_l = labelled("_PIN:", self.pin_e)
        for r, (lab, w, name) in enumerate([(labelled("_Who are you:", self.who), self.who, "Who are you"),
                                            (self.name_l, self.name_e, "Your name"),
                                            (self.pin_l, self.pin_e, "PIN")]):
            grid.attach(lab, 0, r, 1, 1)
            grid.attach(w, 1, r, 1, 1)
            set_name(w, name)
        area.show_all()
        self.who.connect("changed", self.on_who)
        last = store.cfg.get("last_person")
        self.who.set_active_id(last if last in people else (self.NEW if not people else None))
        if self.who.get_active() < 0:
            self.who.set_active(0)
        self.on_who(self.who)

    def on_who(self, combo):
        new = combo.get_active_id() == self.NEW
        self.name_l.set_visible(new)
        self.name_e.set_visible(new)
        has_pin = new or self.store.has_pin(combo.get_active_id())
        self.pin_l.set_visible(has_pin)
        self.pin_e.set_visible(has_pin)
        self.pin_l.set_text_with_mnemonic("Choose a _PIN, or leave it empty:" if new else "Your _PIN:")
        set_name(self.pin_e, "PIN, at least 4 numbers. Leave it empty if you do not want one."
                 if new else "Your PIN")
        self.pin_e.set_text("")

    def run_valid(self):
        """Returns the id of the person who signed in, or None to quit."""
        while True:
            if self.run() != Gtk.ResponseType.ACCEPT:
                return None
            pid, pin = self.who.get_active_id(), self.pin_e.get_text().strip()
            if pid == self.NEW:
                name = " ".join(self.name_e.get_text().split())
                if not name:
                    message(self, "Please type your name.", Gtk.MessageType.WARNING)
                    self.name_e.grab_focus()
                    continue
                if any(p["name"].lower() == name.lower() for p in self.store.people().values()):
                    message(self, "Someone named %s is already here. Choose that name in the "
                                  "Who are you list." % name, Gtk.MessageType.WARNING)
                    self.who.grab_focus()
                    continue
                if pin and (not pin.isdigit() or len(pin) < 4):
                    message(self, "A PIN needs at least 4 numbers. You can also leave it empty.",
                            Gtk.MessageType.WARNING)
                    self.pin_e.grab_focus()
                    continue
                pid = self.store.add_person(name, pin)
                self.store.log(name, "new person added")
                return pid
            if not self.store.check_pin(pid, pin):
                self.store.log(self.store.people()[pid]["name"], "sign-in failed, wrong PIN")
                message(self, "That PIN is not right. Please try again.", Gtk.MessageType.WARNING)
                self.pin_e.set_text("")
                self.pin_e.grab_focus()
                continue
            return pid


LOG_KINDS = {
    "signin": ("Sign-in log", {"signed in", "signed out", "sign-in failed, wrong PIN", "new person added"}),
    "publish": ("Publishing log", {"published", "unpublished", "website uploaded"}),
    "save": ("Save progress", {"created", "saved", "deleted", "recovered unsaved writing"}),
}


class LogWindow(Gtk.Dialog):
    def __init__(self, parent, store):
        super().__init__(title="Sign-in, publishing and save log", transient_for=parent, modal=True)
        self.store = store
        self.add_button("_Close", Gtk.ResponseType.CLOSE)
        self.set_default_size(760, 520)
        area = self.get_content_area()
        area.set_spacing(6)
        area.set_border_width(8)
        area.add(Gtk.Label(xalign=0, wrap=True, label=(
            "This log shows who signed in, saved and published, and when. "
            "It stays on this computer and is not put on the websites.")))
        row = Gtk.Box(spacing=6)
        area.add(row)
        self.kind_c = Gtk.ComboBoxText()
        self.kind_c.append("all", "Everything")
        for k, (label, acts) in LOG_KINDS.items():
            self.kind_c.append(k, label)
        self.kind_c.set_active(0)
        self.who_c = Gtk.ComboBoxText()
        self.who_c.append("", "Everyone")
        for name in sorted({p["name"] for p in store.people().values()}, key=str.lower):
            self.who_c.append(name, name)
        self.who_c.set_active(0)
        for lab, c, n in (("_Show:", self.kind_c, "Show"), ("_Person:", self.who_c, "Person")):
            set_name(c, n)
            row.pack_start(labelled(lab, c), False, False, 0)
            row.pack_start(c, False, False, 0)
            c.connect("changed", lambda c: self.fill())
        self.model = Gtk.ListStore(str, str, str, str)
        self.tree = Gtk.TreeView(model=self.model)
        for i, t in enumerate(("When", "Who", "What", "Work")):
            col = Gtk.TreeViewColumn(t, Gtk.CellRendererText(), text=i)
            col.set_resizable(True)
            self.tree.append_column(col)
        set_name(self.tree, "Log entries", "Newest first")
        sw = Gtk.ScrolledWindow()
        sw.add(self.tree)
        area.pack_start(sw, True, True, 0)
        self.count = Gtk.Label(xalign=0)
        area.add(self.count)
        self.fill()
        area.show_all()
        self.tree.grab_focus()

    def fill(self):
        kind, who = self.kind_c.get_active_id(), self.who_c.get_active_id()
        acts = LOG_KINDS[kind][1] if kind in LOG_KINDS else None
        self.model.clear()
        for e in reversed(self.store.read_log()):
            if (acts and e["what"] not in acts) or (who and e["who"] != who):
                continue
            self.model.append([when(e["t"]), e["who"], e["what"].capitalize(), e.get("work", "")])
        n = len(self.model)
        self.count.set_text("%d entr%s shown, newest first" % (n, "y" if n == 1 else "ies"))
        it = self.model.get_iter_first()
        if it:
            self.tree.set_cursor(self.model.get_path(it))


class Library(Gtk.ApplicationWindow):
    FILTERS = [("mine", "My works"), ("all", "Everyone's works"), ("story", "My stories"),
               ("poem", "My poems"), ("novel", "My novels"), ("song", "My songs"),
               ("published", "My published works"),
               ("draft", "My drafts")]

    def __init__(self, app):
        super().__init__(application=app, title="Story Shelf")
        self.store, self.server = Store(), Server()
        self.person, self.name = None, ""
        self.set_default_size(820, 580)
        self.accel = Gtk.AccelGroup()
        self.add_accel_group(self.accel)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.add(box)
        box.pack_start(self.build_menu(), False, False, 0)

        self.tabs = Gtk.Notebook(margin_start=8, margin_end=8)
        set_name(self.tabs, "Story Shelf tabs",
                 "Alt 1 shows My Works, Alt 2 shows My Profile and Website, Alt 3 shows My Songs, "
                 "Alt 4 shows Training For Writers. Control Page Down moves to the next tab.")
        box.pack_start(self.tabs, True, True, 0)
        works_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_top=6)
        self.tabs.append_page(works_box, Gtk.Label(label="My Works"))
        self.tabs.append_page(self.build_website_tab(), Gtk.Label(label="My Profile and Website"))
        self.tabs.append_page(self.build_songs_tab(), Gtk.Label(label="My Songs"))
        self.tabs.append_page(self.build_training_tab(), Gtk.Label(label="Training For Writers"))
        self.tabs.connect("switch-page", self.on_tab)

        row = Gtk.Box(spacing=6, margin_start=8, margin_end=8)
        works_box.pack_start(row, False, False, 0)
        self.filter_c = Gtk.ComboBoxText()
        for k, v in self.FILTERS:
            self.filter_c.append(k, v)
        self.filter_c.set_active(0)
        self.filter_c.connect("changed", lambda c: self.refresh())
        set_name(self.filter_c, "Show")
        row.pack_start(labelled("_Show:", self.filter_c), False, False, 0)
        row.pack_start(self.filter_c, False, False, 0)

        self.model = Gtk.ListStore(str, str, str, str, str, int, str)
        self.tree = Gtk.TreeView(model=self.model)
        for i, t in enumerate(("Title", "Author", "Type", "Status", "Chapters", "Last saved"), 1):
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
        works_box.pack_start(sw, True, True, 0)

        bar = Gtk.Box(spacing=6, margin_start=8, margin_end=8, margin_bottom=6)
        works_box.pack_start(bar, False, False, 0)
        for label, fn in [("New _Story", lambda b: self.new("story")),
                          ("New P_oem", lambda b: self.new("poem")),
                          ("New N_ovel", lambda b: self.new("novel")),
                          ("New Son_g", lambda b: self.new("song")),
                          ("_Read", lambda b: self.read()),
                          ("_Edit", lambda b: self.edit()),
                          ("_Publish or Unpublish", lambda b: self.toggle_publish()),
                          ("_Delete", lambda b: self.delete())]:
            b = Gtk.Button.new_with_mnemonic(label)
            b.connect("clicked", fn)
            bar.pack_start(b, False, False, 0)
        self.status = Gtk.Label(xalign=0, margin_start=8, margin_bottom=6)
        box.pack_start(self.status, False, False, 0)
        self.connect("destroy", self.on_destroy)
        self.connect("focus-in-event", self.on_back)
        self.show_all()

    # signing in
    def on_destroy(self, *a):
        self.server.stop()
        if self.person:
            self.store.log(self.name, "signed out")

    def sign_in(self):
        """Ask who is writing. Returns False if they chose to quit."""
        dlg = SignIn(self, self.store)
        pid = dlg.run_valid()
        dlg.destroy()
        if not pid:
            return False
        self.person, self.name = pid, self.store.people()[pid]["name"]
        self.store.cfg["last_person"] = pid
        self.store.save_cfg()
        self.store.claim(pid)
        self.store.log(self.name, "signed in")
        self.set_title("Story Shelf, signed in as %s" % self.name)
        self.filter_c.set_active(0)
        self.refresh()
        self.tree.grab_focus()
        self.say("Signed in as %s. %s" % (self.name, self.status.get_text()))
        for a in self.store.autosaves(pid):
            title = a["work"]["title"].strip() or "a work with no title yet"
            if confirm(self, "Story Shelf kept writing that was not saved: %s, saved automatically on %s. "
                             "Open it now so you can save it? If you choose No, you will be asked "
                             "again next time." % (title, when(a["saved"]))):
                try:
                    w = self.store.load(a["work"]["id"])
                except Exception:
                    w = a["work"]
                self.store.log(self.name, "recovered unsaved writing", title)
                self.open_editor(w, draft=a["work"])
        return True

    def switch_person(self):
        if self.person:
            self.store.log(self.name, "signed out")
        self.person, self.name = None, ""
        self.model.clear()
        self.set_title("Story Shelf")
        if not self.sign_in():
            self.get_application().quit()

    def own(self, w):
        if w.get("owner") == self.person:
            return True
        owner = self.store.people().get(w.get("owner"), {}).get("name") or author_name(w)
        message(self, "%s belongs to %s. You can read it, but only %s can change, publish or "
                      "delete it after signing in." % (w["title"], owner, owner))
        return False

    def show_log(self):
        dlg = LogWindow(self, self.store)
        dlg.run()
        dlg.destroy()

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
        add(m, "New Son_g", lambda: self.new("song"), Gdk.KEY_m,
            Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
        add(m, "_Read", self.read, Gdk.KEY_r)
        add(m, "_Edit", self.edit, Gdk.KEY_e)
        add(m, "_Delete", self.delete)
        add(m, "E_xport as Text...", self.export)
        add(m, "S_witch Person or Sign Out...", self.switch_person, Gdk.KEY_u)
        add(m, "Sign-in, Publishing and Save _Log...", self.show_log, Gdk.KEY_g)
        add(m, "_Quit", self.destroy, Gdk.KEY_q)
        m = top("_Publish")
        add(m, "_Publish or Unpublish Selected Work", self.toggle_publish, Gdk.KEY_p)
        self.serve_item = add(m, "Start _Sharing on the Network", self.toggle_server, Gdk.KEY_h)
        add(m, "Publish _Online and Get My Website Link", self.go_online, Gdk.KEY_o)
        add(m, "Show My _Website Link", self.show_link, Gdk.KEY_l)
        add(m, "_Choose Where My Works Go (main, backup or both websites)...", self.choose_sites)
        add(m, "Set Up the Bac_kup Website...", self.setup_backup)
        add(m, "Update the Backup Website _Now", lambda: self.go_backup())
        add(m, "Re_build Website", self.rebuild, Gdk.KEY_b, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
        add(m, "Set Website _Folder...", self.set_folder)
        add(m, "Set My Author _Name and Library Title...", self.set_identity)
        m = top("_View")
        add(m, "My _Works Tab", lambda: self.show_tab(0), Gdk.KEY_1, Gdk.ModifierType.MOD1_MASK)
        add(m, "My Profile and W_ebsite Tab (my website link)", lambda: self.show_tab(1), Gdk.KEY_2,
            Gdk.ModifierType.MOD1_MASK)
        add(m, "My _Songs Tab (write and publish songs)", lambda: self.show_tab(2), Gdk.KEY_3,
            Gdk.ModifierType.MOD1_MASK)
        add(m, "_Training For Writers Tab (a guide for writers, with lessons)", lambda: self.show_tab(3), Gdk.KEY_4,
            Gdk.ModifierType.MOD1_MASK)
        m = top("_Library")
        add(m, "_Browse an Online Library...", self.browse, Gdk.KEY_b)
        m = top("_Tools")
        add(m, "Open _Spell Buddy (spelling help and practice)", lambda: open_spell_buddy(self),
            Gdk.KEY_s, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
        add(m, "_Practice in Training For Writers (hear, answer and type the selected work)",
            self.practice, Gdk.KEY_t)
        add(m, "_Training For Writers (a guide for writers, with lessons)", lambda: self.show_tab(3))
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
        self.fill_website_tab()
        self.fill_songs_tab(select)
        mode = self.filter_c.get_active_id() or "all"
        self.model.clear()
        row_to_select = None
        for w in self.store.all():
            if mode != "all" and w.get("owner") != self.person:
                continue
            if mode in KINDS and w["kind"] != mode:
                continue
            if mode == "published" and not w.get("published"):
                continue
            if mode == "draft" and w.get("published"):
                continue
            it = self.model.append([w["id"], w["title"], w.get("author") or "Anonymous",
                                    KINDS[w["kind"]], "Published" if w.get("published") else "Draft",
                                    len(w["chapters"]),
                                    when(w["updated"]) if w.get("updated") else ""])
            if w["id"] == select:
                row_to_select = it
        if row_to_select is None:
            row_to_select = self.model.get_iter_first()
        if row_to_select:
            self.tree.get_selection().select_iter(row_to_select)
            self.tree.set_cursor(self.model.get_path(row_to_select))
        self.say("%d works shown" % len(self.model))

    def selected(self):
        tree = self.song_tree if self.tabs.get_current_page() == 2 else self.tree
        model, it = tree.get_selection().get_selected()
        if not it:
            message(self, "There is nothing selected. Create a work first or choose one from the list.")
            return None
        return self.store.load(model[it][0])

    # actions
    def new(self, kind):
        w = self.store.new_work(kind)
        w["owner"], w["author"] = self.person, self.name
        self.open_editor(w)

    def practice(self):
        tree = self.song_tree if self.tabs.get_current_page() == 2 else self.tree
        model, it = tree.get_selection().get_selected()
        open_typing(self, model[it][0] if it else None, person=self.name)

    def read(self):
        w = self.selected()
        if w:
            Reader(self, w)

    def edit(self):
        w = self.selected()
        if w and self.own(w):
            self.open_editor(w)

    def open_editor(self, w, draft=None):
        dlg = Editor(self, w, self.store, self.person, draft)
        res = dlg.run_valid()
        dlg.destroy()
        self.store.drop_autosave(w["id"])
        if res:
            # The signed-in person owns the work; the author name is what they typed.
            res["owner"] = self.person
            res["author"] = (res.get("author") or "").strip() or self.name
            new = not os.path.exists(self.store.path(res["id"]))
            self.store.save(res)
            self.store.log(self.name, "created" if new else "saved", res["title"])
            if res.get("published"):
                build_site(self.store)
                self.sync_online()
            self.refresh(res["id"])
            self.say("Saved %s" % res["title"])

    def toggle_publish(self):
        w = self.selected()
        if not w or not self.own(w):
            return
        w["published"] = not w.get("published")
        if w["published"]:
            w["published_at"] = int(time.time())
        self.store.save(w, touch=False)
        self.store.log(self.name, "published" if w["published"] else "unpublished", w["title"])
        build_site(self.store)
        n = sum(1 for x in self.store.all() if x.get("published"))
        self.refresh(w["id"])
        self.sync_online()
        if w["published"]:
            own = self.store.cfg.get("author_sites", {}).get(author_slug(author_name(w)))
            choice = person_sites(self.store.cfg, w.get("owner"))
            bk = (self.store.cfg.get("backup") or {}).get("url")
            links = []
            if choice != "backup" and self.store.cfg.get("online_url"):
                links.append(own["url"] if own else self.store.cfg["online_url"])
            if choice != "main" and bk:
                links.append(bk + "authors/%s/" % author_slug(author_name(w)))
            if links:
                where = "It will be online in a minute or two at %s" % " and ".join(links)
            elif choice == "backup":
                where = ("You chose the backup website only. Choose Set Up the Backup Website "
                         "from the Publish menu to put it online.")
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
        if w and self.own(w) and confirm(self, "Delete %s permanently?" % w["title"]):
            self.store.delete(w["id"])
            self.store.log(self.name, "deleted", w["title"])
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
        if (self.store.cfg.get("backup") or {}).get("key"):
            self.go_backup(quiet=True)

    # the backup website
    def setup_backup(self):
        old = self.store.cfg.get("backup") or {}
        dlg = Gtk.Dialog(title="Set up the backup website", transient_for=self, modal=True)
        dlg.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("_Save and Upload", Gtk.ResponseType.ACCEPT)
        dlg.set_default_response(Gtk.ResponseType.ACCEPT)
        box = dlg.get_content_area()
        box.set_spacing(8)
        box.set_border_width(12)
        steps = Gtk.Label(xalign=0, wrap=True, max_width_chars=70, selectable=True, label=(
            "The backup website is a second copy of your whole library, on Netlify. "
            "If your main website on GitHub stops working, readers can still find your "
            "works there. It is free.\n\n"
            "Netlify was chosen because making the account works well with a screen reader. "
            "There is no picture puzzle. You sign up with the GitHub account you already have.\n\n"
            "1. Choose Make a Netlify Account. On the web page, choose Sign up with GitHub, "
            "then Authorize. If Netlify asks a few questions about you, answer them and go on. "
            "Already have an account? Skip this step.\n"
            "2. Choose Get My Netlify Key. On that page, choose New access token. Type "
            "Story Shelf as the description, set the expiration to No expiration, and "
            "choose Generate token. Copy the token that appears.\n"
            "3. Paste the key below. Change the website name if you like. "
            "Then choose Save and Upload.\n\n"
            "Story Shelf makes the website for you. The key stays on this computer. After "
            "this, the backup website updates by itself whenever you publish, change or "
            "unpublish a work."))
        box.add(steps)
        for mnemonic, link in (("_Make a Netlify Account (opens the web browser)", NETLIFY_SIGNUP),
                               ("_Get My Netlify Key (opens the web browser)", NETLIFY_TOKENS)):
            ob = Gtk.Button.new_with_mnemonic(mnemonic)
            ob.connect("clicked", lambda b, u=link: Gtk.show_uri_on_window(dlg, u, Gdk.CURRENT_TIME))
            box.add(ob)
        key = Gtk.Entry(visibility=False, activates_default=True, hexpand=True,
                        text=old.get("key", "") if old.get("service") == "netlify" else "")
        set_name(key, "Netlify key")
        key.get_accessible().set_description("Paste the personal access token from Netlify here.")
        box.add(labelled("Netlify _key:", key))
        box.add(key)
        show = Gtk.CheckButton.new_with_mnemonic("Sho_w the key")
        show.connect("toggled", lambda b: key.set_visibility(b.get_active()))
        box.add(show)
        start_name = old.get("name") if old.get("service") == "netlify" else ""
        if not start_name:
            start_name = (author_slug(self.store.cfg.get("library_title") or "story shelf")[:40]
                          .strip("-") + "-backup")
        site = Gtk.Entry(activates_default=True, hexpand=True, text=start_name)
        set_name(site, "Website name")
        site.get_accessible().set_description(
            "The name in the link. Small letters, numbers and dashes only.")
        box.add(labelled("Website _name (the link will be name.netlify.app):", site))
        box.add(site)
        link = Gtk.Label(xalign=0, selectable=True)

        def show_link(*_):
            n = site.get_text().strip().lower()
            link.set_text("Your backup link will be: https://%s.netlify.app/" % n if netlify_name_ok(n)
                          else "Use 3 to 63 small letters, numbers and dashes, not starting "
                               "or ending with a dash.")
        site.connect("changed", show_link)
        show_link()
        box.add(link)
        dlg.show_all()
        key.grab_focus()
        while dlg.run() == Gtk.ResponseType.ACCEPT:
            k = key.get_text().strip()
            n = site.get_text().strip().lower()
            if not k:
                message(dlg, "Paste your Netlify key first. Choose Get My Netlify Key to make one.")
                key.grab_focus()
                continue
            if not netlify_name_ok(n):
                message(dlg, "The website name can have only small letters, numbers and dashes, "
                             "3 to 63 of them, and cannot start or end with a dash.")
                site.grab_focus()
                continue
            self.say("Checking the key with Netlify. Please wait.")
            try:
                b = netlify_setup(k, n)
            except Exception as e:
                message(dlg, "That did not work: %s" % e, Gtk.MessageType.ERROR)
                (site if getattr(e, "code", None) == 422 else key).grab_focus()
                continue
            self.store.cfg["backup"] = b
            self.store.save_cfg()
            self.store.log(self.name or "Story Shelf", "backup website set up", b["url"])
            dlg.destroy()
            self.go_backup()
            return
        dlg.destroy()

    def go_backup(self, quiet=False):
        if not (self.store.cfg.get("backup") or {}).get("key"):
            self.setup_backup()
            return
        if getattr(self, "_backing_up", False):
            self._backup_again = True
            return
        self._backing_up, self._backup_again = True, False
        if not quiet:
            self.say("Uploading the backup website. Please wait.")

        def work():
            try:
                url, err = publish_backup(self.store), None
            except Exception as e:
                url, err = None, str(e)
            GLib.idle_add(done, url, err)

        def done(url, err):
            self._backing_up = False
            if err:
                self.say("The backup website did not update")
                if not quiet:
                    message(self, "Could not update the backup website: %s" % err,
                            Gtk.MessageType.ERROR)
            else:
                self.store.cfg["backup"]["updated"] = int(time.time())
                self.store.save_cfg()
                self.store.log(self.name or "Story Shelf", "backup website uploaded")
                self.fill_website_tab()
                self.say("The backup website is up to date at %s" % url)
                if not quiet:
                    message(self, "The backup website is up to date. Its link is %s . "
                                  "It is also on the My Profile and Website tab (Alt 2)." % url)
            if self._backup_again:
                self.go_backup(quiet=True)
            return False

        threading.Thread(target=work, daemon=True).start()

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
                self.store.log(self.name or "Story Shelf", "website uploaded")
                self.fill_website_tab()
                self.say("Website updated at %s" % url)
            else:
                self.store.log(self.name or "Story Shelf", "website uploaded")
                self.say("Website is online")
                self.show_link(first=True)
            if self._upload_again:
                self.go_online(quiet=True)
            return False

        threading.Thread(target=work, daemon=True).start()

    # which website each person's works go to
    def choose_sites(self):
        if not self.person:
            message(self, "Sign in first, then choose where your works go.")
            return
        self.show_tab(1)
        self.sites_combo.grab_focus()
        self.say("Publish my works on: %s. Use the arrow keys to choose."
                 % self.sites_combo.get_active_text())

    def on_sites_changed(self, combo):
        choice = combo.get_active_id()
        if self._filling_sites or not self.person or not choice:
            return
        p = self.store.people()[self.person]
        if person_sites(self.store.cfg, self.person) == choice:
            return
        p["sites"] = choice
        self.store.save_cfg()
        label = dict(SITE_CHOICES)[choice]
        self.store.log(self.name, "chose where works go: " + label)
        build_site(self.store)
        self.sync_online()
        self.fill_website_tab()
        backup_ready = bool((self.store.cfg.get("backup") or {}).get("key"))
        main_ready = bool(self.store.cfg.get("online_url"))
        note = ""
        if choice in ("backup", "both") and not backup_ready:
            note += (" The backup website is not set up yet. Choose Set Up Backup Website "
                     "to start it.")
        if choice in ("main", "both") and not main_ready:
            note += " The main website is not online yet. Choose Put My Website Online Now to start it."
        self.say("Your works now go to: %s.%s" % (label, note))

    def site_links(self):
        """(label, link) for the whole library and for each author's own website."""
        cfg = self.store.cfg
        out = [("The whole library", cfg["online_url"])] if cfg.get("online_url") else []
        sites = cfg.get("author_sites", {})
        for slug in sorted(sites, key=lambda k: sites[k]["name"].lower()):
            out.append(("%s's own website" % sites[slug]["name"], sites[slug]["url"]))
        return out

    # the My Songs tab
    def build_songs_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        self.songs_info = Gtk.Label(xalign=0, wrap=True, max_width_chars=80)
        box.pack_start(self.songs_info, False, False, 0)
        # id, title, author, status, published on, last saved
        self.song_model = Gtk.ListStore(str, str, str, str, str, str)
        self.song_tree = Gtk.TreeView(model=self.song_model)
        for i, t in enumerate(("Title", "Songwriter", "Status", "Published", "Last saved"), 1):
            col = Gtk.TreeViewColumn(t, Gtk.CellRendererText(), text=i)
            col.set_resizable(True)
            self.song_tree.append_column(col)
        self.song_tree.set_search_column(1)
        set_name(self.song_tree, "My songs",
                 "Your songs. Enter reads one, Delete removes it.")
        self.song_tree.connect("row-activated", lambda *a: self.read())
        self.song_tree.connect("key-press-event", self.on_tree_key)
        box.pack_start(labelled("My song_s (Enter reads a song):", self.song_tree), False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.add(self.song_tree)
        box.pack_start(sw, True, True, 0)
        bar = Gtk.Box(spacing=6)
        for label, fn in [("_New Song", lambda b: self.new("song")),
                          ("_Read Song", lambda b: self.read()),
                          ("_Edit Song", lambda b: self.edit()),
                          ("_Publish or Unpublish Song", lambda b: self.toggle_publish()),
                          ("_Delete Song", lambda b: self.delete())]:
            b = Gtk.Button.new_with_mnemonic(label)
            b.connect("clicked", fn)
            bar.pack_start(b, False, False, 0)
        box.pack_start(bar, False, False, 0)
        return box

    def fill_songs_tab(self, select=None):
        self.song_model.clear()
        songs = [w for w in self.store.all() if w["kind"] == "song" and self.person
                 and w.get("owner") == self.person]
        pick = None
        for w in sorted(songs, key=lambda w: w["title"].lower()):
            it = self.song_model.append([
                w["id"], w["title"] or "Untitled song", w.get("author") or "Anonymous",
                "Published" if w.get("published") else "Draft",
                when(w["published_at"], False) if w.get("published") and w.get("published_at") else "",
                when(w["updated"]) if w.get("updated") else ""])
            if w["id"] == select:
                pick = it
        pick = pick or self.song_model.get_iter_first()
        if pick:
            self.song_tree.get_selection().select_iter(pick)
            self.song_tree.set_cursor(self.song_model.get_path(pick))
        n, pub = len(songs), sum(1 for w in songs if w.get("published"))
        if n:
            self.songs_info.set_text(
                "You have %d song%s, %d published. Write a song with New Song (Alt N). Publish "
                "puts it on your website, in its own Songs section." % (n, "" if n == 1 else "s", pub))
        else:
            self.songs_info.set_text(
                "You have no songs yet. Choose New Song (Alt N) to write one. Name each part, "
                "like [Verse 1] or [Chorus], and publish it to put it on your website.")

    # the Training For Writers tab
    def build_training_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin=10)
        self.guide_info = Gtk.Label(xalign=0, wrap=True, max_width_chars=80)
        box.pack_start(self.guide_info, False, False, 0)
        self.guide_model = Gtk.ListStore(str, str)
        self.guide_tree = Gtk.TreeView(model=self.guide_model)
        for i, t in enumerate(("Step", "Your progress")):
            col = Gtk.TreeViewColumn(t, Gtk.CellRendererText(), text=i)
            col.set_resizable(True)
            self.guide_tree.append_column(col)
        for n, (step, *_rest) in enumerate(GUIDE, 1):
            self.guide_model.append(["%d. %s" % (n, step), ""])
        set_name(self.guide_tree, "Steps for writers",
                 "15 steps. Enter starts the lessons of a step. Tab goes to the short guide for it.")
        self.guide_tree.connect("row-activated", lambda *a: self.train())
        self.guide_tree.get_selection().connect("changed", self.show_guide)
        box.pack_start(labelled("_Steps for writers (Enter starts one):", self.guide_tree), False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.add(self.guide_tree)
        box.pack_start(sw, True, True, 0)
        self.guide_text = Gtk.TextView(editable=False, wrap_mode=Gtk.WrapMode.WORD, accepts_tab=False,
                                       left_margin=8, right_margin=8, top_margin=6, bottom_margin=6)
        set_name(self.guide_text, "Guide for this step")
        box.pack_start(labelled("_Guide for this step:", self.guide_text), False, False, 0)
        sw = Gtk.ScrolledWindow(min_content_height=110)
        sw.add(self.guide_text)
        box.pack_start(sw, False, False, 0)
        bar = Gtk.Box(spacing=6)
        for label, fn in [("Sta_rt This Step", lambda b: self.train()),
                          ("_All My Progress and Grades", lambda b: self.open_training("progress")),
                          ("_Open Training For Writers", lambda b: self.open_training())]:
            b = Gtk.Button.new_with_mnemonic(label)
            b.connect("clicked", fn)
            bar.pack_start(b, False, False, 0)
        box.pack_start(bar, False, False, 0)
        self.guide_tree.set_cursor(Gtk.TreePath(0))
        return box

    def fill_training_tab(self):
        got = Training().progress(self.name) if self.person else {}
        lessons = 0
        for row, (_step, page, count, start, _text) in zip(self.guide_model, GUIDE):
            n = Training.done(got, start)
            if start.startswith("quiz."):
                lessons += n
            what = "lessons" if start.startswith("quiz.") else "chapters" if page == "novels" else page
            what = "short stories" if page == "shorts" else what
            row[1] = "%d of %d %s finished" % (n, count, what) if count else ""
        self.guide_info.set_text(
            "Training For Writers is your guide to writing. It has 15 steps, from the keyboard to a story "
            "of your own. Take them in any order. You finished %d of 1100 lessons." % lessons)

    def guide_step(self):
        model, it = self.guide_tree.get_selection().get_selected()
        return GUIDE[model.get_path(it).get_indices()[0]] if it else GUIDE[0]

    def show_guide(self, *a):
        if hasattr(self, "guide_text"):
            self.guide_text.get_buffer().set_text(self.guide_step()[4])

    def train(self):
        step, page = self.guide_step()[:2]
        if page == "write":
            self.new("story")
        else:
            self.open_training(page, step)

    def open_training(self, page=None, step="Training For Writers"):
        if open_typing(self, page=page, person=self.name):
            self.say("Opening %s in its own window" % step)

    # the My Website tab
    def build_website_tab(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=10)
        self.site_head = Gtk.Label(xalign=0)
        box.pack_start(self.site_head, False, False, 0)
        self.site_info = Gtk.Label(xalign=0, wrap=True, max_width_chars=70, selectable=False)
        box.pack_start(self.site_info, False, False, 0)

        self.sites_combo = Gtk.ComboBoxText()
        for key, label in SITE_CHOICES:
            self.sites_combo.append(key, label)
        set_name(self.sites_combo, "Publish my works on",
                 "Choose which website your published works go to: the main website, "
                 "the backup website, or both.")
        self._filling_sites = False
        self.sites_combo.connect("changed", self.on_sites_changed)
        box.pack_start(labelled("Publish my wo_rks on:", self.sites_combo), False, False, 0)
        box.pack_start(self.sites_combo, False, False, 0)

        self.site_entry = Gtk.Entry(editable=False, hexpand=True)
        set_name(self.site_entry, "My website link")
        box.pack_start(labelled("My website _link:", self.site_entry), False, False, 0)
        box.pack_start(self.site_entry, False, False, 0)
        row = Gtk.Box(spacing=6)
        self.site_copy = Gtk.Button.new_with_mnemonic("_Copy My Link")
        self.site_open = Gtk.Button.new_with_mnemonic("_Open My Website in Web Browser")
        self.site_now = Gtk.Button.new_with_mnemonic("Put My Website Online _Now")
        self.site_copy.connect("clicked", lambda b: self.copy_link(self.site_entry.get_text(), "your website"))
        self.site_open.connect("clicked", lambda b: self.open_link(self.site_entry.get_text()))
        self.site_now.set_no_show_all(True)
        self.site_now.connect("clicked", lambda b: self.go_backup() if self.person and person_sites(
            self.store.cfg, self.person) == "backup" else self.go_online())
        for b in (self.site_copy, self.site_open, self.site_now):
            row.pack_start(b, False, False, 0)
        box.pack_start(row, False, False, 0)

        self.site_model = Gtk.ListStore(str, str, str, str)
        self.site_tree = Gtk.TreeView(model=self.site_model)
        for i, t in enumerate(("Title", "Type", "Published", "Link"), 0):
            col = Gtk.TreeViewColumn(t, Gtk.CellRendererText(), text=i)
            col.set_resizable(True)
            self.site_tree.append_column(col)
        set_name(self.site_tree, "My published works",
                 "Your published stories, poems and novels on your website. Enter opens one in the "
                 "web browser, Control C copies its link.")
        self.site_tree.connect("row-activated", lambda t, path, c: self.open_link(self.site_model[path][3]))
        self.site_tree.connect("key-press-event", self.on_site_key)
        box.pack_start(labelled("My published wor_ks (Enter opens one, Control C copies its link):",
                                self.site_tree), False, False, 0)
        sw = Gtk.ScrolledWindow()
        sw.add(self.site_tree)
        box.pack_start(sw, True, True, 0)

        self.other_combo = Gtk.ComboBoxText()
        set_name(self.other_combo, "Other websites")
        self.other_combo.connect("changed", self.on_other)
        box.pack_start(labelled("Other _websites (the whole library and other authors):",
                                self.other_combo), False, False, 0)
        box.pack_start(self.other_combo, False, False, 0)
        self.other_entry = Gtk.Entry(editable=False, hexpand=True)
        set_name(self.other_entry, "Other website link")
        box.pack_start(self.other_entry, False, False, 0)
        row = Gtk.Box(spacing=6)
        cb = Gtk.Button.new_with_mnemonic("Cop_y This Link")
        ob = Gtk.Button.new_with_mnemonic("Open _This Website")
        cb.connect("clicked", lambda b: self.copy_link(self.other_entry.get_text(),
                                                       self.other_combo.get_active_text() or "that website"))
        ob.connect("clicked", lambda b: self.open_link(self.other_entry.get_text()))
        row.pack_start(cb, False, False, 0)
        row.pack_start(ob, False, False, 0)
        box.pack_start(row, False, False, 0)

        self.backup_entry = Gtk.Entry(editable=False, hexpand=True)
        set_name(self.backup_entry, "Backup website link")
        box.pack_start(labelled("_Backup website link (a second copy of the whole library):",
                                self.backup_entry), False, False, 0)
        box.pack_start(self.backup_entry, False, False, 0)
        row = Gtk.Box(spacing=6)
        self.backup_copy = Gtk.Button.new_with_mnemonic("Copy B_ackup Link")
        self.backup_open = Gtk.Button.new_with_mnemonic("Op_en Backup Website")
        self.backup_setup = Gtk.Button.new_with_mnemonic("Set _Up Backup Website")
        self.backup_now = Gtk.Button.new_with_mnemonic("Up_date Backup Now")
        self.backup_copy.connect("clicked", lambda b: self.copy_link(self.backup_entry.get_text(),
                                                                     "the backup website"))
        self.backup_open.connect("clicked", lambda b: self.open_link(self.backup_entry.get_text()))
        self.backup_setup.connect("clicked", lambda b: self.setup_backup())
        self.backup_now.connect("clicked", lambda b: self.go_backup())
        for b in (self.backup_copy, self.backup_open, self.backup_setup, self.backup_now):
            row.pack_start(b, False, False, 0)
        box.pack_start(row, False, False, 0)
        self.other_links = []
        return box

    def fill_website_tab(self):
        name = self.name
        url, online = author_site_url(self.store, name) if name else (None, False)
        choice = person_sites(self.store.cfg, self.person) if self.person else "both"
        bk = (self.store.cfg.get("backup") or {}).get("url") or ""
        bk_mine = (bk + "authors/%s/" % author_slug(name)) if bk and name else ""
        if choice == "backup":
            url, online = bk_mine or None, bool(bk_mine)
        self._filling_sites = True
        self.sites_combo.set_active_id(choice)
        self._filling_sites = False
        self.sites_combo.set_sensitive(bool(self.person))
        mine = [w for w in self.store.all() if w.get("published") and self.person
                and w.get("owner") == self.person]
        self.site_head.set_markup("<big><b>%s</b></big>" % GLib.markup_escape_text(
            "%s's profile and website" % name if name else "My profile and website"))
        if not name:
            text = "Sign in to see your own website link."
        elif online:
            text = ("This is your own website, with your name in the link. It shows the %d "
                    "stories, poems, novels and songs you have published. Copy the link and share it with "
                    "anyone. When you publish, change or unpublish a work, your website updates by itself."
                    % len(mine))
            if choice == "backup":
                text += " You chose the backup website only, so your works are not on the main website."
            elif choice == "both" and bk_mine:
                text += " Your works are on the backup website too, at %s" % bk_mine
            else:
                text += " You chose the main website only, so your works are not on the backup website."
        elif choice == "backup":
            text = ("You chose the backup website only. It is not set up yet. Choose Set Up Backup "
                    "Website below to start it.")
        elif url:
            text = ("Your own website will have this link, with your name in it. Choose Put My Website "
                    "Online Now to start it. It can take a few minutes to work the first time.")
        else:
            text = ("Your website is not online yet. Choose Put My Website Online Now, or press "
                    "Control O. You will then get your own link with your name in it, like "
                    "https://your-github-name.github.io/%s-stories/" % author_slug(name))
        self.site_info.set_text(text)
        self.site_entry.set_text(url or "Not online yet")
        self.site_entry.get_accessible().set_description(text)
        self.site_copy.set_sensitive(bool(online))
        self.site_open.set_sensitive(bool(online))
        self.site_now.set_visible(bool(name) and not online)

        self.site_model.clear()
        for w in sorted(mine, key=lambda w: w["title"].lower()):
            # Each work lives on the website of the author named on it, with that name in the link.
            wurl, wonline = author_site_url(self.store, author_name(w))
            if choice == "backup":
                wurl = (bk + "authors/%s/" % author_slug(author_name(w))) if bk else None
                wonline = bool(wurl)
            self.site_model.append([w["title"], KINDS.get(w["kind"], "Story"),
                                    when(w["published_at"], False) if w.get("published_at") else "",
                                    (wurl + "work-%s.html" % w["id"]) if wonline else "Not online yet"])
        if not mine and name:
            self.site_model.append(["You have not published anything yet", "", "",
                                    "Select a work in My Works and press Control P"])

        cfg = self.store.cfg
        self.other_links = [("The whole library", cfg["online_url"])] if cfg.get("online_url") else []
        sites = cfg.get("author_sites", {})
        for slug in sorted(sites, key=lambda k: sites[k]["name"].lower()):
            if slug != author_slug(name or ""):
                self.other_links.append(("%s's website" % sites[slug]["name"], sites[slug]["url"]))
        b = cfg.get("backup") or {}
        if b.get("url"):
            self.backup_entry.set_text(b["url"])
            desc = ("The backup website, a second copy of the whole library on %s. "
                    % ("Neocities" if b.get("service") == "neocities" else "Netlify") +
                    "It updates by itself when you publish." +
                    (" Last updated %s." % when(b["updated"]) if b.get("updated") else ""))
        else:
            self.backup_entry.set_text("Not set up yet")
            desc = ("No backup website yet. Choose Set Up Backup Website to put a second copy "
                    "of the whole library on Netlify, for free.")
        self.backup_entry.get_accessible().set_description(desc)
        self.backup_copy.set_sensitive(bool(b.get("url")))
        self.backup_open.set_sensitive(bool(b.get("url")))
        self.backup_now.set_sensitive(bool(b.get("key")))
        if b.get("url"):
            self.other_links.append(("The backup website", b["url"]))
        self.other_combo.remove_all()
        for i, (label, link) in enumerate(self.other_links):
            self.other_combo.append(str(i), label)
        if self.other_links:
            self.other_combo.set_active(0)
        else:
            self.other_entry.set_text("Not online yet")

    def on_other(self, combo):
        i = combo.get_active_id()
        if i is not None:
            label, link = self.other_links[int(i)]
            self.other_entry.set_text(link)
            self.other_entry.get_accessible().set_description("%s: %s" % (label, link))

    def on_site_key(self, w, ev):
        if ev.keyval in (Gdk.KEY_c, Gdk.KEY_C) and ev.state & Gdk.ModifierType.CONTROL_MASK:
            model, it = self.site_tree.get_selection().get_selected()
            if it and model[it][3].startswith("http"):
                self.copy_link(model[it][3], model[it][0])
            return True
        return False

    def copy_link(self, link, what):
        if not link.startswith("http"):
            self.say("There is no link to copy yet")
            return
        Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(link, -1)
        self.say("The link to %s is copied. Paste it with Control V into an email or message." % what)

    def open_link(self, link):
        if link.startswith("http"):
            Gtk.show_uri_on_window(self, link, Gdk.CURRENT_TIME)
        else:
            self.say("That is not online yet")

    def show_tab(self, n):
        self.tabs.set_current_page(n)
        (self.tree, self.site_entry, self.song_tree, self.guide_tree)[n].grab_focus()

    def on_tab(self, nb, child, n):
        if n == 2:
            self.fill_songs_tab()
            self.say(self.songs_info.get_text())
        if n == 1:
            self.fill_website_tab()
            self.say(self.site_info.get_text())
        if n == 3:
            self.fill_training_tab()
            self.say("Training For Writers, 15 steps")

    def on_back(self, *a):
        """Coming back from the lessons: show what was finished."""
        if self.person and self.tabs.get_current_page() == 3:
            self.fill_training_tab()
        return False

    def show_link(self, first=False):
        """Control L, and after the first upload: show the My Website tab."""
        self.fill_website_tab()
        self.show_tab(1)
        if first:
            self.say("Your website is online. " + self.site_info.get_text())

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
                "Control K new novel, Control Shift M new song. Control E edit, Control R read, Delete removes. "
                "Control P publishes or unpublishes. Control H starts or stops network sharing. "
                "Control O puts your website online and gives you a link to share. "
                "While writing, F7 checks your spelling with Spell Buddy, one word at a time. "
                "Control Shift S opens the full Spell Buddy app to practise spelling. "
                "Control T opens the selected work in Training For Writers, where you can hear it, "
                "answer questions about it and practice typing it. "
                "Control U switches person or signs out. Control G shows the sign-in, publishing "
                "and save log. While you write, your work is saved automatically every 30 seconds. "
                "Alt 2, or Control L, opens the My Profile and Website tab with your own website link, which has your "
                "name in it, and a link to each of your published works. Alt 1 goes back to My Works. "
                "Alt 3 opens the My Songs tab, where you write, publish and read your songs. "
                "Alt 4 opens the Training For Writers tab, a guide with 15 steps and talking lessons. "
                "Enter starts a step, and Tab goes to the short guide for it. "
                "In a song, Add Verse, Add Chorus and Add Bridge name each part of the song. "
                "Control B browses an online library. "
                "Publish, Set Up the Backup Website puts a second copy of the whole library on "
                "Netlify, so readers can still find your works if the main website is down. "
                "You make the Netlify account with your GitHub account, with no picture puzzle. "
                "Its link is on the My Profile and Website tab. "
                "Each person chooses where their own works go: the main website, the backup "
                "website, or both. Use Publish, Choose Where My Works Go, or Alt R on the My "
                "Profile and Website tab. "
                "In the reader: Alt A reads aloud, Alt S stops, Control plus and minus change "
                "text size, Escape closes. Every button also has an underlined letter, use Alt plus that letter.")


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_activate(self):
        win = self.props.active_window
        if win:
            win.present()
            return
        win = Library(self)
        win.present()
        if not win.sign_in():
            win.destroy()


if __name__ == "__main__":
    App().run()
