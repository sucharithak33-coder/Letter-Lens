/*
 * The documents screen: folders, the post, the letter, and the work on it.
 *
 * Marking up works the way a PDF reader does: select words on the letter and a small menu appears
 * beside them — a highlighter colour, a note, a code, a redaction. For a scanned letter with no text,
 * "Draw a box" does the same for an area. Everything saves the moment it is made and can be removed
 * again; every change is recorded in the history.
 *
 * Marks are stored as fractions of the page, never pixels, so they stay on their words at any zoom.
 */
(function () {
  "use strict";

  const root = document.getElementById("workspace");
  const CSRF = root.dataset.csrf;
  const SNOMED = root.dataset.snomed === "1";
  const INBOX_TITLES = JSON.parse(document.getElementById("inbox-titles").textContent);
  const KIND_TITLES = JSON.parse(document.getElementById("kind-titles").textContent);

  // Highlighter colours are pale so the words read through; note inks are dark so the writing reads.
  const COLOURS = ["#FFEB3B", "#A5D6A7", "#90CAF9", "#F48FB1", "#FFCC80"];
  const NOTE_INKS = ["#1D2939", "#C62828", "#1565C0", "#2E7D32", "#6A1B9A"];
  const ZOOM = { min: 0.5, max: 3, step: 0.25 };
  const MARK_LABELS = { highlight: "Highlight", note: "Note", rectangle: "Code box", redact: "Redaction" };
  const CERTAINTY = {
    confirmed: ["Confirmed", "ok", "The letter states this as the diagnosis."],
    possible: ["Possible", "info", 'Written as an impression ("Imp:") or likely diagnosis — not confirmed.'],
    suspected: ["Suspected", "danger", "The letter suspects or queries this — not confirmed, worth following up."],
  };
  const WORK = new Set(["investigation", "referral_request", "medication"]);
  const FOLDER_TITLES = {};
  document.querySelectorAll("#folders .folder").forEach((b) => { FOLDER_TITLES[b.dataset.folder] = b.firstElementChild.textContent; });

  const state = { folder: "mine", q: "", rows: [], doc: null, zoom: 1, pdf: null, tab: "details", tool: "select",
    colour: COLOURS[0], fullHistory: false, ink: NOTE_INKS[0] };

  // The routed inbox this letter was opened from, when it is open there — that inbox's copy is the
  // one being worked, and only it is finished from here. Every inbox finishes its own copy.
  const routedHere = () => {
    const d = state.doc;
    if (!d || !INBOX_TITLES[state.folder] || state.folder === "practice") return null;
    return d.streams.find((s) => s.stream === state.folder) || null;
  };

  // Marking up, coding and commenting are for whoever is filing the letter (it is in their inbox),
  // or for whoever is working it from a routed inbox. Everyone else reads.
  const working = () => {
    const d = state.doc;
    if (!d || d.lifecycle === "rejected") return false;
    const here = routedHere();
    if (here) return here.state === "new";
    return d.mine && !d.completed;
  };

  // ---------------------------------------------------------------------------------------- utils

  const $ = (sel, el = document) => el.querySelector(sel);
  const h = (tag, attrs = {}, ...children) => {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "style") Object.assign(el.style, v);
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (const c of children.flat()) if (c !== null && c !== undefined && c !== false) el.append(c.nodeType ? c : String(c));
    return el;
  };
  // replaceChildren() neither flattens lists nor skips the false/null left by `cond && h(...)`.
  const fill = (el, ...kids) => {
    el.replaceChildren();
    for (const k of kids.flat(Infinity)) if (k !== null && k !== undefined && k !== false) el.append(k.nodeType ? k : String(k));
    return el;
  };
  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const pad = (n) => String(n).padStart(2, "0");
  const fDate = (iso, time = true) => {
    if (!iso) return "";
    const d = new Date(iso);
    return `${pad(d.getDate())} ${MONTHS[d.getMonth()]} ${d.getFullYear()}` + (time ? `, ${pad(d.getHours())}:${pad(d.getMinutes())}` : "");
  };
  const fShort = (iso) => {
    const d = new Date(iso);
    const today = new Date();
    return d.toDateString() === today.toDateString() ? `${pad(d.getHours())}:${pad(d.getMinutes())}` : `${pad(d.getDate())} ${MONTHS[d.getMonth()]}`;
  };

  async function api(method, url, body) {
    const res = await fetch(url, {
      method, credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRFToken": CSRF },
      body: body ? JSON.stringify(body) : undefined,
    });
    let data = {};
    try { data = await res.json(); } catch (e) { /* not JSON */ }
    if (!res.ok) throw new Error(data.error || `Something went wrong (${res.status}).`);
    return data;
  }

  function toast(message, kind = "info") {
    const t = h("div", { class: `toast ${kind}` }, message);
    document.body.append(t);
    setTimeout(() => t.remove(), 3800);
  }

  function openModal(content) { $("#modal-card").replaceChildren(content); $("#modal").hidden = false; }
  function closeModal() { $("#modal").hidden = true; }
  $("#modal").addEventListener("mousedown", (e) => { if (e.target.id === "modal") closeModal(); });

  function ask({ title, label, help, confirm = "Confirm", danger = false }) {
    return new Promise((resolve) => {
      const input = h("textarea", { rows: 3, placeholder: label });
      openModal(h("div", {}, h("h3", {}, title), help && h("p", { class: "small muted" }, help), input,
        h("div", { class: "row end" },
          h("button", { class: "btn", onclick: () => { closeModal(); resolve(null); } }, "Cancel"),
          h("button", { class: `btn ${danger ? "danger-solid" : "primary"}`, onclick: () => {
            if (!input.value.trim()) return input.focus();
            closeModal(); resolve(input.value.trim());
          } }, confirm))));
      input.focus();
    });
  }

  function closeFloating() {
    $("#selmenu").hidden = true;
    $("#popover").hidden = true;
    $("#more-menu").hidden = true;
  }
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") { closeModal(); closeFloating(); hideCard(); } });
  document.addEventListener("mousedown", (e) => {
    if (!(e.target.closest && e.target.closest("#selmenu, #popover, #more-menu, #more, .match-chip"))) closeFloating();
  });

  function placeNear(el, rect, below = true) {
    el.hidden = false;
    const top = below ? rect.bottom + 8 : rect.top - el.offsetHeight - 8;
    el.style.top = `${Math.max(8, Math.min(window.innerHeight - el.offsetHeight - 8, top < 8 ? rect.bottom + 8 : top))}px`;
    el.style.left = `${Math.max(8, Math.min(window.innerWidth - el.offsetWidth - 8, rect.left))}px`;
  }

  // --------------------------------------------------------------------------------------- folders

  async function loadList() {
    const params = new URLSearchParams({ folder: state.folder, q: state.q });
    const data = await api("GET", `/documents/api/list/?${params}`);
    state.rows = data.documents;
    for (const [k, n] of Object.entries(data.counts)) {
      const el = $(`[data-count="${k}"]`);
      if (el) el.textContent = n || "";
    }
    document.querySelectorAll("#folders .folder").forEach((b) => b.classList.toggle("active", b.dataset.folder === state.folder));
    $("#folder-title").textContent = FOLDER_TITLES[state.folder];
    renderList();
  }

  function renderList() {
    const list = $("#list");
    list.replaceChildren();
    if (!state.rows.length) {
      list.append(h("div", { class: "list-empty" }, state.folder === "mine" ? "Your inbox is empty. Letters you start working on appear here." : "No letters here."));
    }
    for (const row of state.rows) {
      list.append(h("button", { class: `item ${state.doc && state.doc.id === row.id ? "active" : ""} ${row.unread ? "unread" : ""}`, onclick: () => openDoc(row.id) },
        h("div", { class: "item-top" },
          h("span", { class: "item-patient ellipsis" }, row.patient || (row.exception ? "Exception" : "No patient identified")),
          h("span", { class: "item-date" }, fShort(row.received_at))),
        h("div", { class: "item-subject ellipsis", title: row.subject }, row.subject),
        h("div", { class: "item-tags" },
          !row.patient && !row.exception && h("span", { class: "tag warn" }, "Needs matching"),
          row.exception && h("span", { class: "tag danger" }, "Exception"),
          row.inboxes.map((i) => h("span", { class: `tag ${i === "safeguarding" ? "danger" : "info"}` }, INBOX_TITLES[i] || i)),
          row.unread && h("span", { class: "tag warn" }, "Not read"),
          row.priority && h("span", { class: "tag danger", title: "Sent to mental health: see the same day." }, "Mental health"),
          row.with && h("span", { class: "tag" }, `With ${row.with}`))));
    }
  }

  document.querySelectorAll("#folders .folder").forEach((b) => b.addEventListener("click", async () => {
    state.folder = b.dataset.folder;
    await loadList();
    // What you can do with an open letter depends on which inbox you are working it from.
    if (state.doc) { renderHeader(); renderTools(); renderRail(); }
  }));
  let searchTimer = null;
  $("#list-search").addEventListener("input", (e) => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { state.q = e.target.value; loadList(); }, 300); });
  $("#poll").addEventListener("click", async (e) => {
    const b = e.currentTarget;
    b.disabled = true; b.textContent = "Checking…";
    try { const r = await api("POST", "/documents/poll/"); toast(r.collected ? `${r.collected} new letter(s) collected and read.` : "No new letters."); loadList(); }
    catch (err) { toast(err.message, "error"); }
    b.disabled = false; b.textContent = "Check for new letters";
  });

  // ------------------------------------------------------------------------------------ the letter

  async function openDoc(id) {
    closeFloating();
    const detail = await api("GET", `/documents/api/${id}/`);
    history.replaceState(null, "", `?doc=${id}`);
    await setDoc(detail);
    renderList();
  }

  async function setDoc(detail, reloadPdf = false) {
    const changed = !state.doc || state.doc.id !== detail.id;
    state.doc = detail;
    $("#empty").hidden = true;
    $("#doc").hidden = false;
    root.classList.remove("nodoc");
    renderHeader();
    renderTools();
    renderRail();
    if (changed || reloadPdf) await loadPdf();
    else renderMarks();
  }

  async function act(path, body, message) {
    try {
      await setDoc(await api("POST", `/documents/api/${state.doc.id}/${path}/`, body || {}), path === "reprocess");
      if (message) toast(message);
      loadList();
      return true;
    } catch (e) { toast(e.message, "error"); return false; }
  }

  function renderHeader() {
    const d = state.doc;
    const p = $("#patient");
    p.replaceChildren();
    if (d.patient) {
      const auto = d.match.method === "auto_exact";
      p.append(
        h("div", { class: "row" }, h("span", { class: "pname" }, d.patient.name),
          h("button", { class: `match-chip tag ${auto ? "ok" : "info"}`, title: "How was this matched?", onclick: (e) => matchPopover(e.currentTarget) },
            auto ? "Matched automatically ▾" : "Matched by hand ▾"),
          d.patient.deceased && h("span", { class: "tag danger" }, "Deceased")),
        h("div", { class: "small muted" }, `NHS ${d.patient.nhs}  ·  Born ${d.patient.dob}`));
    } else if (d.lifecycle === "exception") {
      p.append(h("div", { class: "pname" }, "Exception"), h("div", { class: "small muted" }, d.lifecycle_note));
    } else {
      p.append(
        h("div", { class: "row" }, h("span", { class: "pname warn-text" }, "No patient identified"),
          h("button", { class: "btn small", onclick: matchDialog }, "Find the patient")),
        d.match.blocked_by && h("div", { class: "small muted" }, d.match.blocked_by));
    }

    // Whose it is, and the one thing to do next.
    const o = $("#owner");
    o.replaceChildren();
    const here = routedHere();
    if (here) {
      // Opened from a routed inbox: this inbox's copy, finished here and nowhere else.
      const title = INBOX_TITLES[here.stream];
      if (here.state === "new") {
        o.append(h("span", { class: "status" }, `${title} inbox`),
          h("button", { class: "btn small ghost", onclick: () => rejectStream(here.stream) }, "Not required"),
          h("button", { class: "btn small primary", onclick: () => act(`streams/${here.stream}/complete`, null, `Done in ${title}.`) }, "Done"));
      } else {
        o.append(h("span", { class: "status ok" }, here.state === "not_relevant" ? `Not required in ${title}` : `Done in ${title}`));
      }
    } else if (d.lifecycle === "rejected") {
      o.append(h("span", { class: "tag danger" }, "Rejected"));
    } else if (d.completed) {
      o.append(h("span", { class: "status ok" }, d.filed ? `Completed · filed ${fDate(d.filed.at, false)}` : "Completed"),
        h("button", { class: "btn small", onclick: () => act("reopen", null, "Reopened into your inbox.") }, "Reopen"));
    } else if (d.mine) {
      o.append(h("span", { class: "status" }, "Filing"),
        h("button", { class: "btn small primary", onclick: completeDialog }, "Complete"));
    } else if (d.assigned_to) {
      o.append(h("span", { class: "status" }, `Being filed by ${d.assigned_to.name}`),
        h("button", { class: "btn small", onclick: () => act("take-over", null, "Moved to your inbox.") }, "Take over"));
    } else {
      // Filing puts the letter in somebody's record, so it cannot start until we know whose.
      const ready = d.patient || d.lifecycle === "exception";
      o.append(h("button", { class: "btn small primary", disabled: !ready, title: ready ? "" : "Find the patient first",
        onclick: () => act("claim", null, "Moved to your inbox — the marking tools are on.") }, "Start filing"));
    }

    $("#doc-subject").textContent = `${d.subject}  ·  ${d.sender}  ·  ${fDate(d.received_at)}`;
    const banner = $("#banner");
    banner.replaceChildren();
    if (d.read.by_model === false && d.has_file) {
      o.prepend(h("button", { class: "btn small", title: d.read.note, onclick: readAgain }, "Read again"));
    }
    if (d.duplicates) banner.append(h("div", { class: "notice" }, `This same file arrived ${d.duplicates + 1} times; it is shown once.`));
  }

  function matchPopover(anchor) {
    const d = state.doc;
    const pop = $("#popover");
    fill(pop, h("strong", {}, d.match.method === "auto_exact" ? "Why it was matched automatically" : "Matched by hand"),
      h("ul", { class: "checks" }, (d.match.details && d.match.details.length ? d.match.details : [d.match.evidence || "No details recorded — press Read again to check the match."])
        .map((line) => h("li", { class: line.startsWith("✗") ? "bad" : "good" }, line))),
      !d.completed && h("button", { class: "btn small", onclick: () => { closeFloating(); matchDialog(); } }, "Change patient"));
    placeNear(pop, anchor.getBoundingClientRect());
  }

  // The occasional actions live behind one menu rather than as a row of icons.
  $("#more").addEventListener("click", (e) => {
    const d = state.doc;
    const menu = $("#more-menu");
    if (!menu.hidden) { menu.hidden = true; return; }
    const item = (label, fn, cls = "") => h("button", { class: `menu-item ${cls}`, onclick: () => { menu.hidden = true; fn(); } }, label);
    fill(menu, 
      d.has_file && item("Read again", readAgain),
      d.has_view && item("Download with marks", () => { location.href = `/documents/${d.id}/marked.pdf`; }),
      d.has_file && item("Download original", () => { location.href = `/documents/${d.id}/original/`; }),
      !d.completed && d.patient && item("Change patient", matchDialog),
      d.lifecycle !== "rejected" && h("div", { class: "menu-sep" }),
      d.lifecycle !== "rejected" && item("Reject letter…", async () => {
        const note = await ask({ title: "Reject this letter", label: "Why is it being rejected?", help: "For a letter that is not for this practice at all.", confirm: "Reject", danger: true });
        if (note) act("reject", { note }, "Letter rejected.");
      }, "danger"));
    menu.hidden = false;
    e.stopPropagation();
  });

  async function readAgain() {
    toast("Reading the letter…");
    await act("reprocess", null, "Read again.");
  }

  // ----------------------------------------------------------------------------------- the pages

  async function loadPdf() {
    const pages = $("#pages");
    pages.replaceChildren();
    state.pdf = null;
    $("#pagecount").textContent = "";
    if (!state.doc.has_view) {
      pages.append(h("div", { class: "list-empty" }, state.doc.lifecycle_note || "There is nothing to show for this file."));
      return;
    }
    const forId = state.doc.id;
    try {
      const pdf = await pdfjsLib.getDocument({ url: `/documents/${forId}/view.pdf` }).promise;
      if (!state.doc || state.doc.id !== forId) return;
      state.pdf = pdf;
      $("#pagecount").textContent = `${pdf.numPages} page${pdf.numPages === 1 ? "" : "s"}`;
      await renderPages();
    } catch (e) {
      pages.append(h("div", { class: "notice warn" }, `This file could not be shown: ${e.message}`));
    }
  }

  async function renderPages() {
    const container = $("#pages");
    container.replaceChildren();
    const width = Math.round(Math.min(container.clientWidth - 48, 980) * state.zoom);
    $("#zoom-reset").textContent = `${Math.round(state.zoom * 100)}%`;
    for (let n = 1; n <= state.pdf.numPages; n += 1) {
      const page = await state.pdf.getPage(n);
      const viewport = page.getViewport({ scale: width / page.getViewport({ scale: 1 }).width });
      const ratio = window.devicePixelRatio || 1;
      const canvas = h("canvas", { width: Math.floor(viewport.width * ratio), height: Math.floor(viewport.height * ratio),
        style: { width: `${viewport.width}px`, height: `${viewport.height}px` } });
      const textLayer = h("div", { class: "textLayer" });
      const wrap = h("div", { class: "page", "data-page": n, style: { width: `${viewport.width}px`, height: `${viewport.height}px` } },
        canvas, h("div", { class: "marks" }), textLayer, h("div", { class: "boxlayer" }));
      wrap.style.setProperty("--scale-factor", viewport.scale);
      container.append(wrap);
      const ctx = canvas.getContext("2d");
      ctx.scale(ratio, ratio);
      await page.render({ canvasContext: ctx, viewport }).promise;
      const text = await page.getTextContent();
      // A scanned page has no text to select, so its tools work by dragging a box instead.
      if (!text.items.some((i) => i.str.trim())) wrap.dataset.notext = "1";
      pdfjsLib.renderTextLayer({ textContentSource: text, container: textLayer, viewport, textDivs: [] });
      bindBoxLayer($(".boxlayer", wrap), n);
    }
    renderTools();
    renderMarks();
  }

  function renderMarks() {
    document.querySelectorAll(".page").forEach((pageEl) => {
      const layer = $(".marks", pageEl);
      layer.replaceChildren();
      const n = Number(pageEl.dataset.page);
      for (const a of state.doc.annotations.filter((m) => m.page === n)) layer.append(markElement(a, pageEl.clientWidth));
    });
  }

  function markElement(a, pageWidth) {
    const g = a.geometry;
    const style = { left: `${g.x * 100}%`, top: `${g.y * 100}%` };
    let el;
    if (a.kind === "note") {
      // A note is ink on the page, with a halo rather than a panel, so it never hides the letter.
      el = h("div", { class: "mark note", style: { ...style, color: a.colour, fontSize: `${Math.max(9, Math.round(pageWidth / 78))}px`,
        width: `${Math.min(32, Math.max(14, (1 - g.x) * 100 - 1.5))}%` } }, a.body);
    } else {
      Object.assign(style, { width: `${g.width * 100}%`, height: `${g.height * 100}%` });
      if (a.kind === "highlight") Object.assign(style, { background: a.colour, borderBottomColor: a.colour });
      el = h("div", { class: `mark ${a.kind} ${a.source === "automatic" ? "auto" : ""}`, style });
    }
    el.mark = a;
    return el;
  }

  // ---------------------------------------------------------------- hover card: only while hovering
  //
  // Marks do not take the pointer — the text under them must stay selectable — so the page tracks
  // the pointer and shows the card for whichever mark it is over, and hides it the moment it is not.

  let cardFor = null;
  let hideTimer = null;
  $("#pages").addEventListener("mousemove", (e) => {
    if (e.buttons) return;
    const hit = [...document.querySelectorAll(".mark")].reverse().find((el) => {
      const r = el.getBoundingClientRect();
      return e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
    });
    if (hit) { clearTimeout(hideTimer); if (cardFor !== hit) showCard(hit); }
    else if (cardFor) scheduleHide();
  });
  $("#pages").addEventListener("mouseleave", () => scheduleHide());
  $("#pages").addEventListener("scroll", () => hideCard());
  $("#hovercard").addEventListener("mouseenter", () => clearTimeout(hideTimer));
  $("#hovercard").addEventListener("mouseleave", () => scheduleHide());
  function scheduleHide() { clearTimeout(hideTimer); hideTimer = setTimeout(hideCard, 180); }
  function hideCard() { clearTimeout(hideTimer); $("#hovercard").hidden = true; cardFor = null; }

  function showCard(el) {
    cardFor = el;
    const a = el.mark;
    const card = $("#hovercard");
    const automatic = a.source === "automatic";
    fill(card, 
      h("div", { class: "card-title" }, automatic ? `Found by the model${a.finding ? ` · ${KIND_TITLES[a.finding.kind] || a.finding.kind}` : ""}` : MARK_LABELS[a.kind]),
      automatic
        ? h("div", {}, a.finding && h("div", {}, a.finding.label), a.finding && a.finding.reason && h("div", { class: "dim" }, a.finding.reason),
          h("div", { class: "dim" }, "Not checked by anyone yet"))
        : h("div", {}, a.kind === "rectangle" && a.body ? h("div", {}, a.body) : null,
          h("div", { class: "dim" }, `${a.author ? a.author.name : "Unknown"} · ${fDate(a.created_at)}`)),
      a.can_delete
        ? h("button", { class: "card-delete", onclick: () => removeMark(a) }, "Remove")
        : h("div", { class: "dim" }, `Only ${a.author ? a.author.name : "the author"} can remove this`));
    placeNear(card, el.getBoundingClientRect(), false);
  }

  async function removeMark(a) {
    hideCard();
    try { await setDoc(await api("POST", `/documents/api/annotations/${a.id}/delete/`)); toast("Removed."); loadList(); }
    catch (e) { toast(e.message, "error"); }
  }

  // --------------------------------------------------------------- selecting text → the mark menu

  function pageOf(node) {
    const el = node && (node.nodeType === 1 ? node : node.parentElement);
    return el && el.closest(".page");
  }

  // pdf.js lays text out as many small spans; merge their boxes into one rectangle per line.
  function lineRects(clientRects, pageEl) {
    const pr = pageEl.getBoundingClientRect();
    const lines = [];
    for (const r of clientRects) {
      if (r.width < 1 || r.height < 1) continue;
      const line = lines.find((l) => Math.abs(l.top - r.top) < r.height * 0.5);
      if (line) { line.left = Math.min(line.left, r.left); line.right = Math.max(line.right, r.right); line.bottom = Math.max(line.bottom, r.bottom); }
      else lines.push({ top: r.top, bottom: r.bottom, left: r.left, right: r.right });
    }
    return lines.map((l) => ({ x: (l.left - pr.left) / pr.width, y: (l.top - pr.top) / pr.height, width: (l.right - l.left) / pr.width, height: (l.bottom - l.top) / pr.height }));
  }

  document.addEventListener("mouseup", (e) => {
    if (e.target.closest && e.target.closest("#selmenu, #popover, .modal")) return;
    setTimeout(() => {
      if (!working() || state.tool !== "select") return;  // reading only: selecting text is just selecting text
      const sel = window.getSelection();
      const text = sel ? sel.toString().trim() : "";
      if (!text || !sel.rangeCount) return;
      const range = sel.getRangeAt(0);
      const pageEl = pageOf(range.startContainer);
      if (!pageEl || pageEl !== pageOf(range.endContainer)) return;
      const rects = lineRects(range.getClientRects(), pageEl);
      if (!rects.length) return;
      showMarkMenu({ page: Number(pageEl.dataset.page), rects, text }, range.getBoundingClientRect());
    }, 0);
  });

  function showMarkMenu(target, anchorRect) {
    hideCard();
    const menu = $("#selmenu");
    const done = () => { menu.hidden = true; window.getSelection().removeAllRanges(); };
    fill(menu, 
      COLOURS.map((c) => h("button", { class: "dot", style: { background: c }, title: "Highlight", onclick: () => {
        done(); saveEntry({ type: "annotation", kind: "highlight", colour: c, page: target.page, rects: target.rects, text: target.text });
      } })),
      h("span", { class: "sep" }),
      h("button", { class: "menu-btn", onclick: () => { done(); noteDialog(target, anchorRect); } }, "Note"),
      h("button", { class: "menu-btn", onclick: () => { done(); codeDialog(target); } }, "Code"),
      h("button", { class: "menu-btn", onclick: () => {
        done(); saveEntry({ type: "annotation", kind: "redact", colour: "#000000", page: target.page, rects: target.rects, text: target.text });
      } }, "Redact"));
    placeNear(menu, anchorRect, false);
  }

  // ------------------------------------------------------------------------------ the toolbar
  //
  // Shown once you start filing. Select: choose text, then what to do with it. Highlight, Code box
  // and Redact: drag over an area — a highlighter marks a region, not only the words in it. Note:
  // click where it goes.

  function renderTools() {
    const on = working();
    $("#tools").hidden = !on;
    const pages = $("#pages");
    pages.className = `pages tool-${on ? state.tool : "none"}`;
    document.querySelectorAll(".tools button").forEach((b) => b.classList.toggle("active", b.dataset.tool === state.tool));
    const sw = $("#swatches");
    sw.replaceChildren();
    if (state.tool === "highlight" || state.tool === "note") {
      const list = state.tool === "note" ? NOTE_INKS : COLOURS;
      const current = state.tool === "note" ? state.ink : state.colour;
      for (const c of list) {
        sw.append(h("button", { class: `dot small ${c === current ? "active" : ""}`, style: { background: c }, title: state.tool === "note" ? "Ink" : "Highlighter",
          onclick: () => { if (state.tool === "note") state.ink = c; else state.colour = c; renderTools(); } }));
      }
    }
    const hint = {
      select: "Select text on the letter, then choose: highlight, note, code or redact.",
      highlight: "Drag over any area of the letter to highlight it.",
      note: "Click on the letter where the note should go.",
      code: "Drag a box around the words to code.",
      redact: "Drag a box over what to black out.",
    };
    $("#hint").textContent = on ? hint[state.tool] : (routedHere() ? "" : "Reading only — press Start filing to mark up, code and comment.");
    $("#hint").hidden = !$("#hint").textContent;
  }
  document.querySelectorAll(".tools button").forEach((b) => b.addEventListener("click", () => { state.tool = b.dataset.tool; closeFloating(); renderTools(); }));

  function bindBoxLayer(layer, page) {
    let drag = null;
    let preview = null;
    const at = (e) => {
      const r = layer.getBoundingClientRect();
      return { x: Math.min(Math.max((e.clientX - r.left) / r.width, 0), 1), y: Math.min(Math.max((e.clientY - r.top) / r.height, 0), 1) };
    };
    layer.addEventListener("mousedown", (e) => {
      const p = at(e);
      drag = { sx: p.x, sy: p.y, x: p.x, y: p.y };
      preview = h("div", { class: "boxpreview" });
      preview.style.setProperty("--hl", state.colour);
      layer.append(preview);
    });
    layer.addEventListener("mousemove", (e) => {
      if (!drag) return;
      const p = at(e);
      drag.x = p.x; drag.y = p.y;
      Object.assign(preview.style, { left: `${Math.min(drag.sx, drag.x) * 100}%`, top: `${Math.min(drag.sy, drag.y) * 100}%`,
        width: `${Math.abs(drag.x - drag.sx) * 100}%`, height: `${Math.abs(drag.y - drag.sy) * 100}%` });
    });
    const finish = () => {
      if (!drag) return;
      const g = { x: Math.min(drag.sx, drag.x), y: Math.min(drag.sy, drag.y), width: Math.abs(drag.x - drag.sx), height: Math.abs(drag.y - drag.sy) };
      drag = null;
      const anchor = preview.getBoundingClientRect();
      preview.remove();
      if (state.tool === "note") {  // a click, not a drag: the note goes where you clicked
        noteDialog({ page, rects: [{ x: g.x, y: g.y, width: 0, height: 0 }] }, anchor, true);
        return;
      }
      if (g.width < 0.01 || g.height < 0.01) return;
      const target = { page, rects: [g], text: "", box: g };
      if (state.tool === "code") codeDialog(target);
      else if (state.tool === "redact") saveEntry({ type: "annotation", kind: "redact", colour: "#000000", ...target });
      else if (state.tool === "highlight") saveEntry({ type: "annotation", kind: "highlight", colour: state.colour, ...target });
    };
    layer.addEventListener("mouseup", finish);
    layer.addEventListener("mouseleave", () => { if (drag && state.tool !== "note") finish(); });
  }

  async function saveEntry(entry, message) {
    try {
      await setDoc(await api("POST", `/documents/api/${state.doc.id}/entry/`, entry));
      if (message) toast(message);
      return true;
    } catch (e) { toast(e.message, "error"); return false; }
  }

  function noteDialog(target, anchorRect, atPoint = false) {
    const pop = $("#popover");
    const input = h("textarea", { rows: 3, placeholder: "Write a note on the letter…", style: { color: state.ink } });
    const inks = h("div", { class: "row" }, NOTE_INKS.map((c) => h("button", { class: `dot small ${c === state.ink ? "active" : ""}`, style: { background: c },
      onclick: (e) => { state.ink = c; input.style.color = c; inks.querySelectorAll(".dot").forEach((d) => d.classList.toggle("active", d === e.currentTarget)); } })));
    const last = target.rects[target.rects.length - 1];
    fill(pop, h("strong", {}, "Note"), input, h("div", { class: "row between" }, inks,
      h("div", { class: "row" }, h("button", { class: "btn small ghost", onclick: closeFloating }, "Cancel"),
        h("button", { class: "btn small primary", onclick: () => {
          if (!input.value.trim()) return input.focus();
          closeFloating();
          saveEntry({ type: "annotation", kind: "note", colour: state.ink, page: target.page, body: input.value.trim(),
            geometry: atPoint ? { x: Math.min(0.85, last.x), y: Math.min(0.97, last.y), width: 0, height: 0 }
              : { x: Math.min(0.68, last.x), y: Math.min(0.97, last.y + last.height + 0.004), width: 0, height: 0 } });
        } }, "Add note"))));
    placeNear(pop, anchorRect);
    input.focus();
  }

  // ------------------------------------------------------------------------------------- codes

  async function codeDialog(target) {
    if (!SNOMED) { toast("SNOMED CT is not installed — see Settings → SNOMED CT.", "error"); return; }
    let text = target.text;
    if (!text && target.box) {
      try { text = (await api("GET", `/documents/api/${state.doc.id}/text/?${new URLSearchParams({ page: target.page, ...target.box })}`)).text; } catch (e) { text = ""; }
    }
    const results = h("div", { class: "results tall" });
    const input = h("input", { type: "search", value: text.slice(0, 120), placeholder: "Search the official SNOMED CT list…" });
    const run = async () => {
      const q = input.value.trim();
      results.replaceChildren(h("div", { class: "small muted pad-s" }, "Searching…"));
      if (q.length < 2) { results.replaceChildren(); return; }
      const data = await api("GET", `/documents/api/snomed/?q=${encodeURIComponent(q)}`);
      results.replaceChildren();
      for (const r of data.results) {
        results.append(h("button", { class: "result", onclick: () => pick(r) },
          h("div", {}, h("div", {}, r.term), r.matched !== r.term && h("div", { class: "small muted" }, `matched “${r.matched}”`)),
          h("span", { class: "code-id" }, r.concept_id)));
      }
      if (!data.results.length) results.append(h("div", { class: "small muted pad-s" }, `Nothing in the official list matched “${q}”. Try other words — e.g. the condition's full name.`));
    };
    let timer = null;
    input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(run, 250); });
    // The suggestions for the words you selected come first, when the model found something there.
    const norm = (v) => (v || "").toLowerCase().replace(/\s+/g, " ").trim();
    const picked = norm(text);
    const suggested = picked ? state.doc.findings.filter((f) => f.codes.length && (norm(f.quote).includes(picked) || picked.includes(norm(f.quote))))
      .flatMap((f) => f.codes.map((c) => ({ ...c, from: f.label }))) : [];
    const box = target.box || unionBox(target.rects);
    const pick = async (c) => { closeModal(); await saveEntry({ type: "code", concept_id: c.concept_id, page: target.page, box }, `Coded: ${c.term}`); };
    openModal(h("div", {}, h("h3", {}, "Add a SNOMED CT code"),
      h("div", { class: "quote-box" }, h("div", { class: "small muted" }, "Coding this text from the letter"),
        h("div", {}, text ? `“${text}”` : h("span", { class: "muted" }, "No text could be read inside the box — type what you are coding."))),
      suggested.length ? h("div", { class: "results tall" }, suggested.map((c) => h("button", { class: "result", onclick: () => pick(c) },
        h("div", {}, h("div", {}, c.term), h("div", { class: "small muted" }, `Suggested for “${c.from}”`)), h("span", { class: "code-id" }, c.concept_id)))) : null,
      input, results, h("div", { class: "row end" }, h("button", { class: "btn", onclick: closeModal }, "Cancel"))));
    input.focus();
    if (input.value.trim()) run();
  }

  function unionBox(rects) {
    const x = Math.min(...rects.map((r) => r.x));
    const y = Math.min(...rects.map((r) => r.y));
    return { x, y, width: Math.max(...rects.map((r) => r.x + r.width)) - x, height: Math.max(...rects.map((r) => r.y + r.height)) - y };
  }

  // ----------------------------------------------------------------------------------------- rail

  document.querySelectorAll(".railtabs button").forEach((b) => b.addEventListener("click", () => { state.tab = b.dataset.tab; renderRail(); }));

  const section = (title, ...children) => h("section", { class: "railsec" }, title && h("h3", { class: "sec-title" }, title), ...children);

  function renderRail() {
    const d = state.doc;
    document.querySelectorAll(".railtabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === state.tab));
    $("#rail-details").hidden = state.tab !== "details";
    $("#rail-history").hidden = state.tab !== "history";
    if (!d) return;
    renderHistory();
    const rail = $("#rail-details");
    rail.replaceChildren();
    if (d.read.summary) rail.append(section("Summary", h("p", { class: "summary" }, d.read.summary)));
    rail.append(findingsSection(), codesSection(), commentsSection(), inboxesSection());
  }

  function findingsSection() {
    const d = state.doc;
    if (!d.read.at || d.read.by_model === false) {
      return section("What the model found", h("p", { class: "small muted" }, d.lifecycle === "exception" ? "Not read — this file is an exception." : "Not read yet."));
    }
    const items = [...d.findings].sort((a, b) => Number(WORK.has(b.kind)) - Number(WORK.has(a.kind)));
    return section("What the model found",
      !items.length && h("p", { class: "small muted" }, "Nothing in this letter needed marking."),
      items.map((f) => {
        const c = f.kind === "diagnosis" && CERTAINTY[f.certainty];
        return h("div", { class: `finding ${WORK.has(f.kind) ? "work" : ""}`, onclick: () => scrollToFinding(f), title: f.reason },
          h("div", { class: "row wrap" }, h("span", { class: "finding-kind" }, KIND_TITLES[f.kind] || f.kind),
            c && h("span", { class: `tag ${c[1]}`, title: c[2] }, c[0]),
            f.confidence === "weak" && f.kind !== "diagnosis" && h("span", { class: "tag warn", title: "The letter implies this rather than stating it." }, "Implied"),
            f.highlighted && !f.placed && h("span", { class: "tag", title: "The words could not be found exactly once on the page, so it was not highlighted." }, "Not highlighted")),
          h("div", { class: "finding-label" }, f.label),
          h("div", { class: "small muted italic" }, `“${f.quote}”`));
      }),
      h("div", { class: "small faint" }, `Not checked by anyone · ${d.read.model}`));
  }

  function scrollToFinding(f) {
    const a = state.doc.annotations.find((m) => m.finding && m.finding.quote === f.quote);
    if (!a) return;
    const pageEl = $(`.page[data-page="${a.page}"]`);
    if (pageEl) $("#pages").scrollTo({ top: pageEl.offsetTop + a.geometry.y * pageEl.clientHeight - 140, behavior: "smooth" });
  }

  function codesSection() {
    const d = state.doc;
    const suggested = [];
    for (const f of d.findings) for (const c of f.codes) if (!d.codes.some((x) => x.concept_id === c.concept_id)) suggested.push({ ...c, from: f.label });
    const results = h("div", { class: "results" });
    const input = h("input", { type: "search", placeholder: SNOMED ? "Search SNOMED CT…" : "SNOMED CT is not installed", disabled: !SNOMED });
    let timer = null;
    input.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(async () => {
        results.replaceChildren();
        if (input.value.trim().length < 2) return;
        const data = await api("GET", `/documents/api/snomed/?q=${encodeURIComponent(input.value.trim())}`);
        for (const r of data.results.slice(0, 8)) {
          results.append(h("button", { class: "result", onclick: () => saveEntry({ type: "code", concept_id: r.concept_id }, `Coded: ${r.term}`) },
            h("span", {}, r.term), h("span", { class: "code-id" }, r.concept_id)));
        }
        if (!data.results.length) results.append(h("div", { class: "small muted pad-s" }, "Nothing in the official list matched."));
      }, 250);
    });
    const on = working();
    return section("Clinical codes",
      !d.codes.length && !on && h("p", { class: "small muted" }, "No codes yet."),
      d.codes.map((c) => h("div", { class: "code-row" },
        h("div", { class: "grow" }, h("div", {}, c.term), h("div", { class: "small muted" }, `${c.concept_id} · ${c.by ? c.by.name : ""}`)),
        on && h("button", { class: "iconbtn", title: "Remove code", onclick: async () => {
          try { await setDoc(await api("POST", `/documents/api/codes/${c.id}/delete/`)); } catch (e) { toast(e.message, "error"); }
        } }, "✕"))),
      on && suggested.map((c) => h("div", { class: "code-row suggested" },
        h("div", { class: "grow" }, h("div", {}, c.term), h("div", { class: "small muted" }, `${c.concept_id} · suggested for “${c.from}”`)),
        h("button", { class: "btn tiny", onclick: () => saveEntry({ type: "code", concept_id: c.concept_id, from_suggestion: true }, `Coded: ${c.term}`) }, "Add"))),
      on && input, on && results);
  }

  function commentsSection() {
    const d = state.doc;
    const input = h("textarea", { rows: 2, placeholder: "Add a comment…" });
    const post = h("button", { class: "btn small", onclick: async () => {
      if (!input.value.trim()) return;
      if (await saveEntry({ type: "comment", body: input.value.trim() })) input.value = "";
    } }, "Comment");
    const on = working();
    return section("Comments",
      !d.comments.length && !on && h("p", { class: "small muted" }, "No comments."),
      d.comments.map((c) => h("div", { class: "comment" },
        h("div", { class: "row between" }, h("span", { class: "small strong" }, c.author ? c.author.name : "—"),
          h("span", { class: "row" }, h("span", { class: "small faint" }, fDate(c.at)),
            c.mine && on && h("button", { class: "iconbtn tiny", title: "Remove comment", onclick: async () => {
              try { await setDoc(await api("POST", `/documents/api/comments/${c.id}/delete/`)); } catch (e) { toast(e.message, "error"); }
            } }, "✕"))),
        h("div", {}, c.body))),
      on && input, on && h("div", { class: "row end-tight" }, post));
  }

  // Where else the letter is, as a status. Each inbox finishes its own copy from that inbox, so
  // there is no "Done" here — and an inbox it has already been sent to is never offered again.
  function inboxesSection() {
    const d = state.doc;
    const sentTo = new Set(d.streams.filter((s) => s.stream !== "practice" && s.state !== "not_relevant").map((s) => s.stream));
    const here = routedHere();
    const routed = d.streams.filter((s) => s.stream !== "practice" && (!here || s.stream !== here.stream));
    const addable = Object.keys(INBOX_TITLES).filter((k) => k !== "practice" && !sentTo.has(k));
    const select = h("select", {}, h("option", { value: "" }, "Send to another inbox…"), addable.map((k) => h("option", { value: k }, INBOX_TITLES[k])));
    select.addEventListener("change", () => { if (select.value) act(`streams/${select.value}/add`, null, `Sent to ${INBOX_TITLES[select.value]}.`); });
    const statusOf = (s) => (s.state === "new" ? ["Waiting there", "info"] : s.state === "completed" ? ["Done", "ok"] : ["Not required", ""]);
    return section("Other inboxes",
      !routed.length && h("p", { class: "small muted" }, "Only in the practice inbox."),
      routed.map((s) => {
        const [label, cls] = statusOf(s);
        return h("div", { class: "route" },
          h("div", { class: "row between" }, h("span", { class: `tag ${s.stream === "safeguarding" ? "danger" : "info"}` }, INBOX_TITLES[s.stream]),
            h("span", { class: `tag ${cls}` }, label)),
          h("div", { class: "small muted" }, s.opened_by === "person" ? "Sent by a person" : s.reason || "Sent by the model"),
          s.state === "not_relevant" && s.close_note && h("div", { class: "small muted" }, `Reason: ${s.close_note}`),
          s.quote && h("div", { class: "small faint italic" }, `“${s.quote}”`));
      }),
      working() && (d.suggested_inboxes || []).filter((s) => !sentTo.has(s.inbox)).map((s) => h("div", { class: "route suggested" },
        h("div", { class: "row between" }, h("span", { class: "small" }, `The model thinks this may be for ${INBOX_TITLES[s.inbox]}`),
          h("button", { class: "btn tiny", onclick: () => act(`streams/${s.inbox}/add`, null, `Sent to ${INBOX_TITLES[s.inbox]}.`) }, "Send")),
        h("div", { class: "small faint italic" }, `“${s.quote}”`))),
      working() && addable.length ? select : null);
  }

  async function rejectStream(stream) {
    const note = await ask({ title: `Not a ${INBOX_TITLES[stream].toLowerCase()} matter?`, label: "Why not?",
      help: "The letter stays in every other inbox. Your reason is kept in the history.", confirm: "Not required", danger: true });
    if (note) act(`streams/${stream}/reject`, { note });
  }

  function renderHistory() {
    const d = state.doc;
    const events = state.fullHistory ? d.events : d.events.filter((e) => !e.quiet);
    // Downloads are kept for information governance ("who took a copy?") but are not everyday history.
    // The switch only appears when there is something to show.
    const downloads = d.events.filter((e) => e.quiet).length;
    const toggle = downloads > 0 && h("label", { class: "small muted row" }, h("input", { type: "checkbox", checked: state.fullHistory || null,
      onchange: (e) => { state.fullHistory = e.target.checked; renderHistory(); } }), `Show downloads (${downloads})`);
    $("#rail-history").replaceChildren(section(null, toggle,
      !events.length && h("p", { class: "small muted" }, "Nothing has happened to this letter yet."),
      h("ol", { class: "timeline" }, events.map((e) => h("li", {},
        h("div", {}, h("span", { class: "strong" }, e.actor), " ", e.detail || e.action.replace(/_/g, " ")),
        h("div", { class: "small faint" }, `${fDate(e.at)}${e.stream ? ` · ${INBOX_TITLES[e.stream] || e.stream}` : ""}`))))));
  }

  // -------------------------------------------------------------------------------------- dialogs

  function matchDialog() {
    const d = state.doc;
    const results = h("div", {});
    const show = (patients) => {
      results.replaceChildren();
      for (const p of patients) {
        results.append(h("div", { class: "candidate" },
          h("div", {}, h("div", { class: "strong" }, p.name), h("div", { class: "small muted" }, `NHS ${p.nhs} · Born ${p.dob}`)),
          h("button", { class: "btn small primary", onclick: async () => { closeModal(); await act("match", { patient: p.id }, `Linked to ${p.name}.`); } }, "Select")));
      }
      if (!patients.length) results.append(h("p", { class: "small muted" }, "No patients found."));
    };
    const input = h("input", { type: "search", placeholder: "Surname or NHS number" });
    let timer = null;
    input.addEventListener("input", () => {
      clearTimeout(timer);
      timer = setTimeout(async () => show((await api("GET", `/documents/api/patients/?q=${encodeURIComponent(input.value)}`)).patients), 250);
    });
    openModal(h("div", {}, h("h3", {}, "Find the patient"),
      d.match.blocked_by && h("p", { class: "small muted" }, `Not matched automatically: ${d.match.blocked_by}`),
      input, d.candidates.length ? h("div", { class: "small muted mt" }, "Possible matches from the letter") : null, results,
      h("div", { class: "row end" }, h("button", { class: "btn", onclick: closeModal }, "Cancel"))));
    if (d.candidates.length) show(d.candidates);
    input.focus();
  }

  function completeDialog() {
    const d = state.doc;
    if (!d.patient && d.lifecycle !== "exception") { matchDialog(); return; }
    const nhsInput = d.confirm_nhs && h("input", { placeholder: "NHS number from the letter", inputmode: "numeric" });
    openModal(h("div", {}, h("h3", {}, "Complete this letter"),
      d.patient ? h("p", {}, "File to ", h("strong", {}, d.patient.name), ` (NHS ${d.patient.nhs}) and remove it from your inbox.`) : h("p", {}, "Remove it from your inbox."),
      d.codes.length ? h("p", { class: "small muted" }, `${d.codes.length} code(s) on this letter.`) : null,
      nhsInput && h("label", { class: "small" }, "Type the NHS number from the letter to confirm"), nhsInput,
      h("div", { class: "row end" }, h("button", { class: "btn", onclick: closeModal }, "Cancel"),
        h("button", { class: "btn primary", onclick: async () => { closeModal(); await act("complete", { nhs: nhsInput ? nhsInput.value : "" }, "Completed."); } }, "Complete"))));
    if (nhsInput) nhsInput.focus();
  }

  // ------------------------------------------------------------------------------------- wiring

  $("#zoom-in").addEventListener("click", () => { state.zoom = Math.min(ZOOM.max, state.zoom + ZOOM.step); if (state.pdf) renderPages(); });
  $("#zoom-out").addEventListener("click", () => { state.zoom = Math.max(ZOOM.min, state.zoom - ZOOM.step); if (state.pdf) renderPages(); });
  $("#zoom-reset").addEventListener("click", () => { state.zoom = 1; if (state.pdf) renderPages(); });
  let resizeTimer = null;
  window.addEventListener("resize", () => { clearTimeout(resizeTimer); resizeTimer = setTimeout(() => state.pdf && renderPages(), 250); });

  loadList().then(() => {
    const id = Number(new URLSearchParams(location.search).get("doc"));
    if (id) openDoc(id);
  });
})();
