# Story Shelf

Accessible (screen reader and keyboard friendly) GTK3 app for NixOS to write,
read aloud and publish stories, poems and novels.

Run: `nix-shell --run "python3 storyshelf.py"`  |  Install: `nix-build && ./result/bin/storyshelf`

Signing in: each person signs in when Story Shelf opens, with their name and
an optional PIN of at least 4 numbers. Each person sees and changes only their
own works (they can read everyone's), and their works go on their own website.
Works made before sign-in existed belong to the person whose name is on them.
Ctrl+U switches person or signs out.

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
- Ctrl+L (Publish > Show My Website Links) shows the links. Choose whose
  link you want, then copy it or open it in a web browser.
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
