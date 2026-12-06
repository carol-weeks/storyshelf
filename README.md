# Story Shelf

Accessible (screen reader and keyboard friendly) GTK3 app for NixOS to write,
read aloud and publish stories, poems and novels.

Run: `nix-shell --run "python3 storyshelf.py"`  |  Install: `nix-build && ./result/bin/storyshelf`

Publishing: Ctrl+P publishes a work and rebuilds an accessible website
(index.html, one page per work, works.json) in the website folder.
- Ctrl+H shares it on your network (port 8080).
- For everyone in the world, upload the folder to free static hosting
  (e.g. GitHub Pages). Others can read it in the site, or in Story Shelf
  via Library > Browse an Online Library (Ctrl+B) using the site's address.

## License

This project is licensed under the GNU Affero General Public License v3.0 (AGPL-3.0). See the LICENSE file.

## Voices

The desktop app can speak with any English voice in Speech Dispatcher (such as OpenEVV and RHVoice) or
with classic eSpeak. Choose one in the "Voice for all my apps" list. Your choice works in all the apps.

## Android

The Android app is in `mobile/`. Build it with `cd mobile/android && nix-shell sdk.nix --run ./build.sh`.
Keep `mobile/android/release.keystore` and its password file safe. They are not in git, and updates must be signed with the same key.
