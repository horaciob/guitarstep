// The Sounds tab of the tone rig: find a sound, load it with a click and shape it with five knobs.
import { t } from "../../lib/i18n.js";
import { $, $$, api, esc, toast } from "../../lib/ui.js";
import { icon } from "../../lib/icons.js";
import { rig } from "../../lib/rig/engine.js";
import { AMPS } from "../../lib/rig/effects.js";
import { ARTIST_INFO, ARTIST_STYLE, ARTIST_STYLES, ARTISTS, FACTORY, factory, makeEffect } from "../../lib/rig/presets.js";
import { fold, matcher, rank, startsWord, suggest } from "../../lib/search.js";
import { knob } from "../../lib/rig/knob.js";
import { ampThumb, page, presetName, root } from "./shared.js";
import { CHICKEN_AMPS, pedal } from "./gear.js";
import { endCompare } from "./tools.js";

// ------------------------------------------------------------------ shape it: five knobs, whatever the rig behind them
/** The reverb the room knob moves: one that's on, or one you could turn on. */
const roomOf = () => { const all = rig.state.post.filter(e => e.type === "reverb").reverse(); return all.find(e => e.on) || all[0]; };

export function renderShape() {
  const box = root && $("#rigShape", root);
  if (!box) return;
  const a = rig.state.amp, { pedals, post } = rig.state;
  const jack = key => `<span class="jack" aria-hidden="true">${esc(t(key))}</span>`, cable = `<span class="cable" aria-hidden="true"></span>`;
  const chain = (where, from, to) => `<div class="board shape-board" data-board="${where}">${jack(from)}${cable}${rig.state[where].map(e => `<div data-slot="${esc(e.uid)}"></div>${cable}`).join("")}${jack(to)}</div>`;
  box.innerHTML = `<div class="shape-head"><div class="shape-now"><small class="muted">${esc(t("rig.shape_now"))}</small><h2 id="shapeName">${esc(presetName())}</h2></div>
        <div class="shape-acts"><button class="btn small" id="shapeSave">${esc(t("rig.save_mine"))}</button>
        <button class="btn small ghost" id="shapeGear">${esc(t("rig.shape_gear"))}</button></div></div>
      ${pedals.length ? chain("pedals", "rig.jack_guitar", "rig.jack_amp") : ""}
      <div class="amp skin-${a.type}${a.on ? " on" : ""}" id="shapeAmp">
        <div class="amp-handle" aria-hidden="true"></div>
        <div class="amp-front"><span class="amp-logo">${esc(t(`rig.amp_${a.type}`))}</span></div>
        <div class="amp-panel"><span class="amp-jewel" aria-hidden="true"></span><small class="amp-state">${esc(t(a.on ? "rig.led_on" : "rig.led_off"))}</small>
          ${a.on ? `<div class="knobs" id="shapeKnobs"></div>` : `<p class="small">${esc(t("rig.shape_amp_off"))}</p>`}</div></div>
      ${post.length ? chain("post", "rig.jack_amp", "rig.jack_out") : ""}`;
  for (const where of ["pedals", "post"]) for (const e of rig.state[where]) {
    const el = pedal(e, where);
    el.draggable = false;                                      // moving them around is for the Gear tab
    $(`[data-slot="${e.uid}"]`, box).replaceWith(el);
  }
  $("#shapeSave", box).onclick = savePreset;
  $("#shapeGear", box).onclick = () => page.show("gear");
  const knobs = $("#shapeKnobs", box);
  if (!knobs) return;
  const add = (id, value, def, onInput) => knobs.append(knob({ label: t(`rig.shape_${id}`), min: 0, max: 10, step: 0.1, value, def, size: 58, format: v => (+v).toFixed(1), onInput,
    skin: CHICKEN_AMPS.has(a.type) ? "chicken" : "pedal" }));
  for (const id of ["gain", "bass", "mid", "treble"]) add(id, a.params[id], (AMPS[a.type].defaults || {})[id] ?? 5, v => rig.setAmpParam(id, v));
  const room = roomOf(), mix = room && room.on ? room.params.mix : 0;
  add("room", mix, mix, v => {
    const now = roomOf();
    if (now) {
      if (!now.on && v > 0) rig.toggleEffect(now.uid);
      rig.setEffectParam(now.uid, "mix", v);
    }
    else if (v > 0) rig.addEffect("post", makeEffect("reverb", { mix: v }));       // there was none
  });
}
// ------------------------------------------------------------------ quick sounds: the factory presets, one click each
const STYLE_KEY = "guitarr.rig.artistStyle";
let artistStyle = (() => { try { return localStorage.getItem(STYLE_KEY) || "all"; } catch { return "all"; } })();

let presetQuery = "";
let allArtists = false;                                       // every artist, or just a few to start with
const FEW = 12;
/** The artists shown first: well known, and far apart in sound. */
const WELL_KNOWN = new Set(["gilmour_lead", "slash_lead", "hendrix_vibe", "bb_king", "srv_texas", "santana_sustain", "the_edge", "cobain_grunge", "hetfield_rhythm", "knopfler_clean", "cerati_soda", "pappo_blues"]);

/** What a card can be found by: its name, and for artist tones the player, bands, genres and style. */
function searchText(id, kind) {
  if (kind === "user") return fold(id);
  const parts = [t(`rig.preset.${id}`)];
  const info = ARTIST_INFO[id];
  if (info) {
    parts.push(info.artist, ...info.bands, ...(info.also || []), ...info.genres.map(g => `${t(`rig.genre.${g}`)} ${g.replace(/_/g, " ")}`));
    if (ARTIST_STYLE[id]) parts.push(t(`rig.artist_style.${ARTIST_STYLE[id]}`));
  }
  return fold(parts.join(" "));
}

/** What ranks a card in a search, most important first: its name, the player, the bands (then everything else). */
function rankText(id, kind) {
  if (kind === "user") return fold(id);
  const info = ARTIST_INFO[id];
  return [t(`rig.preset.${id}`), info ? info.artist : "", info ? [...info.bands, ...(info.also || [])].join(" ") : ""].map(fold).join("|");
}

let bestCard = null;                                          // the top result: Enter loads it

/** The other names and bands of an artist tone that the search words point at, when the card's name doesn't show them. */
function whyText(card, words) {
  const info = ARTIST_INFO[card.dataset.id];
  if (!info) return "";
  const shown = fold(card.querySelector("b").textContent);
  const hit = x => { const f = fold(x); return words.some(w => startsWord(f, w) && !startsWord(shown, w)); };
  const also = (info.also || []).filter(hit);
  const bands = also.length ? info.bands.slice(0, 1) : info.bands.filter(hit);
  return [...also, ...bands].join(" · ");
}

/** Shows the cards that match the search (and, with no search, the chosen artist style), best matches first. */
export function applySearch() {
  const box = $("#rigQuick", root);
  if (!box) return;
  const cards = $$(".quick[data-q]", box);
  const { words, loose, test } = matcher(presetQuery, cards.map(c => c.dataset.q));
  let shown = 0;
  const score = new Map();
  cards.forEach(c => {
    const byStyle = words.length || !c.dataset.style || artistStyle === "all" || c.dataset.style === artistStyle;
    const ok = byStyle && test(c.dataset.q);
    c.hidden = !ok;
    if (ok) shown++;
    if (ok && words.length) score.set(c, rank(words, [...(c.dataset.r || "").split("|"), c.dataset.q]));
  });
  // the artists: a few until you ask for all (never hiding the sound you have on)
  const artists = cards.filter(c => c.closest("#artistSounds") && !c.hidden), folded = !words.length && !allArtists && artists.length > FEW;
  artists.forEach((c, i) => c.parentElement.classList.toggle("extra", folded && !c.classList.contains("on")
    && (artistStyle === "all" ? !WELL_KNOWN.has(c.dataset.id) : i >= FEW)));
  const more = $("#artistMore", box);
  if (more) { more.hidden = !folded; more.textContent = t("rig.artists_all", { count: artists.length }); }
  // best matches first in each row (the usual order again with no search); results come together at the top
  const body = $("#quickBody", box);
  if (body) body.classList.toggle("searching", !!words.length);
  const cardOf = el => el.matches(".quick[data-q]") ? el : el.querySelector(".quick[data-q]");
  $$(".quick-row:not(#favSounds)", box).forEach(row => {
    const key = el => { const c = cardOf(el); return c && score.has(c) ? score.get(c) : 1e9; };
    [...row.children].sort((a, b) => (words.length ? key(a) - key(b) : 0) || a.dataset.i - b.dataset.i)
      .forEach(el => row.appendChild(el));
  });
  bestCard = [...score.entries()].sort((a, b) => a[1] - b[1])[0]?.[0] || null;
  // a card found by another name or a band says so ("Liam Gallagher · Oasis"), or the match would look wrong
  cards.forEach(c => {
    const why = c.querySelector(".quick-why");
    if (!why) return;
    const text = score.has(c) ? whyText(c, words) : "";
    why.textContent = text;
    why.hidden = !text;
  });
  $$(".quick-group", box).forEach(g => { g.hidden = !!words.length && (g.id === "favGroup" || !$$(".quick[data-q]:not([hidden])", g).length); });
  const add = $("#mySave", box);
  if (add) add.hidden = !!words.length;
  const styles = $(".artist-styles", box);
  if (styles) styles.hidden = !!words.length;                 // a search looks through every style
  const clear = $("#searchClear", box);
  if (clear) clear.hidden = !presetQuery;
  const none = $("#searchNone", box), count = $("#searchCount", box);
  none.hidden = !words.length || shown > 0;
  none.textContent = t("rig.search_none", { q: presetQuery.trim() });
  if (words.length && !shown) {                               // nothing found: the closest names, one click each
    const named = cards.filter(c => c.dataset.id);
    const picks = suggest(presetQuery, named.map(c => (c.dataset.r || "").split("|").slice(0, 2).join(" ")));
    if (picks.length) {
      const label = c => c.querySelector("b").textContent.split(":")[0];
      none.innerHTML = `${esc(none.textContent)} ${esc(t("rig.search_suggest"))} ${picks.map(i =>
        `<button type="button" class="link-btn" data-suggest="${esc(label(named[i]))}">${esc(label(named[i]))}</button>`).join(", ")}`;
      $$("[data-suggest]", none).forEach(b => b.onclick = () => {
        const input = $("#presetSearch", box);
        input.value = presetQuery = b.dataset.suggest;
        applySearch();
        input.focus();
      });
    }
  }
  count.textContent = words.length ? t("rig.search_count", { count: shown }) + (loose && shown ? ` · ${t("rig.search_close")}` : "") : "";
}

/** Artist tones in alphabetical order of their names, so a player is easy to spot. */
const artistIds = () => Object.keys(ARTISTS).sort((a, b) => fold(t(`rig.preset.${a}`)).localeCompare(fold(t(`rig.preset.${b}`))));

export function renderQuick() {
  const outer = root && $("#rigQuick", root);                 // you may have left while it was saving
  if (!outer) return;
  if (!$("#presetSearch", outer)) {
    outer.innerHTML = `<div class="rig-search" role="search">
        <label for="presetSearch">${esc(t("rig.search_label"))} <kbd title="${esc(t("rig.search_key"))}">/</kbd></label>
        <div class="search-row"><div class="search-field">${icon("search", 18)}
          <input type="search" id="presetSearch" placeholder="${esc(t("rig.search_placeholder"))}" autocomplete="off" spellcheck="false">
          <button type="button" class="search-clear" id="searchClear" aria-label="${esc(t("rig.search_clear"))}" title="${esc(t("rig.search_clear"))}" hidden>${icon("close", 16)}</button></div>
        <small class="muted" id="searchCount" aria-live="polite"></small></div></div>
      <p class="muted" id="searchNone" hidden></p><div id="quickBody"></div>`;
    const input = $("#presetSearch", outer);
    input.value = presetQuery;
    input.oninput = () => { presetQuery = input.value; applySearch(); };
    input.onkeydown = e => {
      if (e.key === "Enter" && bestCard) { e.preventDefault(); bestCard.click(); }
      if (e.key === "Escape" && input.value) { e.preventDefault(); input.value = presetQuery = ""; applySearch(); }
    };
    $("#searchClear", outer).onclick = () => { input.value = presetQuery = ""; applySearch(); input.focus(); };
  }
  const box = $("#quickBody", outer);
  const cur = rig.preset && rig.preset.kind === "factory" ? rig.preset.id : "";
  const favs = rig.favorites || [];
  // inFavs: the copy in the favorites row (not searched or counted: the card also sits in its own row)
  const card = (id, inFavs = false) => {
    const s = factory(id), n = [...s.pedals, ...s.post].filter(e => e.on).length, fav = favs.includes(id), name = t(`rig.preset.${id}`);
    return `<div class="quick-wrap"><button class="quick${id === cur ? " on" : ""}" data-id="${id}"${inFavs ? "" : ` data-q="${esc(searchText(id))}" data-r="${esc(rankText(id))}"`}${ARTIST_STYLE[id] && !inFavs ? ` data-style="${ARTIST_STYLE[id]}"` : ""} aria-pressed="${id === cur}">${ampThumb(s.amp.type)}
        <b>${esc(name)}</b>
        ${inFavs ? "" : `<small class="quick-why" hidden></small>`}
        <small>${esc(t(`rig.amp_${s.amp.type}`))} · ${esc(t("rig.quick_fx", { count: n }))}</small>
        ${id === cur ? `<span class="quick-on">✓ ${esc(t("rig.quick_active"))}</span>` : ""}</button>
      <button class="quick-fav${fav ? " on" : ""}" data-fav="${id}" aria-pressed="${fav}" title="${esc(t(fav ? "rig.fav_remove" : "rig.fav_add"))}" aria-label="${esc(t(fav ? "rig.fav_remove_named" : "rig.fav_add_named", { name }))}">${fav ? "★" : "☆"}</button></div>`;
  };
  const favIds = favs.filter(id => factory(id));
  const mineId = rig.preset && rig.preset.kind === "user" ? rig.preset.id : "";
  const fxCount = s => [...(s.pedals || []), ...(s.post || [])].filter(e => e.on).length;
  box.innerHTML = `${favIds.length ? `<div class="quick-group" id="favGroup"><h2 class="sub">★ ${esc(t("rig.favorites"))}</h2>
    <div class="quick-row" id="favSounds">${favIds.map(id => card(id, true)).join("")}</div></div>` : ""}
    <div class="quick-group"><h2 id="quickTitle" class="sub">${esc(t("rig.quick_title"))}</h2>
    <div class="quick-row">${Object.keys(FACTORY).map(id => card(id)).join("")}</div></div>
    <div class="quick-group"><h2 class="sub">${esc(t("rig.my_sounds"))}</h2>
    <div class="quick-row" id="mySounds">
      <button class="quick quick-add" id="mySave">${icon("plus", 22)}<b>${esc(t("rig.save_current"))}</b><small>${esc(t("rig.save_current_hint"))}</small></button>
      ${(rig.userPresets || []).map(p => {
        const on = p.id === mineId, amp = p.rig && p.rig.amp ? p.rig.amp.type : "";
        return `<button class="quick${on ? " on" : ""}" data-user="${esc(p.id)}" data-q="${esc(searchText(p.name, "user"))}" data-r="${esc(rankText(p.name, "user"))}" aria-pressed="${on}">${amp ? ampThumb(amp) : ""}
          <b>${esc(p.name)}</b>
          <small>${amp ? `${esc(t(`rig.amp_${amp}`))} · ` : ""}${esc(t("rig.quick_fx", { count: fxCount(p.rig || {}) }))}</small>
          ${on ? `<span class="quick-on">✓ ${esc(t("rig.quick_active"))}</span>` : ""}</button>`;
      }).join("")}
    </div></div>
    <div class="quick-group"><h2 class="sub">${esc(t("rig.artists_title"))}</h2>
    <p class="muted small artists-hint">${esc(t("rig.artists_hint"))}</p>
    <div class="seg mini artist-styles" role="group" aria-label="${esc(t("rig.artist_filter"))}">${["all", ...ARTIST_STYLES].map(st =>
      `<button data-style="${st}" class="${st === artistStyle ? "active" : ""}" aria-pressed="${st === artistStyle}">${esc(t(`rig.artist_style.${st}`))}</button>`).join("")}</div>
    <div class="quick-row" id="artistSounds">${artistIds().map(id => card(id)).join("")}</div>
    <button class="btn" id="artistMore" type="button" hidden></button></div>`;
  $("#artistMore", box).onclick = () => {
    allArtists = true;
    const first = $(".quick-wrap.extra .quick:not([hidden])", box);
    applySearch();
    if (first) first.focus();                                  // the button is gone: the keyboard goes on from the new ones
  };
  $$(".quick-row", box).forEach(row => [...row.children].forEach((el, i) => { el.dataset.i = i; }));   // the usual order
  $$(".quick[data-id]", box).forEach(b => b.onclick = () => loadPreset(`factory:${b.dataset.id}`));
  $$(".quick-fav", box).forEach(b => b.onclick = async () => {
    const id = b.dataset.fav, inFavs = !!b.closest("#favSounds");
    try { await rig.toggleFavorite(id); } catch (e) { toast(e.message); }
    if (!root) return;
    renderQuick();
    const all = $$(`.quick-fav[data-fav="${id}"]`, root);      // keep the keyboard where it was
    const again = all.find(x => !!x.closest("#favSounds") === inFavs) || all[all.length - 1];
    if (again) again.focus();
  });
  $$(".artist-styles button", box).forEach(b => b.onclick = () => {
    artistStyle = b.dataset.style;
    allArtists = false;
    try { localStorage.setItem(STYLE_KEY, artistStyle); } catch { /* ok */ }
    $$(".artist-styles button", box).forEach(x => {                // only the filter changes: no need to rebuild 375 cards
      x.classList.toggle("active", x === b);
      x.setAttribute("aria-pressed", x === b);
    });
    applySearch();
  });
  applySearch();
  $$(".quick[data-user]", box).forEach(b => b.onclick = () => loadPreset(`user:${b.dataset.user}`));
  $("#mySave", box).onclick = savePreset;
}

export function loadPreset(v) {
  if (!v) return;
  page.confirmDelete = false;
  endCompare();                                                // a sound picked by hand isn't one of the A/B pair
  const [kind, id] = [v.slice(0, v.indexOf(":")), v.slice(v.indexOf(":") + 1)];
  if (kind === "factory") rig.loadState(factory(id), { kind, id });
  else {
    const p = (rig.userPresets || []).find(x => x.id === id);
    if (p) rig.loadState(p.rig, { kind, id, name: p.name });
  }
  page.renderAll();
}

export function savePreset() {
  const dlg = $("#fxDialog", root);
  const suggested = rig.preset && rig.preset.kind === "user" ? rig.preset.name : "";
  dlg.innerHTML = `<form method="dialog" class="dlg-head"><h2>${esc(t("rig.save_title"))}</h2>
      <button class="btn small ghost" value="close" aria-label="${esc(t("rig.close"))}">✕</button></form>
    <form id="saveForm"><label class="field"><span>${esc(t("rig.preset_name"))}</span><input type="text" id="presetName" maxlength="60" required value="${esc(suggested)}" aria-describedby="presetErr"></label>
      <p class="field-err" id="presetErr" role="alert"></p>
      <p class="muted small">${esc(t("rig.save_hint"))}</p>
      <div class="setup-actions"><button class="btn primary" type="submit">${esc(t("rig.save"))}</button></div></form>`;
  $("#saveForm", dlg).onsubmit = async ev => {
    ev.preventDefault();
    const name = $("#presetName", dlg).value.trim();
    if (!name) return;
    try {
      const p = await api("/api/rig/presets", { json: { name, rig: rig.state } });
      rig.preset = { kind: "user", id: p.id, name: p.name };
      rig.save();
      dlg.close();
      await rig.refreshPresets();
      toast(t("rig.saved", { name: p.name }), true);
    } catch (e) { $("#presetErr", dlg).textContent = e.message; $("#presetName", dlg).focus(); }   // what you typed stays
  };
  dlg.showModal();
  $("#presetName", dlg).select();
}
