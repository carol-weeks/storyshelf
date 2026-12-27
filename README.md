# Story Shelf

Accessible (screen reader and keyboard friendly) GTK3 app for NixOS to write,
read aloud and publish stories, poems, novels and songs.

Run: `nix-shell --run "python3 storyshelf.py"`  |  Install: `nix-build && ./result/bin/storyshelf`

Songs: the **My Songs** tab (Alt+3) is where you write, read and publish
your songs. New Song (Alt+N on that tab, or Ctrl+Shift+M anywhere) opens the
writing window with a Lyrics box. Put one line of the song on each line, and
name each part on its own line in square brackets, like [Verse 1] or
[Chorus]. The Add Verse, Add Chorus and Add Bridge buttons do this for you.
Published songs get their own Songs section on the websites, and each part
of a song is a heading, so screen reader users can jump from verse to chorus.

Spelling help (Spell Buddy is built in, in case you need it):
- While writing, press F7 or the Check Spelling button. Story Shelf goes
  through the text (in a novel, the chapter you are on) one doubtful word at
  a time: it tells you the word, spells it out, shows the sentence and lists
  suggestions. Change, Change All, Ignore, Ignore Always, Add to My
  Dictionary, or Hear Spelling. Words you change go to Spell Buddy's My
  Words, so you can practise them.
- Tools > Open Spell Buddy (Ctrl+Shift+S, or Open Spell Buddy in the
  writing window) opens the full Spell Buddy app: Write (fixes spelling as
  you type), Practise, My Words and Settings. It shares its words and
  dictionary with the separate Spell Buddy app.
- `spell_buddy.py` is a copy from https://github.com/sona-groop/spell-buddy .
  Copy it again when Spell Buddy changes.

Training For Writers: the **Training For Writers** tab (Alt+4) is a guide for
writers. It has 15 steps: the keyboard, spelling, six kinds of sentences,
little stories, short stories, poems, songs, novels, practice with your own
works, and writing something new. Each step has a short guide to read (Tab from
the list) and shows how much you have finished. Enter opens the talking lessons
of that step in the Training For Writers program, signed in with your name.
Story Shelf only reads that program's progress; it never changes it.

Typing practice: Tools > Practice in Training For Writers (Ctrl+T) opens the
selected work in Training For Writers, if that program is
installed. There you can hear it, answer questions about it and practice
typing it. That program only reads the works; it never changes them.

Signing in: each person signs in when Story Shelf opens, with their name and
an optional PIN of at least 4 numbers. Each person sees and changes only their
own works (they can read everyone's), and their works go on their own website.
Works made before sign-in existed belong to the person whose name is on them.
Ctrl+U switches person or signs out.

Author name: when you write a story, poem or novel, the Author box starts
with the name of the person who is signed in. You can type any author name
there, such as your full name or a pen name (Alt+A goes to the box). The work
is published under that name, on that author's own website.

Log: Ctrl+G (File > Sign-in, Publishing and Save Log) shows who signed in,
saved, published and deleted, and when. Choose Sign-in log, Publishing log,
Save progress or Everything, and one person or everyone. The log stays on
this computer (activity.jsonl in ~/.local/share/storyshelf).

Save progress: while you write, Story Shelf saves a copy every 30 seconds.
If the computer stops before you press Save, it offers to bring your writing
back the next time you sign in. The list of works shows when each was last
saved. The websites show the date each work was published, and the whole
library has a Recently published list.

Publishing: Ctrl+P publishes a work and rebuilds an accessible website
(index.html, one page per work, works.json) in the website folder.
- Ctrl+H shares it on your network (port 8080).
- Ctrl+O (Publish > Publish Online) puts the website on free GitHub Pages
  and gives you links to share with anyone. It uses the `gh` login on this
  computer.
  - Every author gets their own website with their name in the link, for
    example https://carol-weeks.github.io/carol-ann-weeks-stories/
  - The whole library has its own link too, listing every author:
    https://carol-weeks.github.io/storyshelf-library/
  After that, publishing, editing or deleting a work updates the websites
  by itself.
- The **My Profile and Website** tab (Alt+2, or Ctrl+L) is each person's
  profile. It shows your own website link, with your name in it, and every
  story, poem and novel you have published with the web link where it is
  published. Press Enter on a work to open it in the web browser, or Ctrl+C
  to copy its link. Copy My Link and Open My Website work on your own link.
  Below that are the links to the whole library and the other authors.
  Alt+1 goes back to the My Works tab.
- The backup website (Publish > Set Up the Backup Website) puts a second
  copy of the whole library on Netlify, for free, so readers can still
  find the works if GitHub Pages is down. Netlify was chosen because making
  the account is blind friendly: choose Sign up with GitHub, then
  Authorize. There is no picture puzzle (CAPTCHA), and you use the GitHub
  account you already have for the main website. The setup window has a
  button for each step: Make a Netlify Account, and Get My Netlify Key
  (New access token, no expiration, Generate token, copy it). Paste the
  key, choose the website name (the link is name.netlify.app), and choose
  Save and Upload. Story Shelf makes the website for you. The key stays on
  this computer, in config.json, readable only by you. After that the
  backup updates by itself whenever you publish, change or unpublish a
  work, and its link is on the My Profile and Website tab, under Backup
  website link, and in the Other websites list. A backup set up earlier on
  Neocities keeps working until you set up the new one.
- Each person chooses where their own published works go: the main website
  (GitHub), the backup website (Netlify), or both. Both is the start
  setting. Choose it with Publish > Choose Where My Works Go, or Alt+R on
  the My Profile and Website tab. Works move to the chosen website the next
  time the websites update, and leave the other one.
- The websites work for blind and sighted readers: headings, landmarks and a
  skip link for screen readers, full keyboard use, and buttons to read aloud,
  make the text bigger or smaller, and switch between light and dark colors.
- Others can read it in the site, or in Story Shelf via
  Library > Browse an Online Library (Ctrl+B) using the site's address.

## License

This project is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0). See the LICENSE file.

## Voices

The desktop app can speak with any English voice in Speech Dispatcher (such as OpenEVV and RHVoice) or
with classic eSpeak. Choose one in the "Voice for all my apps" list. Your choice works in all the apps.

## Android

The Android app is in `mobile/`. Build it with `cd mobile/android && nix-shell sdk.nix --run ./build.sh`.
Keep `mobile/android/release.keystore` and its password file safe. They are not in git, and updates must be signed with the same key.
