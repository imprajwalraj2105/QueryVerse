// Shows the page in English, Hindi or Kannada. English text is the key into WORDS (words.js).
const LANGUAGES = ["en", "hi", "kn"];
let language = "en";
try { const saved = localStorage.getItem("language"); if (LANGUAGES.includes(saved)) language = saved; } catch { /* storage is off */ }

// T: our own text, with values for {0}, {1}. S: an English message from the server. Plain strings are data, never translated.
const T = (key, ...args) => ({ key, args });
const S = message => ({ message });

const lookup = key => language === "en" ? key : Object.hasOwn(WORDS, key) ? WORDS[key][LANGUAGES.indexOf(language) - 1] : key;
const fill = (key, args) => lookup(key).replace(/\{(\d)\}/g, (_, i) => args[i]);
const patterns = Object.keys(WORDS).filter(k => k.includes("{0}"))
  .sort((a, b) => b.replace(/\{\d\}/g, "").length - a.replace(/\{\d\}/g, "").length)
  .map(key => ({ key, test: new RegExp("^" + key.split(/\{\d\}/).map(x => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("([\\s\\S]+?)") + "$") }));
const kinds = ["a whole number", "a number", "true or false", "a date", "a date and time", "a time", "something else"];

function fromServer(message) {
  if (language === "en" || Object.hasOwn(WORDS, message)) return lookup(message);
  for (const { key, test } of patterns) {
    if (/^(\{\d\}\s*)+$/.test(key)) continue;
    const found = message.match(test);
    // A value is only translated when it's a whole sentence or a kind of value, never when it's a name.
    if (found) return fill(key, found.slice(1).map(x => kinds.includes(x) || (/\s/.test(x) && x.endsWith(".")) ? fromServer(x) : x));
  }
  return message;
}
function words(text) {
  if (text == null) return "";
  if (typeof text === "number") return text.toLocaleString(language === "en" ? undefined : "en-IN");
  if (Array.isArray(text)) return text.map(words).join(" ");
  if (text.key !== undefined) return fill(text.key, text.args.map(words));
  if (text.message !== undefined) return fromServer(text.message);
  return String(text);
}

// Remembers what each element says, so the whole page can switch language without losing its place.
const spoken = new Map();
function say(node, text, where = "textContent") {
  const value = words(text);
  if (where === "textContent") node.textContent = value; else node.setAttribute(where, value);
  const parts = spoken.get(node) || {};
  parts[where] = text;
  spoken.set(node, parts);
  return node;
}

function setLanguage(next) {
  language = next;
  try { localStorage.setItem("language", next); } catch { /* storage is off */ }
  document.documentElement.lang = next;
  document.querySelectorAll("[data-language]").forEach(b => b.setAttribute("aria-pressed", b.dataset.language === next));
  for (const [node, parts] of spoken) {
    if (!node.isConnected) { spoken.delete(node); continue; }
    for (const [where, text] of Object.entries(parts)) say(node, text, where);
  }
}

// The text written in index.html.
(() => {
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), found = [];
  while (walk.nextNode()) if (Object.hasOwn(WORDS, walk.currentNode.data.trim())) found.push(walk.currentNode);
  for (const node of found) {
    const key = node.data.trim();
    const [before, after] = [/^\s/.test(node.data), /\s$/.test(node.data)];
    const piece = document.createTextNode("");
    node.replaceWith(...(before ? [" "] : []), piece, ...(after ? [" "] : []));
    say(piece, T(key));
  }
  for (const where of ["placeholder", "aria-label"])
    document.querySelectorAll(`[${where}]`).forEach(e => { const key = e.getAttribute(where); if (Object.hasOwn(WORDS, key)) say(e, T(key), where); });
  document.querySelectorAll("[data-language]").forEach(b => b.onclick = () => setLanguage(b.dataset.language));
  setLanguage(language);
})();
