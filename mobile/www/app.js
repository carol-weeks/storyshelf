// Story Shelf for Android: write, read and share stories, poems, novels and songs. Copyright (C) 2026 carol. GNU AGPL v3 or later.
"use strict";
const KINDS = { story: "Story", poem: "Poem", novel: "Novel", song: "Song" };
const main = $("main");
let works = store.get("works", []), cfg = Object.assign({ author: "", url: "" }, store.get("cfg", {}));
let back = null, filter = "all", reading = false, autosave = null, size = 24;
const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(6)), b => b.toString(16).padStart(2, "0")).join("");
function stopReading() { if (native) native.stop(); }
function screen(title, backFn) { if (autosave) { autosave(); autosave = null; } stopReading(); back = backFn; main.textContent = ""; $("title").textContent = title; $("status").textContent = ""; $("title").focus(); scrollTo(0, 0); if (backFn) main.append(button("Back", backFn)); }
function saveWork(w) { w.updated = Math.floor(Date.now() / 1000); const before = works; works = works.filter(x => x.id !== w.id).concat([w]); if (store.set("works", works)) return true; works = before; return false; }
const label = w => `${w.title}, ${KINDS[w.kind]} by ${w.author || "Anonymous"}, ${w.published ? "published" : "draft"}`;
function plain(w) { return [w.title, "by " + (w.author || "Anonymous"), "", ...w.chapters.flatMap((c, i) => w.kind === "novel" ? [c.title || "Chapter " + (i+1), "", c.text, ""] : [c.text, ""])].join("\n"); }
function library() {
  screen("Story Shelf", null);
  for (const k in KINDS) main.append(button("New " + KINDS[k], () => edit({ id: newId(), title: "", kind: k, author: cfg.author, summary: "", chapters: [{ title: "", text: "" }], published: false })));
  main.append(button("Browse an online library", online));
  const f = el("select", { onchange: () => { filter = f.value; list(); } }, ...[["all","All works"],["story","Stories"],["poem","Poems"],["novel","Novels"],["song","Songs"],["published","Published"],["draft","Drafts"]].map(([v, t]) => el("option", { value: v, textContent: t })));
  f.value = filter; const box = el("div"); main.append(el("h2", { textContent: "My works" }), field("Show", f), box);
  function list() {
    box.textContent = "";
    const ws = works.filter(w => filter === "all" || w.kind === filter || (filter === "published" && w.published) || (filter === "draft" && !w.published)).sort((a, b) => a.title.localeCompare(b.title));
    for (const w of ws) box.append(button(label(w), () => workMenu(w.id)));
    if (!ws.length) box.append(el("p", { textContent: "Nothing here yet." }));
    say(ws.length + (ws.length === 1 ? " work shown." : " works shown."));
  }
  const a = el("input", { type: "text", value: cfg.author, onchange: () => { cfg.author = a.value.trim(); store.set("cfg", cfg); } });
  main.append(field("My author name", a), button("Share published works as a library file", () => {
    const p = works.filter(w => w.published); if (!p.length) return say("Publish a work first.");
    shareText("works.json", JSON.stringify({ library: "My Story Shelf", works: p })); }), settingsPanel());
  list();
}
function workMenu(id) {
  const w = works.find(x => x.id === id); if (!w) return library();
  screen(w.title, library);
  main.append(el("p", { textContent: label(w) }), button("Read", () => read(w, () => workMenu(id))), button("Edit", () => edit(w)), button("Share as text", () => shareText(w.title, plain(w))),
    button(w.published ? "Unpublish" : "Publish", () => { const c = { ...w, published: !w.published }; if (saveWork(c)) { workMenu(id); say(c.published ? "Published. Share your library file from the main screen." : "No longer published."); } }),
    button("Delete", () => { if (!confirm(`Delete ${w.title} permanently?`)) return; works = works.filter(x => x.id !== id); store.set("works", works); library(); say("Deleted."); }));
}
function chunks(t) { // the phone's voice takes at most about 4000 letters at a time
  const out = []; let cur = "";
  for (let s of t.match(/[^.!?\n]+[.!?\n]*|[.!?\n]+/g) || []) { while (s.length > 1500) { out.push(s.slice(0, 1500)); s = s.slice(1500); } if ((cur + s).length > 1500) { out.push(cur); cur = ""; } cur += s; }
  if (cur.trim()) out.push(cur); return out;
}
function read(w, backFn, start) {
  let i = start || 0; screen(w.title, backFn);
  const h = el("h2"), t = el("div"), c = () => w.chapters[i];
  t.style.whiteSpace = "pre-wrap";
  const ch = el("select", { onchange: () => { i = +ch.value; show(); } }, ...w.chapters.map((x, n) => el("option", { value: n, textContent: x.title || "Chapter " + (n+1) })));
  function show() { stopReading(); ch.value = i; h.textContent = w.chapters.length > 1 || w.kind === "novel" ? c().title || "Chapter " + (i+1) : "By " + (w.author || "Anonymous"); t.textContent = c().text; t.style.fontSize = size + "px"; }
  const move = n => { if (w.chapters[i+n]) { i += n; show(); h.tabIndex = -1; h.focus(); } else say("No more chapters in that direction."); };
  if (w.chapters.length > 1) main.append(field("Chapter", ch), button("Previous chapter", () => move(-1)), button("Next chapter", () => move(1)));
  main.append(button("Read aloud", () => { if (!native) return; native.stop(); chunks(h.textContent + ".\n" + c().text).forEach((x, n) => native.speak(x, prefs.rate, n === 0)); }), button("Stop reading", stopReading),
    button("Larger text", () => { size = Math.min(64, size + 4); t.style.fontSize = size + "px"; say("Text size " + size); }), button("Smaller text", () => { size = Math.max(16, size - 4); t.style.fontSize = size + "px"; say("Text size " + size); }), h, t);
  show();
}
function edit(orig, draft) {
  const w = JSON.parse(JSON.stringify(draft || orig)); let i = 0;
  const cancel = () => { if (changed() && !confirm("Leave without saving your changes?")) return; autosave = null; localStorage.removeItem("draft"); orig.title ? workMenu(orig.id) : library(); };
  screen("Writing: " + (w.title || "New " + KINDS[w.kind]), cancel);
  const title = el("input", { type: "text", value: w.title }), author = el("input", { type: "text", value: w.author || "" }), sum = el("input", { type: "text", value: w.summary || "" });
  const kind = el("select", { onchange: () => { box.hidden = kind.value !== "novel"; } }, ...Object.entries(KINDS).map(([v, t]) => el("option", { value: v, textContent: t }))); kind.value = w.kind;
  const ch = el("select", { onchange: () => { keep(); i = +ch.value; load(); } }), ct = el("input", { type: "text" }), text = el("textarea", { rows: 14 });
  function keep() { w.chapters[i] = { title: ct.value.trim(), text: text.value }; w.title = title.value.trim(); w.author = author.value.trim(); w.summary = sum.value.trim(); w.kind = kind.value; }
  function load() { ct.value = w.chapters[i].title; text.value = w.chapters[i].text; }
  function refill() { ch.textContent = ""; w.chapters.forEach((_, n) => ch.append(el("option", { value: n, textContent: "Chapter " + (n+1) }))); ch.value = i; load(); }
  function changed() { keep(); return JSON.stringify(w) !== JSON.stringify(orig); }
  const box = el("div", {}, field("Chapter", ch), field("Chapter title", ct), button("Add chapter", () => { keep(); w.chapters.push({ title: "", text: "" }); i = w.chapters.length - 1; refill(); ct.focus(); say("Chapter " + (i+1) + " added."); }),
    button("Remove chapter", () => { if (w.chapters.length < 2) return say("A novel needs at least one chapter."); if (!confirm(`Remove chapter ${i+1}?`)) return; w.chapters.splice(i, 1); i = Math.min(i, w.chapters.length - 1); refill(); say("Removed."); }));
  box.hidden = w.kind !== "novel";
  main.append(field("Title", title), field("Author", author), field("Type", kind), field("Summary", sum), box, field("Text. Blank lines start new paragraphs.", text), button("Save", () => {
    keep(); if (!w.title) { title.focus(); return say("Please give your work a title."); }
    if (w.kind !== "novel" && w.chapters.length > 1) w.chapters = [{ title: "", text: w.chapters.map(c => c.text).join("\n\n") }];
    if (!saveWork(w)) return; autosave = null; localStorage.removeItem("draft"); workMenu(w.id); say("Saved " + w.title); }), button("Cancel", cancel));
  refill();
  // Keep unsaved writing safe if Android closes the app.
  autosave = () => { if (changed()) store.set("draft", w); };
}
setInterval(() => { if (autosave) autosave(); }, 5000);
document.addEventListener("visibilitychange", () => { if (document.hidden && autosave) autosave(); });
let onLibrary = null;
window.gotLibrary = (err, text) => { if (onLibrary) onLibrary(err, text); };
function cleanWork(w) { return { id: newId(), title: String(w.title || "Untitled"), kind: KINDS[w.kind] ? w.kind : "story", author: String(w.author || ""), summary: String(w.summary || ""), published: false, chapters: (Array.isArray(w.chapters) && w.chapters.length ? w.chapters : [{}]).map(c => ({ title: String(c.title || ""), text: String(c.text || "") })) }; }
function online(list) {
  screen("Online library", library);
  const u = el("input", { type: "url", value: cfg.url }), box = el("div");
  main.append(field("Library address, for example http://192.168.1.5:8080", u), button("Connect", () => {
    let a = u.value.trim(); if (!a) return; cfg.url = a; store.set("cfg", cfg);
    if (!/^https?:\/\//.test(a)) a = "http://" + a; if (!a.endsWith(".json")) a = a.replace(/\/+$/, "") + "/works.json";
    say("Connecting.");
    onLibrary = (err, t) => { if (!box.isConnected) return; if (err) return say(err); try { const d = JSON.parse(t).works.map(cleanWork); show(d); say(d.length + " works found."); } catch (e) { say("That is not a Story Shelf library."); } };
    if (native) native.fetchLibrary(a); }), box);
  function show(d) { box.textContent = ""; for (const w of d) box.append(el("h2", { textContent: w.title + " by " + (w.author || "Anonymous") }), button("Read " + w.title, () => read(w, () => online(d))), button("Save a copy of " + w.title, () => { if (saveWork({ ...w, id: newId() })) say("Saved a copy to your shelf."); })); }
  if (Array.isArray(list)) show(list);
}
window.appBack = () => { if (!back) return false; back(); return true; };
library();
const draft = store.get("draft", null);
if (draft) {
  if (confirm("You have unsaved writing from last time. Open it?")) {
    edit(works.find(x => x.id === draft.id) || { id: draft.id, title: "", kind: draft.kind, author: cfg.author, summary: "", chapters: [{ title: "", text: "" }], published: false }, draft);
    say("Your unsaved writing is open. Press Save to keep it.");
  }
}
