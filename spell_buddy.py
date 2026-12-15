#!/usr/bin/env python3
"""
Spell Buddy - an accessible spelling helper and trainer for GTK3 desktops.

* Fixes spelling mistakes automatically as you type, and tells you what it fixed.
* Remembers the words you get wrong and lets you practise them by ear.
* Built for blind and low-vision users: every control has a keyboard shortcut and
  an accessible name, it works with the Orca screen reader, and it can speak
  for itself through Speech Dispatcher (spd-say) or eSpeak NG.

Works on any GTK3 desktop (Xfce, GNOME, MATE, Cinnamon...) on X11 or Wayland.
"""

import json
import os
import random
import re
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

import app_voices  # noqa: E402

APP_NAME = "Spell Buddy"
APP_ID = "local.spellbuddy.SpellBuddy"

# --------------------------------------------------------------------------
# Built-in word data
# --------------------------------------------------------------------------

# Very common misspellings. These are always fixed, even when the spelling
# dictionary is not installed.
COMMON_MISSPELLINGS = {
    "i": "I", "im": "I'm", "ive": "I've", "id": None, "ill": None,
    "teh": "the", "hte": "the", "adn": "and", "nad": "and", "taht": "that",
    "thsi": "this", "tihs": "this", "jsut": "just", "konw": "know", "knwo": "know",
    "wat": "what", "waht": "what", "wich": "which", "whcih": "which",
    "wehn": "when", "whould": "would", "woudl": "would", "coudl": "could",
    "shoudl": "should", "thier": "their", "recieve": "receive",
    "recieved": "received", "beleive": "believe", "belive": "believe",
    "freind": "friend", "freinds": "friends", "frend": "friend",
    "becuase": "because", "becasue": "because", "beacuse": "because",
    "becuz": "because", "becose": "because", "wierd": "weird",
    "untill": "until", "tommorow": "tomorrow", "tomorow": "tomorrow",
    "tommorrow": "tomorrow", "seperate": "separate", "seperately": "separately",
    "definately": "definitely", "definatly": "definitely",
    "defenitely": "definitely", "neccessary": "necessary",
    "necesary": "necessary", "neccesary": "necessary", "occured": "occurred",
    "occurence": "occurrence", "accomodate": "accommodate",
    "adress": "address", "alot": "a lot", "beautifull": "beautiful",
    "beatiful": "beautiful", "butiful": "beautiful", "diffrent": "different",
    "peice": "piece", "goverment": "government", "enviroment": "environment",
    "buisness": "business", "busness": "business", "calender": "calendar",
    "embarass": "embarrass", "existance": "existence", "foriegn": "foreign",
    "goign": "going", "gonig": "going", "happend": "happened",
    "independant": "independent", "knowlege": "knowledge", "libary": "library",
    "millenium": "millennium", "noticable": "noticeable",
    "occassion": "occasion", "ocasion": "occasion", "persue": "pursue",
    "posession": "possession", "publically": "publicly", "realy": "really",
    "recomend": "recommend", "refered": "referred", "relevent": "relevant",
    "resturant": "restaurant", "restaraunt": "restaurant", "rythm": "rhythm",
    "sieze": "seize", "succesful": "successful", "sucessful": "successful",
    "suprise": "surprise", "truely": "truly", "wensday": "Wednesday",
    "wendsday": "Wednesday", "wednsday": "Wednesday", "febuary": "February",
    "writting": "writing", "peopel": "people", "poeple": "people",
    "pepole": "people", "dont": "don't", "didnt": "didn't",
    "doesnt": "doesn't", "isnt": "isn't", "wasnt": "wasn't",
    "couldnt": "couldn't", "wouldnt": "wouldn't", "shouldnt": "shouldn't",
    "havent": "haven't", "hasnt": "hasn't", "arent": "aren't",
    "werent": "weren't", "minite": "minute", "minnit": "minute",
    "sed": "said", "siad": "said", "sayed": "said", "becomeing": "becoming",
    "comming": "coming", "begining": "beginning", "finaly": "finally",
    "basicly": "basically", "probaly": "probably", "probly": "probably",
    "acheive": "achieve", "arguement": "argument", "carefull": "careful",
    "hopefull": "hopeful", "useing": "using", "makeing": "making",
    "tounge": "tongue", "intresting": "interesting", "importent": "important",
    "skool": "school", "scool": "school", "wen": "when", "whith": "with",
    "wiht": "with", "fro": None, "form": None,
}
# None means "this looks like a typo but is a real word too - never auto-fix".
COMMON_MISSPELLINGS = {k: v for k, v in COMMON_MISSPELLINGS.items() if v}

# Practice words for beginners: word -> (example sentence, memory tip)
STARTER_WORDS = {
    "because": ("I stayed inside because it was raining.",
                "Big Elephants Can Always Understand Small Elephants."),
    "friend": ("My friend lives next door.",
               "A friend is there to the end: f r i, then end."),
    "believe": ("I believe you.", "Never believe a lie: b e l i e v e has lie inside it."),
    "receive": ("Did you receive my letter?", "i before e, except after c."),
    "necessary": ("It is necessary to drink water.",
                  "One collar and two sleeves: one c, two s."),
    "separate": ("Keep the eggs separate.", "There is a rat in separate."),
    "definitely": ("I will definitely come.", "It has the word finite in it."),
    "beautiful": ("What a beautiful day.", "Big Elephants Are Ugly: b e a u."),
    "different": ("We have different coats.", "Say it slowly: diff, er, ent."),
    "people": ("Many people came to the party.", "People eat omelettes: p e o."),
    "said": ("She said hello.", "Sally Ann Is Dancing."),
    "there": ("Put the box over there.", "There has here inside it, both are places."),
    "their": ("They forgot their bags.", "Their has heir inside it: something people own."),
    "which": ("Which one do you want?", "w h i c h: which has an h after the w."),
    "would": ("I would like some tea.", "Oh U Lucky Duck: o u l d."),
    "could": ("Could you help me?", "Oh U Lucky Duck: o u l d."),
    "should": ("You should rest.", "Oh U Lucky Duck: o u l d."),
    "until": ("Wait until I get back.", "Until has only one l at the end."),
    "tomorrow": ("See you tomorrow.", "One m, two r's: tom, or, row."),
    "Wednesday": ("The bin goes out on Wednesday.", "Say it like it looks: Wed, nes, day."),
    "February": ("My birthday is in February.", "Say it like it looks: Feb, ru, ary."),
    "address": ("Write your address here.", "Add a dress: add, ress."),
    "business": ("She runs a small business.", "Bus in ess: b u s i n e s s."),
    "calendar": ("Check the calendar.", "Calendar ends in a r, like a year."),
    "library": ("I borrowed a book from the library.", "Say both r's: li, bra, ry."),
    "minute": ("Wait a minute.", "m i n u t e."),
    "piece": ("Can I have a piece of pie?", "A piece of pie: piece starts with pie."),
    "weird": ("That noise was weird.", "Weird is a weird word: it breaks i before e."),
    "occasion": ("A wedding is a special occasion.", "Two c's, one s."),
    "restaurant": ("We ate at a restaurant.", "Rest, au, rant."),
    "surprise": ("The party was a surprise.", "Sur, prise: there is an r after the u."),
    "really": ("I really like it.", "Real plus ly makes really, with two l's."),
    "beginning": ("At the beginning of the film.", "Begin plus n plus ing."),
    "probably": ("It will probably rain.", "Pro, bab, ly."),
}

WORD_RE = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*")
WORD_AT_END_RE = re.compile(r"[^\W\d_]+(?:['’][^\W\d_]+)*$")
SENTENCE_ENDINGS = ".!?\n"


def match_case(original, suggestion):
    """Give the suggestion the same capitals as the word the person typed."""
    if len(original) > 1 and original.isupper():
        return suggestion.upper()
    if original[:1].isupper():
        return suggestion[:1].upper() + suggestion[1:]
    return suggestion


def edit_distance(a, b):
    """Damerau-Levenshtein (optimal string alignment) distance."""
    d = [[0] * (len(b) + 1) for _ in range(len(a) + 1)]
    for i in range(len(a) + 1):
        d[i][0] = i
    for j in range(len(b) + 1):
        d[0][j] = j
    for i in range(1, len(a) + 1):
        for j in range(1, len(b) + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
    return d[len(a)][len(b)]


def spell_out(word):
    """Turn 'don't' into 'd, o, n, apostrophe, t' for speech."""
    names = {"'": "apostrophe", "’": "apostrophe", "-": "dash", " ": "space"}
    parts = []
    for ch in word:
        if ch.isupper():
            parts.append("capital " + ch)
        else:
            parts.append(names.get(ch, ch))
    return ", ".join(parts)


def should_skip(text, start, end):
    """Words we should not touch: acronyms, web addresses, codes, numbers."""
    word = text[start:end]
    if len(word) > 1 and word.isupper():
        return True
    ts = start
    while ts > 0 and not text[ts - 1].isspace():
        ts -= 1
    te = end
    while te < len(text) and not text[te].isspace():
        te += 1
    token = text[ts:te].strip(".,!?;:\"'()[]{}<>‘’“”")
    if any(c.isdigit() for c in token):
        return True
    if any(c in token for c in "@/\\_#=.&"):
        return True
    return False


def starts_sentence(text, start):
    i = start - 1
    while i >= 0 and text[i] in " \t\"'(“‘":
        i -= 1
    return i < 0 or text[i] in SENTENCE_ENDINGS


# --------------------------------------------------------------------------
# Spelling engine
# --------------------------------------------------------------------------

class SpellEngine:
    """Uses Enchant (Hunspell/Aspell dictionaries) when available, otherwise
    falls back to a plain word list plus the built-in misspellings table."""

    LETTERS = "abcdefghijklmnopqrstuvwxyz'"

    def __init__(self, lang=None):
        self.lang = lang or self._default_lang()
        self.personal = set()
        self.enchant = None
        self.words = set()
        self.backend = "built-in list"
        try:
            import enchant  # pyenchant
            try:
                self.enchant = enchant.Dict(self.lang)
            except enchant.errors.DictNotFoundError:
                self.enchant = enchant.Dict("en_US")
            self.backend = "Enchant (%s)" % self.enchant.tag
        except Exception:
            self._load_wordlist()

    @staticmethod
    def _default_lang():
        lang = (os.environ.get("LANG") or "en_US").split(".")[0]
        return lang if lang and lang not in ("C", "POSIX") else "en_US"

    def _load_wordlist(self):
        paths = [os.environ.get("SPELL_BUDDY_WORDLIST", ""),
                 "/usr/share/dict/words", "/usr/dict/words",
                 "/usr/share/dict/american-english", "/usr/share/dict/british-english",
                 "/run/current-system/sw/share/dict/words"]
        for path in paths:
            if path and os.path.isfile(path):
                with open(path, encoding="utf-8", errors="ignore") as fh:
                    self.words = {w.strip().lower() for w in fh if w.strip()}
                self.backend = "word list " + path
                break
        self.words.update(w.lower() for w in STARTER_WORDS)
        for value in COMMON_MISSPELLINGS.values():
            self.words.update(value.lower().split())

    @property
    def limited(self):
        return self.enchant is None and len(self.words) < 5000

    def is_correct(self, word):
        word = word.replace("’", "'")
        lw = word.lower()
        if lw in COMMON_MISSPELLINGS:
            return word == COMMON_MISSPELLINGS[lw]  # "I" is right, "i" is not
        if lw in self.personal or len(word) <= 1:
            return True
        if self.enchant is not None:
            return self.enchant.check(word) or self.enchant.check(lw)
        if self.limited:
            return True  # we cannot judge, so do not nag
        return lw in self.words

    def suggestions(self, word, limit=6):
        word = word.replace("’", "'")
        lw = word.lower()
        found = []
        if lw in COMMON_MISSPELLINGS:
            found.append(COMMON_MISSPELLINGS[lw])
        if self.enchant is not None:
            found.extend(self.enchant.suggest(word))
        else:
            found.extend(self._edit_suggestions(lw))
        seen, result = set(), []
        for s in found:
            if s.lower() not in seen and s.lower() != lw:
                seen.add(s.lower())
                result.append(match_case(word, s))
        return result[:limit]

    def best_correction(self, word):
        """Return a correction only when we are confident about it."""
        lw = word.replace("’", "'").lower()
        if lw in COMMON_MISSPELLINGS:
            return match_case(word, COMMON_MISSPELLINGS[lw])
        sugg = self.suggestions(word, 3)
        if not sugg:
            return None
        best = sugg[0]
        dist = edit_distance(lw, best.lower())
        allowed = 1 if len(lw) <= 4 else 2
        if dist > allowed:
            return None
        # If the top two suggestions are equally close, it is a guess: don't auto-fix.
        if len(sugg) > 1 and len(lw) <= 5 and edit_distance(lw, sugg[1].lower()) == dist \
                and lw[:1] == sugg[1][:1].lower() and lw[:1] == best[:1].lower():
            return None
        return best

    def _edits1(self, w):
        splits = [(w[:i], w[i:]) for i in range(len(w) + 1)]
        deletes = [a + b[1:] for a, b in splits if b]
        transposes = [a + b[1] + b[0] + b[2:] for a, b in splits if len(b) > 1]
        replaces = [a + c + b[1:] for a, b in splits if b for c in self.LETTERS]
        inserts = [a + c + b for a, b in splits for c in self.LETTERS]
        return set(deletes + transposes + replaces + inserts)

    def _edit_suggestions(self, lw):
        if not self.words:
            return []
        common = {w.lower() for w in STARTER_WORDS} | {v.lower() for v in COMMON_MISSPELLINGS.values()}
        e1 = self._edits1(lw)
        cands = [w for w in e1 if w in self.words]
        if not cands and len(lw) <= 10:
            cands = list({e2 for e in e1 for e2 in self._edits1(e) if e2 in self.words})
        cands.sort(key=lambda w: (edit_distance(lw, w), w not in common,
                                  w[:1] != lw[:1], abs(len(w) - len(lw)), w))
        return cands[:8]


# --------------------------------------------------------------------------
# Speech
# --------------------------------------------------------------------------

class Speaker:
    """Talks with the voice chosen in app_voices (Speech Dispatcher or eSpeak NG)."""

    def __init__(self):
        self.enabled = True
        self.rate = 0  # -100 .. 100
        self.method = "Speech Dispatcher or eSpeak NG"

    @property
    def available(self):
        return True

    def say(self, text, interrupt=True):
        if not self.enabled or not text:
            return
        if interrupt:
            self.stop()
        app_voices.start(text, 175 + self.rate * 1.2)

    def stop(self):
        app_voices.stop_all()

    def close(self):
        self.stop()


# --------------------------------------------------------------------------
# Saved data (practice words, personal dictionary, settings)
# --------------------------------------------------------------------------

DEFAULT_SETTINGS = {
    "autocorrect": True,
    "speak": True,
    "spell_out": True,
    "screen_reader_mode": None,  # None = detect Orca
    "font_size": 14,
    "high_contrast": False,
    "speech_rate": 0,
}


class Store:
    def __init__(self):
        base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
        self.dir = os.path.join(base, "spell-buddy")
        self.path = os.path.join(self.dir, "data.json")
        self.words = {}
        self.personal = []
        self.settings = dict(DEFAULT_SETTINGS)
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
            self.words = data.get("words", {})
            self.personal = data.get("personal", [])
            self.settings.update(data.get("settings", {}))
        except (OSError, ValueError):
            pass

    def save(self):
        os.makedirs(self.dir, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"words": self.words, "personal": self.personal,
                       "settings": self.settings}, fh, indent=2, ensure_ascii=False)
        os.replace(tmp, self.path)

    def _entry(self, word):
        key = word if word in STARTER_WORDS else word.lower()
        if key not in self.words:
            self.words[key] = {"misses": 0, "streak": 0, "mastered": False, "context": ""}
        return key, self.words[key]

    def record_miss(self, word, context=""):
        if " " in word:
            return
        _, entry = self._entry(word)
        entry["misses"] += 1
        entry["streak"] = 0
        entry["mastered"] = False
        if context:
            entry["context"] = context[:160]
        self.save()

    def record_correct(self, word):
        _, entry = self._entry(word)
        entry["streak"] += 1
        if entry["streak"] >= 3:
            entry["mastered"] = True
        self.save()
        return entry["mastered"]

    def add_word(self, word):
        key, entry = self._entry(word)
        entry["mastered"] = False
        self.save()
        return key

    def remove_word(self, word):
        self.words.pop(word, None)
        self.save()


def orca_is_running():
    try:
        return subprocess.run(["pgrep", "-x", "orca"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False


HELP_TEXT = """Spell Buddy keyboard keys.

Anywhere:
F1: this help.
Control plus 1, 2, 3 or 4: go to the Write, Practise, My Words or Settings tab.
Escape: stop talking.

Write tab:
Just type. When you finish a word, mistakes are fixed for you and Spell Buddy tells you what it changed.
Control plus Z: undo the last automatic fix.
F7: spelling suggestions for the word at the cursor.
F8: jump to the next word that might be wrong.
F9: read your writing out loud.
Alt plus C: check and fix the whole text.
Control plus O: open a text file. Control plus S: save.

Practise tab:
Listen to the word, type it, then press Enter to check.
F5: hear the word again. F6: hear how it is spelled. F9: hear it in a sentence.
F4: hear a memory tip. Press Enter after a right answer for the next word.

Words you get wrong are added to My Words so you can practise them.
After three right answers in a row, a word is marked as learned."""


# --------------------------------------------------------------------------
# User interface
# --------------------------------------------------------------------------

def a11y(widget, name, description=None):
    acc = widget.get_accessible()
    if acc is not None:
        acc.set_name(name)
        if description:
            acc.set_description(description)
    if description:
        widget.set_tooltip_text(description)


def mnemonic_label(text, widget):
    label = Gtk.Label.new_with_mnemonic(text)
    label.set_mnemonic_widget(widget)
    label.set_xalign(0)
    return label


class SpellBuddyWindow(Gtk.ApplicationWindow):
    PAGES = ["Write", "Practise", "My Words", "Settings"]

    def __init__(self, app, store, engine, speaker):
        super().__init__(application=app, title=APP_NAME)
        self.store, self.engine, self.speaker = store, engine, speaker
        self.engine.personal = {w.lower() for w in store.personal}
        self.set_default_size(820, 600)
        self._internal_edit = False
        self._last_fix = None
        self._session_ignore = set()
        self._current = None
        self._answered = False
        self._last_practice = None
        self._score = [0, 0]
        self._filename = None

        s = store.settings
        if s.get("screen_reader_mode") is None:
            s["screen_reader_mode"] = orca_is_running()
        speaker.enabled = s["speak"]
        speaker.rate = s["speech_rate"]

        self.css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(), self.css, Gtk.STYLE_PROVIDER_PRIORITY_USER)

        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        outer.set_border_width(8)
        self.add(outer)

        self.notebook = Gtk.Notebook()
        a11y(self.notebook, "Spell Buddy sections")
        outer.pack_start(self.notebook, True, True, 0)
        self.notebook.append_page(self._build_write_page(), Gtk.Label(label="1 Write"))
        self.notebook.append_page(self._build_practice_page(), Gtk.Label(label="2 Practise"))
        self.notebook.append_page(self._build_words_page(), Gtk.Label(label="3 My Words"))
        self.notebook.append_page(self._build_settings_page(), Gtk.Label(label="4 Settings"))
        self.notebook.connect("switch-page", self._on_switch_page)

        self.status = Gtk.Label(xalign=0)
        self.status.set_line_wrap(True)
        self.status.set_selectable(True)
        a11y(self.status, "Status message")
        outer.pack_start(self.status, False, False, 0)

        self.connect("key-press-event", self._on_key)
        self.connect("destroy", lambda *_: self.speaker.close())
        self._apply_style()
        self.show_all()
        self.textview.grab_focus()

        intro = "Spell Buddy is ready. Start typing. Press F1 for help."
        if self.engine.limited:
            intro += (" Note: no full spelling dictionary was found, so only common "
                      "mistakes will be fixed. Install pyenchant and hunspell for full checking.")
        self.announce(intro)

    # ------------------------------------------------------------ helpers
    def announce(self, text, visual=None, speak=True):
        self.status.set_text(visual or text)
        if speak:
            self.speaker.say(text)

    def _sr(self):
        return bool(self.store.settings.get("screen_reader_mode"))

    def _apply_style(self):
        size = int(self.store.settings["font_size"])
        css = "* { font-size: %dpt; }\n" % size
        css += "*:focus { outline: 3px solid #1c71d8; outline-offset: 2px; }\n"
        if self.store.settings["high_contrast"]:
            css += """
            window, box, notebook, notebook header, notebook stack, scrolledwindow,
            viewport, textview, textview text, entry, treeview, label, list, row,
            dialog, grid, frame, checkbutton, spinbutton, scale {
                background-color: #000000; color: #ffffff; background-image: none; }
            notebook tab label, notebook tab { color: #ffff00; background-color: #000; }
            notebook tab:checked { border-bottom: 4px solid #ffff00; }
            button { background-image: none; background-color: #000000; color: #ffff00;
                     border: 2px solid #ffff00; }
            treeview:selected, row:selected, text selection, entry selection {
                background-color: #ffff00; color: #000000; }
            *:focus { outline: 4px solid #00ffff; }
            """
        self.css.load_from_data(css.encode())
        if hasattr(self, "misspelled_tag"):
            self.misspelled_tag.set_property(
                "foreground", "#ff6060" if self.store.settings["high_contrast"] else "#c01c28")

    def _on_switch_page(self, _nb, _page, num):
        if num == 2:
            self._refresh_word_lists()
        if not self._sr():
            self.speaker.say(self.PAGES[num] + " tab")
        if num == 1 and self._current is None:
            GLib.timeout_add(600, self._next_word)

    def _on_key(self, _w, event):
        key = event.keyval
        ctrl = bool(event.state & Gdk.ModifierType.CONTROL_MASK)
        page = self.notebook.get_current_page()
        if ctrl and key in (Gdk.KEY_1, Gdk.KEY_2, Gdk.KEY_3, Gdk.KEY_4):
            num = key - Gdk.KEY_1
            self.notebook.set_current_page(num)
            focus = [self.textview, self.answer, self.word_view, self.chk_auto][num]
            GLib.idle_add(focus.grab_focus)
            return True
        if key == Gdk.KEY_F1:
            self.show_help()
            return True
        if key == Gdk.KEY_Escape:
            self.speaker.stop()
            return True
        if page == 0:
            if ctrl and key in (Gdk.KEY_z, Gdk.KEY_Z):
                self.undo_last_fix()
                return True
            if ctrl and key in (Gdk.KEY_o, Gdk.KEY_O):
                self.open_file()
                return True
            if ctrl and key in (Gdk.KEY_s, Gdk.KEY_S):
                self.save_file()
                return True
            if key == Gdk.KEY_F7:
                self.show_suggestions()
                return True
            if key == Gdk.KEY_F8:
                self.next_problem()
                return True
            if key == Gdk.KEY_F9:
                self.read_aloud()
                return True
        elif page == 1:
            actions = {Gdk.KEY_F4: self.say_tip, Gdk.KEY_F5: self.say_word,
                       Gdk.KEY_F6: self.say_spelling, Gdk.KEY_F9: self.say_sentence}
            if key in actions:
                actions[key]()
                return True
        return False

    def show_help(self):
        self.speaker.say(HELP_TEXT.replace("\n", " "))
        dlg = Gtk.MessageDialog(transient_for=self, modal=True,
                                message_type=Gtk.MessageType.INFO,
                                buttons=Gtk.ButtonsType.CLOSE, text="Spell Buddy help")
        dlg.format_secondary_text(HELP_TEXT)
        dlg.run()
        dlg.destroy()
        self.speaker.stop()

    # ------------------------------------------------------------ Write tab
    def _build_write_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_border_width(6)

        tools = Gtk.Box(spacing=6)
        for text, cb, desc in [
            ("_Open…", self.open_file, "Open a text file. Shortcut Control O."),
            ("_Save…", self.save_file, "Save your writing. Shortcut Control S."),
            ("_Check all", self.check_all, "Check and fix every word in your writing."),
            ("Sugg_estions", self.show_suggestions, "Suggestions for the word at the cursor. Shortcut F7."),
            ("_Next problem", self.next_problem, "Jump to the next word that might be wrong. Shortcut F8."),
            ("_Read aloud", self.read_aloud, "Read your writing out loud. Shortcut F9."),
            ("_Undo fix", self.undo_last_fix, "Undo the last automatic fix. Shortcut Control Z."),
        ]:
            btn = Gtk.Button.new_with_mnemonic(text)
            btn.connect("clicked", lambda _b, f=cb: f())
            a11y(btn, text.replace("_", "").rstrip("…"), desc)
            tools.pack_start(btn, False, False, 0)
        box.pack_start(tools, False, False, 0)

        self.textview = Gtk.TextView()
        self.textview.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.textview.set_left_margin(8)
        self.textview.set_right_margin(8)
        self.textview.set_pixels_below_lines(4)
        a11y(self.textview, "Your writing",
             "Type here. Spelling mistakes are fixed when you finish each word.")
        self.buffer = self.textview.get_buffer()
        self.misspelled_tag = self.buffer.create_tag(
            "misspelled", underline=Pango.Underline.ERROR, foreground="#c01c28")
        self.buffer.connect_after("insert-text", self._on_insert_text)

        box.pack_start(mnemonic_label("_Write here (Control+1):", self.textview), False, False, 0)
        scroller = Gtk.ScrolledWindow()
        scroller.set_hexpand(True)
        scroller.set_vexpand(True)
        scroller.add(self.textview)
        box.pack_start(scroller, True, True, 0)
        return box

    def _on_insert_text(self, buf, it, text, _length):
        if self._internal_edit or len(text) != 1:
            return
        if text.isalnum() or text in "'’":
            return
        # A word just finished. Check it once GTK has finished inserting.
        at = it.copy()
        at.backward_char()
        mark = buf.create_mark(None, at, False)
        GLib.idle_add(self._check_word_before_mark, mark)

    def _check_word_before_mark(self, mark):
        buf = self.buffer
        if mark.get_deleted():
            return False
        end = buf.get_iter_at_mark(mark)
        buf.delete_mark(mark)
        line_start = end.copy()
        line_start.set_line_offset(0)
        prefix = buf.get_text(line_start, end, False)
        trimmed = prefix.rstrip("'’")
        m = WORD_AT_END_RE.search(trimmed)
        if not m:
            return False
        if m.start() > 0 and (trimmed[m.start() - 1].isdigit() or trimmed[m.start() - 1] == "_"):
            return False
        word = m.group(0)
        base = line_start.get_offset()
        self._process_word(trimmed, m.start(), m.end(), base, announce=True)
        return False

    def _process_word(self, text, start, end, base, announce):
        """Check one word. text[start:end] is the word, base is the buffer
        offset of text[0]. Returns ('fixed', old, new), ('flagged', word) or None."""
        buf = self.buffer
        word = text[start:end]
        s_it = buf.get_iter_at_offset(base + start)
        e_it = buf.get_iter_at_offset(base + end)
        buf.remove_tag(self.misspelled_tag, s_it, e_it)
        if should_skip(text, start, end) or word.lower() in self._session_ignore \
                or self.engine.is_correct(word):
            return None
        fix = None
        if self.store.settings["autocorrect"]:
            fix = self.engine.best_correction(word)
            # Don't guess at names in the middle of a sentence.
            if fix and word[:1].isupper() and not starts_sentence(text, start) \
                    and word.lower() not in COMMON_MISSPELLINGS:
                fix = None
        if fix:
            self._internal_edit = True
            buf.begin_user_action()
            buf.delete(s_it, e_it)
            s_it = buf.get_iter_at_offset(base + start)
            buf.insert(s_it, fix)
            buf.end_user_action()
            self._internal_edit = False
            s_it = buf.get_iter_at_offset(base + start)
            e_it = buf.get_iter_at_offset(base + start + len(fix))
            self._last_fix = (buf.create_mark(None, s_it, True),
                              buf.create_mark(None, e_it, False), word, fix)
            line_s = s_it.copy()
            line_s.set_line_offset(0)
            line_e = s_it.copy()
            if not line_e.ends_line():
                line_e.forward_to_line_end()
            context = buf.get_text(line_s, line_e, False).strip()
            self.store.record_miss(fix, context if fix.lower() in context.lower() else "")
            if announce:
                spoken = "Fixed %s to %s." % (word, fix)
                if self.store.settings["spell_out"]:
                    spoken += " %s is spelled %s." % (fix, spell_out(fix))
                self.announce(spoken, "Fixed “%s” → “%s”.  (Control+Z to undo)" % (word, fix))
            return ("fixed", word, fix)
        buf.apply_tag(self.misspelled_tag, s_it, e_it)
        if announce:
            self.announce("Check spelling: %s. Press F7 for suggestions." % word,
                          "“%s” might be misspelled. Press F7 for suggestions." % word)
        return ("flagged", word)

    def check_all(self):
        buf = self.buffer
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        fixed, flagged = [], []
        for m in reversed(list(WORD_RE.finditer(text))):
            result = self._process_word(text, m.start(), m.end(), 0, announce=False)
            if result and result[0] == "fixed":
                fixed.append("%s to %s" % (result[1], result[2]))
            elif result:
                flagged.append(result[1])
        fixed.reverse()
        flagged.reverse()
        self._last_fix = None
        if not fixed and not flagged:
            self.announce("Great job! No spelling mistakes found.")
            return
        msg = []
        if fixed:
            msg.append("Fixed %d word%s: %s." % (len(fixed), "" if len(fixed) == 1 else "s",
                                                  ", ".join(fixed)))
        if flagged:
            msg.append("%d word%s need%s your help: %s. Press F8 to go to them." % (
                len(flagged), "" if len(flagged) == 1 else "s",
                "s" if len(flagged) == 1 else "", ", ".join(flagged)))
        self.announce(" ".join(msg))

    def undo_last_fix(self):
        if not self._last_fix:
            self.announce("There is no automatic fix to undo.")
            return
        m_start, m_end, original, fixed = self._last_fix
        self._last_fix = None
        buf = self.buffer
        s_it, e_it = buf.get_iter_at_mark(m_start), buf.get_iter_at_mark(m_end)
        buf.delete_mark(m_start)
        buf.delete_mark(m_end)
        if buf.get_text(s_it, e_it, False) != fixed:
            self.announce("That word has changed since, so the fix was not undone.")
            return
        self._internal_edit = True
        offset = s_it.get_offset()
        buf.delete(s_it, e_it)
        buf.insert(buf.get_iter_at_offset(offset), original)
        self._internal_edit = False
        self._session_ignore.add(original.lower())
        self.announce("Changed back to %s. It will not be fixed again this time. "
                      "Use F7 to add it to your dictionary." % original)

    def _word_at_cursor(self):
        buf = self.buffer
        text = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        pos = buf.get_iter_at_mark(buf.get_insert()).get_offset()
        for m in WORD_RE.finditer(text):
            if m.start() <= pos <= m.end():
                return m.start(), m.end(), m.group(0)
            if m.start() > pos:
                break
        return None

    def show_suggestions(self):
        found = self._word_at_cursor()
        if not found:
            self.announce("Put the cursor on a word first, then press F7.")
            return
        start, end, word = found
        sugg = self.engine.suggestions(word, 8)
        correct = self.engine.is_correct(word)

        dlg = Gtk.Dialog(title="Spelling of “%s”" % word, transient_for=self, modal=True)
        dlg.add_button("_Cancel", Gtk.ResponseType.CANCEL)
        dlg.add_button("_Add to my dictionary", 1)
        dlg.add_button("_Ignore", 2)
        replace_btn = dlg.add_button("_Replace", Gtk.ResponseType.OK)
        area = dlg.get_content_area()
        area.set_spacing(6)
        area.set_border_width(10)

        listbox = Gtk.ListBox()
        a11y(listbox, "Suggestions")
        for s in sugg:
            row = Gtk.ListBoxRow()
            lbl = Gtk.Label(label=s, xalign=0)
            lbl.set_margin_top(4)
            lbl.set_margin_bottom(4)
            row.add(lbl)
            row.word = s
            a11y(row, s)
            listbox.add(row)
        heading = ("“%s” looks right. Other words:" if correct else
                   "_Suggestions for “%s”:") % word
        if not sugg:
            heading = "No suggestions found for “%s”." % word
        area.pack_start(mnemonic_label(heading, listbox), False, False, 0)
        area.pack_start(listbox, True, True, 0)
        replace_btn.set_sensitive(bool(sugg))
        listbox.connect("row-activated", lambda *_: dlg.response(Gtk.ResponseType.OK))

        def on_selected(_lb, row):
            if row is not None and not self._sr():
                self.speaker.say("%s. %s" % (row.word, spell_out(row.word)))
        listbox.connect("row-selected", on_selected)

        dlg.show_all()
        intro = "%s. %s" % (word, "No suggestions." if not sugg else
                            "%d suggestions. First is %s." % (len(sugg), sugg[0]))
        self.speaker.say(intro)
        if sugg:
            first = listbox.get_row_at_index(0)
            listbox.select_row(first)
            first.grab_focus()
        resp = dlg.run()
        row = listbox.get_selected_row()
        dlg.destroy()

        buf = self.buffer
        s_it, e_it = buf.get_iter_at_offset(start), buf.get_iter_at_offset(end)
        if resp == Gtk.ResponseType.OK and row is not None:
            self._internal_edit = True
            buf.delete(s_it, e_it)
            buf.insert(buf.get_iter_at_offset(start), row.word)
            self._internal_edit = False
            buf.place_cursor(buf.get_iter_at_offset(start + len(row.word)))
            self.store.record_miss(row.word)
            self.announce("Changed to %s, spelled %s. Added to your practice words."
                          % (row.word, spell_out(row.word)))
        elif resp == 1:
            if word.lower() not in [w.lower() for w in self.store.personal]:
                self.store.personal.append(word)
                self.store.save()
            self.engine.personal.add(word.lower())
            buf.remove_tag(self.misspelled_tag, s_it, e_it)
            self.announce("%s added to your dictionary." % word)
        elif resp == 2:
            self._session_ignore.add(word.lower())
            buf.remove_tag(self.misspelled_tag, s_it, e_it)
            self.announce("Ignoring %s." % word)
        self.textview.grab_focus()

    def next_problem(self):
        buf = self.buffer
        it = buf.get_iter_at_mark(buf.get_insert())
        if it.has_tag(self.misspelled_tag):
            it.forward_to_tag_toggle(self.misspelled_tag)
        if not it.forward_to_tag_toggle(self.misspelled_tag) or not it.has_tag(self.misspelled_tag):
            it = buf.get_start_iter()
            if not it.has_tag(self.misspelled_tag) and \
                    not it.forward_to_tag_toggle(self.misspelled_tag):
                self.announce("No more words to check.")
                return
        buf.place_cursor(it)
        self.textview.scroll_to_iter(it, 0.2, False, 0, 0)
        self.textview.grab_focus()
        found = self._word_at_cursor()
        if found:
            self.announce("%s. Press F7 for suggestions." % found[2])

    def read_aloud(self):
        buf = self.buffer
        if buf.get_has_selection():
            s, e = buf.get_selection_bounds()
        else:
            s, e = buf.get_start_iter(), buf.get_end_iter()
        text = buf.get_text(s, e, False).strip()
        self.announce(text or "There is no writing yet.",
                      "Reading aloud… press Escape to stop." if text else None)

    def open_file(self):
        dlg = Gtk.FileChooserDialog(title="Open a text file", transient_for=self,
                                    action=Gtk.FileChooserAction.OPEN)
        dlg.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_Open", Gtk.ResponseType.OK)
        flt = Gtk.FileFilter()
        flt.set_name("Text files")
        flt.add_mime_type("text/plain")
        dlg.add_filter(flt)
        if dlg.run() == Gtk.ResponseType.OK:
            path = dlg.get_filename()
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    self._internal_edit = True
                    self.buffer.set_text(fh.read())
                    self._internal_edit = False
                self._filename = path
                self.buffer.place_cursor(self.buffer.get_start_iter())
                self.announce("Opened %s. Press Alt C to check all spelling."
                              % os.path.basename(path))
            except OSError as exc:
                self._internal_edit = False
                self.announce("Could not open the file: %s" % exc.strerror)
        dlg.destroy()
        self.textview.grab_focus()

    def save_file(self):
        dlg = Gtk.FileChooserDialog(title="Save your writing", transient_for=self,
                                    action=Gtk.FileChooserAction.SAVE)
        dlg.add_buttons("_Cancel", Gtk.ResponseType.CANCEL, "_Save", Gtk.ResponseType.OK)
        dlg.set_do_overwrite_confirmation(True)
        if self._filename:
            dlg.set_filename(self._filename)
        else:
            dlg.set_current_name("my-writing.txt")
        if dlg.run() == Gtk.ResponseType.OK:
            path = dlg.get_filename()
            buf = self.buffer
            try:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False))
                self._filename = path
                self.announce("Saved %s." % os.path.basename(path))
            except OSError as exc:
                self.announce("Could not save: %s" % exc.strerror)
        dlg.destroy()
        self.textview.grab_focus()

    # ------------------------------------------------------------ Practice tab
    def _build_practice_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(12)

        intro = Gtk.Label(label="Listen to the word, type it, then press Enter.", xalign=0)
        intro.set_line_wrap(True)
        box.pack_start(intro, False, False, 0)

        self.sentence_label = Gtk.Label(xalign=0)
        self.sentence_label.set_line_wrap(True)
        self.sentence_label.set_selectable(True)
        a11y(self.sentence_label, "Example sentence")
        box.pack_start(self.sentence_label, False, False, 0)

        self.answer = Gtk.Entry()
        self.answer.set_activates_default(False)
        self.answer.connect("activate", lambda *_: self.check_answer())
        a11y(self.answer, "Type the word you hear",
             "Type the spelling, then press Enter. F5 hears the word again.")
        box.pack_start(mnemonic_label("_Type the word (Control+2):", self.answer), False, False, 0)
        box.pack_start(self.answer, False, False, 0)

        btns = Gtk.Box(spacing=6)
        for text, cb, desc in [
            ("_Hear word", self.say_word, "Hear the word again. Shortcut F5."),
            ("Hear in _sentence", self.say_sentence, "Hear the word in a sentence. Shortcut F9."),
            ("Hear s_pelling", self.say_spelling, "Hear each letter. Shortcut F6."),
            ("Memory _tip", self.say_tip, "Hear a tip to remember it. Shortcut F4."),
            ("_Check", self.check_answer, "Check your spelling. Shortcut Enter."),
            ("Ne_xt word", self._next_word, "Skip to another word."),
        ]:
            btn = Gtk.Button.new_with_mnemonic(text)
            btn.connect("clicked", lambda _b, f=cb: f())
            a11y(btn, text.replace("_", ""), desc)
            btns.pack_start(btn, False, False, 0)
        box.pack_start(btns, False, False, 0)

        self.feedback = Gtk.Label(xalign=0)
        self.feedback.set_line_wrap(True)
        self.feedback.set_selectable(True)
        a11y(self.feedback, "Result")
        box.pack_start(self.feedback, False, False, 0)

        self.score_label = Gtk.Label(label="Score: 0 of 0", xalign=0)
        box.pack_start(self.score_label, False, False, 0)
        return box

    def _practice_sentence(self, word):
        entry = self.store.words.get(word) or self.store.words.get(word.lower()) or {}
        if entry.get("context"):
            return entry["context"]
        if word in STARTER_WORDS:
            return STARTER_WORDS[word][0]
        return ""

    def _next_word(self):
        active = [(w, d) for w, d in self.store.words.items() if not d.get("mastered")]
        starters = [w for w in STARTER_WORDS
                    if not self.store.words.get(w, {}).get("mastered")] or list(STARTER_WORDS)
        choices = [w for w, _ in active if w != self._last_practice]
        if choices and random.random() < 0.75:
            weights = [max(1, 1 + 2 * self.store.words[w]["misses"] - self.store.words[w]["streak"])
                       for w in choices]
            word = random.choices(choices, weights=weights)[0]
        else:
            word = random.choice([w for w in starters if w != self._last_practice] or starters)
        self._current = word
        self._last_practice = word
        self._answered = False
        self.answer.set_text("")
        sentence = self._practice_sentence(word)
        blanked = re.sub(r"\b%s\b" % re.escape(word), "_____", sentence, flags=re.I)
        self.sentence_label.set_text(blanked)
        self.feedback.set_text("")
        self.speaker.say("Spell: %s. %s %s." % (word, sentence, word))
        self.answer.grab_focus()
        return False

    def say_word(self):
        if self._current:
            self.speaker.say(self._current)

    def say_sentence(self):
        if self._current:
            s = self._practice_sentence(self._current)
            self.speaker.say(s or "No sentence for this word. The word is %s." % self._current)

    def say_spelling(self):
        if self._current:
            self.feedback.set_text("Spelling: " + " ".join(self._current.upper()))
            self.speaker.say("%s is spelled %s." % (self._current, spell_out(self._current)))

    def say_tip(self):
        if not self._current:
            return
        tip = STARTER_WORDS.get(self._current, (None, None))[1]
        if not tip:
            tip = "Say it slowly in parts and spell each part: %s." % spell_out(self._current)
        self.feedback.set_text("Tip: " + tip)
        self.speaker.say(tip)

    def check_answer(self):
        if not self._current:
            self._next_word()
            return
        typed = self.answer.get_text().strip().replace("’", "'")
        if self._answered:
            self._next_word()
            return
        if not typed:
            self.say_word()
            return
        target = self._current
        self._score[1] += 1
        if typed.lower() == target.lower():
            self._score[0] += 1
            self._answered = True
            mastered = self.store.record_correct(target)
            msg = "Correct! %s." % target
            if mastered:
                msg += " You have learned this word!"
            msg += " Press Enter for the next word."
            self.feedback.set_markup("<b>✔ %s</b>" % GLib.markup_escape_text(msg))
            self.speaker.say(msg)
        else:
            self.store.record_miss(target)
            # Find where the spelling first goes wrong.
            i = 0
            while i < min(len(typed), len(target)) and typed[i].lower() == target[i].lower():
                i += 1
            if i < len(target) and i < len(typed):
                where = "Letter %d should be %s, not %s." % (i + 1, target[i], typed[i])
            elif i < len(target):
                where = "It is too short. After %s comes %s." % (target[:i] or "the start", target[i])
            else:
                where = "It is too long. The word ends after %s." % target
            marked = "".join(
                "<u><b>%s</b></u>" % GLib.markup_escape_text(c)
                if j >= len(typed) or c.lower() != typed[j].lower() else GLib.markup_escape_text(c)
                for j, c in enumerate(target))
            self.feedback.set_markup(
                "✘ Not quite.\nYou typed:  %s\nCorrect:     %s\n%s" % (
                    GLib.markup_escape_text(typed), marked, GLib.markup_escape_text(where)))
            self.speaker.say("Not quite. You wrote %s. %s The right spelling is %s. Try typing it again."
                             % (spell_out(typed), where, spell_out(target)))
            self.answer.select_region(0, -1)
        self.score_label.set_text("Score: %d of %d" % tuple(self._score))

    # ------------------------------------------------------------ My Words tab
    def _build_words_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(12)

        self.word_store = Gtk.ListStore(str, int, int, str)
        self.word_view = Gtk.TreeView(model=self.word_store)
        for i, title in enumerate(["Word", "Times wrong", "Right in a row", "Status"]):
            col = Gtk.TreeViewColumn(title, Gtk.CellRendererText(), text=i)
            col.set_sort_column_id(i)
            self.word_view.append_column(col)
        a11y(self.word_view, "Words to practise")
        self.word_view.connect("row-activated", lambda *_: self._practise_selected())
        box.pack_start(mnemonic_label("Words to _practise (Control+3):", self.word_view),
                       False, False, 0)
        sc = Gtk.ScrolledWindow()
        sc.set_vexpand(True)
        sc.add(self.word_view)
        box.pack_start(sc, True, True, 0)

        row = Gtk.Box(spacing=6)
        self.new_word = Gtk.Entry()
        self.new_word.connect("activate", lambda *_: self._add_word())
        a11y(self.new_word, "New word to practise")
        row.pack_start(mnemonic_label("_New word:", self.new_word), False, False, 0)
        row.pack_start(self.new_word, True, True, 0)
        for text, cb in [("_Add", self._add_word), ("_Remove", self._remove_word),
                         ("Practise _this word", self._practise_selected),
                         ("_Hear spelling", self._hear_selected)]:
            b = Gtk.Button.new_with_mnemonic(text)
            b.connect("clicked", lambda _b, f=cb: f())
            a11y(b, text.replace("_", ""))
            row.pack_start(b, False, False, 0)
        box.pack_start(row, False, False, 0)

        self.dict_store = Gtk.ListStore(str)
        self.dict_view = Gtk.TreeView(model=self.dict_store)
        self.dict_view.append_column(Gtk.TreeViewColumn("Word", Gtk.CellRendererText(), text=0))
        a11y(self.dict_view, "My dictionary: words that are never corrected")
        box.pack_start(mnemonic_label("My _dictionary (words never corrected):", self.dict_view),
                       False, False, 0)
        sc2 = Gtk.ScrolledWindow()
        sc2.set_min_content_height(100)
        sc2.add(self.dict_view)
        box.pack_start(sc2, False, True, 0)
        b = Gtk.Button.new_with_mnemonic("Remove from dictionar_y")
        b.connect("clicked", lambda *_: self._remove_personal())
        box.pack_start(b, False, False, 0)
        return box

    def _refresh_word_lists(self):
        self.word_store.clear()
        items = sorted(self.store.words.items(),
                       key=lambda kv: (kv[1].get("mastered", False), -kv[1]["misses"], kv[0]))
        for w, d in items:
            self.word_store.append([w, d["misses"], d["streak"],
                                    "Learned" if d.get("mastered") else "Practising"])
        self.dict_store.clear()
        for w in sorted(self.store.personal, key=str.lower):
            self.dict_store.append([w])

    def _selected(self, view):
        model, it = view.get_selection().get_selected()
        return model[it][0] if it else None

    def _add_word(self):
        word = self.new_word.get_text().strip()
        if not word:
            self.announce("Type a word in the New word box first.")
            return
        if not self.engine.is_correct(word):
            fix = self.engine.best_correction(word)
            if fix:
                self.announce("%s may be misspelled. Did you mean %s? Adding %s." % (word, fix, fix))
                word = fix
        self.store.add_word(word)
        self.new_word.set_text("")
        self._refresh_word_lists()
        self.announce("Added %s to your practice words." % word)

    def _remove_word(self):
        word = self._selected(self.word_view)
        if word:
            self.store.remove_word(word)
            self._refresh_word_lists()
            self.announce("Removed %s." % word)

    def _practise_selected(self):
        word = self._selected(self.word_view)
        if not word:
            self.announce("Choose a word in the list first.")
            return
        self.notebook.set_current_page(1)
        self._current = word
        self._answered = False
        self.answer.set_text("")
        sentence = self._practice_sentence(word)
        self.sentence_label.set_text(re.sub(r"\b%s\b" % re.escape(word), "_____", sentence, flags=re.I))
        self.feedback.set_text("")
        self.speaker.say("Spell: %s. %s" % (word, sentence))
        self.answer.grab_focus()

    def _hear_selected(self):
        word = self._selected(self.word_view)
        if word:
            self.speaker.say("%s is spelled %s." % (word, spell_out(word)))

    def _remove_personal(self):
        word = self._selected(self.dict_view)
        if word:
            self.store.personal = [w for w in self.store.personal if w != word]
            self.store.save()
            self.engine.personal.discard(word.lower())
            self._refresh_word_lists()
            self.announce("%s removed from your dictionary." % word)

    # ------------------------------------------------------------ Settings tab
    def _build_settings_page(self):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(12)
        s = self.store.settings

        def check(text, key, desc):
            cb = Gtk.CheckButton.new_with_mnemonic(text)
            cb.set_active(bool(s.get(key)))
            a11y(cb, text.replace("_", ""), desc)

            def toggled(btn):
                s[key] = btn.get_active()
                self.store.save()
                if key == "speak":
                    self.speaker.enabled = s[key]
                if key == "high_contrast":
                    self._apply_style()
                self.announce("%s %s." % (text.replace("_", ""), "on" if s[key] else "off"),
                              speak=not self._sr())
            cb.connect("toggled", toggled)
            box.pack_start(cb, False, False, 0)
            return cb

        self.chk_auto = check("_Fix spelling automatically as I type", "autocorrect",
                              "When on, misspelled words are corrected when you finish them.")
        check("_Speak corrections and lessons out loud", "speak",
              "Spell Buddy talks using Speech Dispatcher. Works together with Orca.")
        check("Spell _out the letters of fixed words", "spell_out",
              "After a fix, hear the right spelling letter by letter, to help you learn.")
        check("I use a screen _reader such as Orca (don't repeat what it says)",
              "screen_reader_mode", "Spell Buddy will only speak things Orca cannot tell you.")
        check("_High contrast colours", "high_contrast", "Yellow and white on black.")

        size = Gtk.SpinButton.new_with_range(10, 48, 1)
        size.set_value(s["font_size"])
        a11y(size, "Text size in points")

        def size_changed(sp):
            s["font_size"] = int(sp.get_value())
            self.store.save()
            self._apply_style()
        size.connect("value-changed", size_changed)
        row = Gtk.Box(spacing=6)
        row.pack_start(mnemonic_label("Text si_ze:", size), False, False, 0)
        row.pack_start(size, False, False, 0)
        box.pack_start(row, False, False, 0)

        rate = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, -80, 80, 10)
        rate.set_value(s["speech_rate"])
        rate.set_hexpand(True)
        a11y(rate, "Speech speed. Left is slower, right is faster.")

        def rate_changed(sc):
            s["speech_rate"] = int(sc.get_value())
            self.speaker.rate = s["speech_rate"]
            self.store.save()
        rate.connect("value-changed", rate_changed)
        rate.connect("button-release-event", lambda *_: self.speaker.say("This is my speed.") and False)
        rate.connect("key-release-event", lambda *_: self.speaker.say("This is my speed.") and False)
        row = Gtk.Box(spacing=6)
        row.pack_start(mnemonic_label("Speech spee_d:", rate), False, False, 0)
        row.pack_start(rate, True, True, 0)
        box.pack_start(row, False, False, 0)
        box.pack_start(app_voices.voice_row(get_rate=lambda: 175 + self.speaker.rate * 1.2),
                       False, False, 0)

        info = Gtk.Label(xalign=0, selectable=True)
        info.set_line_wrap(True)
        info.set_text("Spelling dictionary: %s\nSpeech: %s\nYour words are saved in %s" % (
            self.engine.backend, self.speaker.method, self.store.path))
        box.pack_start(info, False, False, 12)
        return box


class SpellBuddyApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)
        self.window = None

    def do_activate(self):
        if self.window is None:
            self.window = SpellBuddyWindow(self, Store(), SpellEngine(), Speaker())
        self.window.present()


def self_test():
    """Run quick checks of the spelling logic (no window needed)."""
    eng = SpellEngine()
    cases = {"teh": "the", "Recieve": "Receive", "becuase": "because", "i": "I",
             "dont": "don't", "WIERD": "WEIRD", "alot": "a lot"}
    ok = True
    for typed, want in cases.items():
        got = eng.best_correction(typed)
        print("%-10s -> %-10s %s" % (typed, got, "ok" if got == want else "FAIL (want %s)" % want))
        ok &= got == want
    for word in ["the", "because", "Wednesday"]:
        good = eng.is_correct(word)
        print("%-10s correct? %s" % (word, good))
        ok &= good
    assert should_skip("see www.example.com now", 8, 15)
    assert should_skip("NASA rocks", 0, 4)
    assert spell_out("Don't") == "capital D, o, n, apostrophe, t"
    print("backend:", eng.backend)
    print("ALL OK" if ok else "SOME FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        sys.exit(self_test())
    sys.exit(SpellBuddyApp().run([sys.argv[0]]))
