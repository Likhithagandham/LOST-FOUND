// Lost & Found Detective — vanilla JS single-page app.
// Security: all user-provided text is inserted with textContent (never innerHTML),
// so stored XSS is impossible by construction. Auth uses an HttpOnly cookie.
"use strict";

const state = { user: null, meta: null, unread: 0 };
const $ = (sel) => document.querySelector(sel);
const main = $("#main");

const CATEGORY_ICONS = {
  id_card: "🪪", phone: "📱", laptop: "💻", electronics: "🎧", wallet: "👛", keys: "🔑",
  bag: "🎒", book: "📘", bottle: "🧴", clothing: "🧥", accessory: "⌚", other: "📦",
};
const SIGNAL_LABELS = { text: "Description", image: "Photo", category: "Category", location: "Location", time: "Timing" };

/* ---------- tiny DOM helper (safe by default) ---------- */
function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "className") el.className = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}
const label = (text) => String(text).replace(/_/g, " ");
const fmtDate = (iso) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
const pct = (x) => `${Math.round(x * 100)}%`;

/* ---------- API ---------- */
async function api(path, { method = "GET", body, form } = {}) {
  const opts = { method, headers: { "X-Requested-With": "fetch" }, credentials: "same-origin" };
  if (form) opts.body = form;
  else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const res = await fetch(path, opts);
  if (res.status === 204) return null;
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && path !== "/api/auth/login") { state.user = null; renderAuthChrome(); }
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
    throw new Error(detail || `Request failed (${res.status})`);
  }
  return data;
}

/* ---------- feedback ---------- */
let toastTimer;
function toast(message, isError = false) {
  const el = $("#toast");
  el.textContent = message;
  el.className = isError ? "toast error" : "toast";
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 5000);
}
function announce(message) { $("#live").textContent = message; }

function setView(title, ...content) {
  document.title = `${title} · Lost & Found Detective`;
  main.replaceChildren(...content);
  main.focus({ preventScroll: true });
  window.scrollTo(0, 0);
  announce(`${title} loaded`);
}

async function withBusy(button, fn) {
  const original = button.textContent;
  button.disabled = true;
  button.textContent = "Working…";
  try { return await fn(); }
  catch (err) { toast(err.message, true); return undefined; }
  finally { button.disabled = false; button.textContent = original; }
}

/* ---------- chrome ---------- */
function renderAuthChrome() {
  const signedIn = Boolean(state.user);
  $("#main-nav").hidden = !signedIn;
  $("#header-actions").hidden = !signedIn;
  $("#admin-link").hidden = !(signedIn && state.user.role === "admin");
  $("#user-name").textContent = signedIn ? state.user.name : "";
  if (!signedIn) renderAuth();
}

function highlightNav() {
  for (const a of document.querySelectorAll("#main-nav a")) {
    if (location.hash.startsWith(a.getAttribute("href"))) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
}

async function refreshUnread() {
  if (!state.user) return;
  try {
    const list = await api("/api/notifications");
    state.unread = list.filter((n) => !n.is_read).length;
    const badge = $("#unread-count");
    badge.hidden = state.unread === 0;
    badge.textContent = String(state.unread);
    $("#bell").setAttribute("aria-label", `Notifications, ${state.unread} unread`);
  } catch { /* non-critical */ }
}

/* ---------- views: auth ---------- */
function renderAuth(mode = "login") {
  const isLogin = mode === "login";
  const form = h("form", { className: "card", novalidate: true },
    h("div", { className: "tabs", role: "tablist", "aria-label": "Account" },
      h("button", { type: "button", role: "tab", className: "btn btn-ghost", "aria-selected": String(isLogin), onclick: () => renderAuth("login") }, "Sign in"),
      h("button", { type: "button", role: "tab", className: "btn btn-ghost", "aria-selected": String(!isLogin), onclick: () => renderAuth("register") }, "Create account")),
    !isLogin && field("Full name", h("input", { id: "f-name", name: "name", required: true, autocomplete: "name", minlength: 2, maxlength: 60 })),
    field("Email", h("input", { id: "f-email", name: "email", type: "email", required: true, autocomplete: "email" })),
    field("Password", h("input", { id: "f-password", name: "password", type: "password", required: true, minlength: 8,
      autocomplete: isLogin ? "current-password" : "new-password" }),
      isLogin ? null : "At least 8 characters, mixing letters with numbers or symbols."),
    h("button", { type: "submit", className: "btn" }, isLogin ? "Sign in" : "Create account"),
    h("p", { className: "muted demo-note" }, "Demo data? Run ", h("code", {}, "python -m scripts.seed_demo"), " and sign in with an account it prints."));

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(form));
    await withBusy(form.querySelector("[type=submit]"), async () => {
      state.user = await api(isLogin ? "/api/auth/login" : "/api/auth/register", { method: "POST", body: data });
      renderAuthChrome();
      location.hash = "#/dashboard";
      route();
    });
  });

  setView(isLogin ? "Sign in" : "Create account",
    h("div", { className: "auth-wrap" },
      h("div", { className: "pitch" },
        h("h1", {}, "Lost something? Found something?"),
        h("p", { className: "muted" }, "Our AI agents match lost and found reports by photo, description, place and time — then verify ownership before anything changes hands.")),
      form));
}

function field(text, control, hint) {
  const id = control.id;
  const hintId = hint ? `${id}-hint` : null;
  if (hintId) control.setAttribute("aria-describedby", hintId);
  return h("div", { className: "field" },
    h("label", { for: id }, text, control.required ? h("span", { "aria-hidden": "true" }, " *") : null),
    hint ? h("span", { className: "hint", id: hintId }, hint) : null,
    control);
}

/* ---------- views: dashboard ---------- */
function itemThumb(item) {
  return item.image_url
    ? h("img", { src: item.image_url, alt: `Photo of ${item.title}`, loading: "lazy" })
    : h("div", { className: "thumb-placeholder", role: "img", "aria-label": label(item.category) }, CATEGORY_ICONS[item.category] || "📦");
}

function scoreClass(score) { return score >= 0.75 ? "score high" : score >= 0.55 ? "score mid" : "score"; }

function itemCard(item, { showMatches = false } = {}) {
  const matches = (item.matches || []).filter((m) => m.status !== "dismissed");
  return h("article", { className: "card item-card" },
    itemThumb(item),
    h("div", { className: "meta" },
      h("span", { className: `chip ${item.kind}` }, item.kind.toUpperCase()),
      h("span", { className: "chip status" }, label(item.status)),
      h("span", { className: "chip" }, label(item.category))),
    h("h3", {}, h("a", { href: `#/item/${item.id}` }, item.title)),
    h("p", { className: "meta" }, `📍 ${item.location}`, ` · 🕒 ${fmtDate(item.occurred_at)}`),
    showMatches && (matches.length
      ? h("div", {},
          h("strong", {}, `${matches.length} AI match${matches.length > 1 ? "es" : ""}`),
          h("ul", { className: "match-list" }, matches.map((m) =>
            h("li", {}, h("a", { className: "match-link", href: `#/match/${m.id}` },
              h("span", {}, m.counterpart.title, h("span", { className: "muted" }, ` · ${label(m.status)}`)),
              h("span", { className: scoreClass(m.score) }, pct(m.score)))))))
      : h("p", { className: "muted" }, "🕵️ Agents are watching for a match…")));
}

async function renderDashboard() {
  const items = await api("/api/items/mine");
  const lost = items.filter((i) => i.kind === "lost");
  const found = items.filter((i) => i.kind === "found");
  const matchCount = items.reduce((n, i) => n + i.matches.filter((m) => m.status !== "dismissed").length, 0);
  const returned = items.filter((i) => i.status === "returned").length;

  const section = (title, list, emptyText) => h("section", { "aria-labelledby": `h-${title}` },
    h("h2", { id: `h-${title}` }, title),
    list.length ? h("div", { className: "cards" }, list.map((i) => itemCard(i, { showMatches: true })))
      : h("div", { className: "card empty" }, emptyText));

  setView("My dashboard",
    h("div", { className: "hero" },
      h("div", {}, h("h1", {}, `Hi ${state.user.name.split(" ")[0]} 👋`),
        h("p", { className: "muted" }, "Your reports, live AI matches and recovery progress.")),
      h("div", { className: "btn-row" },
        h("a", { className: "btn", href: "#/report/lost" }, "I lost something"),
        h("a", { className: "btn btn-success", href: "#/report/found" }, "I found something"))),
    h("div", { className: "stats" },
      stat(lost.length, "Lost reports"), stat(found.length, "Found reports"),
      stat(matchCount, "AI matches"), stat(returned, "Recovered")),
    section("My lost items", lost, "No lost reports. Hopefully it stays that way!"),
    section("Items I found", found, "Found something? Report it and our agents will find the owner."));
}
const stat = (value, text) => h("div", { className: "card stat" }, h("strong", {}, value), text);

/* ---------- views: report ---------- */
function renderReport(kind) {
  const isFound = kind === "found";
  const now = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  const preview = h("img", { className: "preview", alt: "Selected photo preview", hidden: true });
  const fileInput = h("input", { id: "f-image", name: "image", type: "file", accept: "image/jpeg,image/png,image/webp" });
  fileInput.addEventListener("change", () => {
    const file = fileInput.files[0];
    if (file) { preview.src = URL.createObjectURL(file); preview.hidden = false; } else preview.hidden = true;
  });

  const form = h("form", { className: "card", novalidate: true },
    field("What is it?", h("input", { id: "f-title", name: "title", required: true, minlength: 3, maxlength: 80,
      placeholder: isFound ? "e.g. Black Samsung phone" : "e.g. Blue HP laptop backpack" })),
    field("Describe it", h("textarea", { id: "f-description", name: "description", required: true, minlength: 10, maxlength: 1000 }),
      "Brand, colour, size, anything visible. The more detail, the better the match."),
    h("div", { className: "grid-2" },
      field("Category", h("select", { id: "f-category", name: "category" },
        h("option", { value: "" }, "Let AI decide"),
        state.meta.categories.map((c) => h("option", { value: c }, `${CATEGORY_ICONS[c] || ""} ${label(c)}`))),
        "Leave on “Let AI decide” if unsure."),
      field(isFound ? "Where did you find it?" : "Where did you lose it?",
        h("select", { id: "f-location", name: "location", required: true },
          state.meta.locations.map((l) => h("option", { value: l }, l)))),
      field("Exact spot (optional)", h("input", { id: "f-detail", name: "location_detail", maxlength: 120, placeholder: "e.g. 2nd floor reading room" })),
      field(isFound ? "When did you find it?" : "When did you (last) have it?",
        h("input", { id: "f-when", name: "occurred_at", type: "datetime-local", required: true, max: now, value: now }))),
    field("Photo (optional, recommended)", fileInput, "JPEG/PNG/WebP up to 5 MB. Location metadata is removed automatically."),
    preview,
    isFound && h("div", { className: "private-box" },
      field("🔒 Private identifying details", h("textarea", { id: "f-secret", name: "secret_details", required: true, minlength: 8, maxlength: 500,
        placeholder: "e.g. Cat sticker on the back; name 'Riya' written inside the cover; cracked bottom-left corner" }),
        "Never shown publicly. Our Verification Agent turns these into questions only the real owner can answer. Separate details with semicolons.")),
    h("div", { className: "btn-row" },
      h("button", { type: "submit", className: isFound ? "btn btn-success" : "btn" }, "Submit report"),
      h("a", { className: "btn btn-ghost", href: "#/dashboard" }, "Cancel")));

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    let firstInvalid = null;
    for (const el of form.querySelectorAll("input, textarea, select")) {
      const ok = el.checkValidity();
      el.setAttribute("aria-invalid", String(!ok));
      if (!ok && !firstInvalid) firstInvalid = el;
    }
    if (firstInvalid) { firstInvalid.focus(); toast(`Please check: ${firstInvalid.labels[0].textContent.replace(" *", "")}`, true); return; }

    const data = new FormData(form);
    data.set("kind", kind);
    data.set("occurred_at", new Date(data.get("occurred_at")).toISOString());
    if (!fileInput.files.length) data.delete("image");
    await withBusy(form.querySelector("[type=submit]"), async () => {
      announce("Submitting. Agents are analysing your report.");
      const item = await api("/api/items", { method: "POST", form: data });
      const n = item.matches.length;
      toast(n ? `Report saved — ${n} possible match${n > 1 ? "es" : ""} found!` : "Report saved. Agents will keep watching for a match.");
      location.hash = `#/item/${item.id}`;
    });
  });

  setView(isFound ? "Report a found item" : "Report a lost item",
    h("h1", {}, isFound ? "🙌 Report a found item" : "😟 Report a lost item"),
    h("p", { className: "muted" }, isFound
      ? "Thank you for helping! We'll find the owner and verify them before any hand-over."
      : "Tell us what you lost. Our agents compare it against every found report — now and as new ones arrive."),
    form);
}

/* ---------- views: browse ---------- */
async function renderBrowse() {
  const select = h("select", { id: "f-filter" },
    h("option", { value: "" }, "All categories"),
    state.meta.categories.map((c) => h("option", { value: c }, label(c))));
  const grid = h("div", { className: "cards", "aria-live": "polite" });
  const load = async () => {
    const q = select.value ? `?category=${encodeURIComponent(select.value)}` : "";
    const items = await api(`/api/items/found${q}`);
    grid.replaceChildren(...(items.length ? items.map((i) => itemCard(i))
      : [h("div", { className: "card empty" }, "No found items in this category yet.")]));
  };
  select.addEventListener("change", load);
  setView("Browse found items",
    h("h1", {}, "Browse found items"),
    h("p", { className: "muted" }, "Recognise something? Report it as lost and the Matching Agent will link it automatically — ownership is verified with private questions."),
    h("div", { className: "field" }, h("label", { for: "f-filter" }, "Filter by category"), select),
    grid);
  await load();
}

/* ---------- views: item detail ---------- */
function timeline(events) {
  if (!events.length) return h("p", { className: "muted" }, "No agent activity yet.");
  return h("ol", { className: "timeline" }, events.map((e) => h("li", {},
    h("span", { className: "agent-name" }, e.agent), " · ", label(e.action),
    h("time", { datetime: e.created_at }, fmtDate(e.created_at)),
    h("div", {}, e.detail))));
}

async function renderItem(id) {
  const item = await api(`/api/items/${id}`);
  const isMine = Boolean(item.is_mine);
  const closeBtn = isMine && ["open", "matched"].includes(item.status) &&
    h("button", { type: "button", className: "btn btn-danger", onclick: async (e) => {
      if (!confirm("Withdraw this report? Agents will stop matching it.")) return;
      await withBusy(e.currentTarget, async () => { await api(`/api/items/${id}/close`, { method: "POST" }); toast("Report withdrawn"); renderItem(id); });
    } }, "Withdraw report");

  setView(item.title,
    h("p", {}, h("a", { href: "#/dashboard" }, "← Back to dashboard")),
    h("div", { className: "compare" },
      h("div", { className: "card item-card" }, itemThumb(item)),
      h("div", { className: "card" },
        h("div", { className: "meta" },
          h("span", { className: `chip ${item.kind}` }, item.kind.toUpperCase()),
          h("span", { className: "chip status" }, label(item.status)),
          h("span", { className: "chip" }, label(item.category)),
          item.colors.map((c) => h("span", { className: "chip" }, c))),
        h("h1", {}, item.title),
        h("p", {}, item.description),
        item.ai_summary && h("p", { className: "muted" }, `🤖 AI: ${item.ai_summary}`),
        h("p", { className: "meta" }, `📍 ${item.location}${item.location_detail ? ` — ${item.location_detail}` : ""}`, ` · 🕒 ${fmtDate(item.occurred_at)}`),
        isMine && item.secret_details && h("p", { className: "callout warn" }, h("strong", {}, "🔒 Your private details: "), item.secret_details),
        closeBtn)),
    isMine && h("section", {},
      h("h2", {}, "AI matches"),
      item.matches.length ? h("div", { className: "cards" }, item.matches.map((m) =>
        h("a", { className: "card match-link", href: `#/match/${m.id}` },
          h("span", {}, h("strong", {}, m.counterpart.title), h("br"), h("span", { className: "muted" }, `${m.counterpart.location} · ${label(m.status)}`)),
          h("span", { className: scoreClass(m.score) }, pct(m.score)))))
        : h("div", { className: "card empty" }, "No match yet. You'll get a notification the moment one appears.")),
    isMine && h("section", {}, h("h2", {}, "Agent activity"), h("div", { className: "card" }, timeline(item.timeline || []))));
}

/* ---------- views: match detail + recovery workflow ---------- */
async function renderMatch(id) {
  const m = await api(`/api/matches/${id}`);
  const isOwner = m.viewer_role === "owner";
  const actions = h("section", { className: "card", "aria-labelledby": "h-next" }, h("h2", { id: "h-next" }, "Next step"));

  if (isOwner) {
    if (m.status === "suggested") {
      actions.append(
        h("p", {}, "Is this yours? Answer a few questions about details only the owner would know."),
        h("div", { className: "btn-row" },
          h("button", { type: "button", className: "btn btn-success", onclick: (e) => withBusy(e.currentTarget, async () => {
            await api(`/api/matches/${id}/claim`, { method: "POST" }); renderMatch(id); }) }, "Yes, this is mine — verify me"),
          h("button", { type: "button", className: "btn btn-ghost", onclick: (e) => withBusy(e.currentTarget, async () => {
            await api(`/api/matches/${id}/dismiss`, { method: "POST" }); toast("Thanks — we'll keep looking."); renderMatch(id); }) }, "Not mine")));
    } else if (m.status === "claimed") {
      actions.append(verificationForm(id, m.questions, m.attempts_left));
    } else if (m.status === "verified") {
      actions.append(h("div", { className: "callout success" },
        h("p", {}, h("strong", {}, "✅ Ownership verified."), ` Collect your item at ${m.pickup_point}.`),
        h("p", {}, "Your one-time pickup code is in your notifications. Share it only at hand-over.")));
    } else {
      actions.append(statusCallout(m.status));
    }
  } else if (m.status === "verified") {
    const input = h("input", { id: "f-code", name: "code", inputmode: "numeric", pattern: "\\d{6}", maxlength: 6, required: true, autocomplete: "off" });
    const form = h("form", {}, field("Owner's 6-digit pickup code", input, `Meet at ${m.pickup_point} and ask the owner for their code.`),
      h("button", { type: "submit", className: "btn btn-success" }, "Confirm hand-over"));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      withBusy(form.querySelector("button"), async () => {
        await api(`/api/matches/${id}/confirm-return`, { method: "POST", body: { code: input.value } });
        toast("🎉 Item returned. Thank you!"); renderMatch(id);
      });
    });
    actions.append(h("div", { className: "callout success" }, "The owner has been verified."), form);
  } else if (m.status === "suggested" || m.status === "claimed") {
    actions.append(h("p", {}, "Someone who reported a similar loss is being notified. They must answer questions based on your private details before any hand-over."));
  } else {
    actions.append(statusCallout(m.status));
  }

  setView("Match details",
    h("p", {}, h("a", { href: `#/item/${m.my_item.id}` }, "← Back to my report")),
    h("div", { className: "hero" },
      h("div", {}, h("h1", {}, "AI match ", h("span", { className: scoreClass(m.score) }, pct(m.score))),
        h("p", { className: "muted" }, isOwner ? "Your lost report vs. a found item" : "Your found item vs. a lost report")),
      h("span", { className: "chip status" }, label(m.status))),
    h("div", { className: "compare" },
      compareCard(isOwner ? "Your lost report" : "Your found report", m.my_item),
      compareCard(isOwner ? "Found item" : "Lost report", m.counterpart)),
    h("div", { className: "compare" },
      h("section", { className: "card", "aria-labelledby": "h-why" },
        h("h2", { id: "h-why" }, "Why the agents think so"),
        h("ul", { className: "bars" }, Object.entries(m.breakdown).map(([k, v]) =>
          h("li", {}, h("span", { id: `sig-${k}` }, SIGNAL_LABELS[k] || k),
            h("meter", { min: 0, max: 1, low: 0.4, high: 0.7, optimum: 1, value: v, "aria-labelledby": `sig-${k}` }),
            h("span", {}, pct(v))))),
        h("ul", { className: "reasons" }, m.reasons.map((r) => h("li", {}, r)))),
      actions),
    h("section", {}, h("h2", {}, "Agent activity"), h("div", { className: "card" }, timeline(m.timeline))));
}

function compareCard(title, item) {
  return h("article", { className: "card item-card" },
    h("h2", {}, title), itemThumb(item), h("h3", {}, item.title), h("p", {}, item.description),
    h("p", { className: "meta" }, `📍 ${item.location}`, ` · 🕒 ${fmtDate(item.occurred_at)}`),
    item.colors.length ? h("div", { className: "meta" }, item.colors.map((c) => h("span", { className: "chip" }, c))) : null);
}

function statusCallout(status) {
  const text = {
    returned: ["success", "🎉 Returned to its owner. Case closed."],
    rejected: ["danger", "Verification failed. Please visit the Lost & Found desk with proof of ownership."],
    dismissed: ["warn", "This suggestion was dismissed."],
  }[status] || ["warn", label(status)];
  return h("div", { className: `callout ${text[0]}` }, text[1]);
}

function verificationForm(id, questions, attemptsLeft) {
  const form = h("form", { novalidate: true },
    h("p", {}, "The finder recorded private details. Answer in your own words — exact wording isn't needed."),
    questions.map((q, i) => field(`${i + 1}. ${q}`, h("input", { id: `f-a${i}`, name: `a${i}`, required: true, maxlength: 500, autocomplete: "off" }))),
    h("p", { className: "muted" }, `${attemptsLeft} attempt(s) remaining.`),
    h("button", { type: "submit", className: "btn btn-success" }, "Submit answers"));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const answers = questions.map((_, i) => form.querySelector(`#f-a${i}`).value);
    withBusy(form.querySelector("button"), async () => {
      const res = await api(`/api/matches/${id}/answers`, { method: "POST", body: { answers } });
      if (res.passed) {
        await renderMatch(id);
        main.querySelector("#h-next").after(h("div", { className: "callout success", role: "alert" },
          h("p", {}, "Your one-time pickup code:"), h("p", { className: "code-box" }, res.pickup_code)));
        refreshUnread();
      } else {
        toast(res.attempts_left ? `Not quite — ${res.attempts_left} attempt(s) left.` : "Verification failed.", true);
        renderMatch(id);
      }
    });
  });
  return form;
}

/* ---------- views: notifications & admin ---------- */
async function renderNotifications() {
  const list = await api("/api/notifications");
  setView("Notifications",
    h("h1", {}, "Notifications"),
    h("div", { className: "card" }, list.length ? list.map((n) => h("div", { className: `notif${n.is_read ? "" : " unread"}` },
      h("span", { "aria-hidden": "true" }, { match: "🔗", verified: "✅", returned: "🎉", verification: "⚠️" }[n.kind] || "🔔"),
      h("div", {}, h("p", {}, n.message),
        h("p", { className: "meta" }, fmtDate(n.created_at), n.match_id ? h("a", { href: `#/match/${n.match_id}` }, " · View match") : null)))) :
      h("p", { className: "empty" }, "No notifications yet.")));
  if (list.some((n) => !n.is_read)) { await api("/api/notifications/read", { method: "POST" }); refreshUnread(); }
}

async function renderAdmin() {
  const data = await api("/api/admin/overview");
  const s = data.stats;
  setView("Agent console",
    h("h1", {}, "🤖 Agent console"),
    h("p", { className: "muted" }, `Live audit trail of every autonomous decision. AI vision/reasoning: ${state.meta.ai_enabled ? "Claude enabled" : "local models (offline mode)"}.`),
    h("div", { className: "stats" }, stat(s.lost, "Lost"), stat(s.found, "Found"), stat(s.matches, "Matches"),
      stat(s.returned, "Returned"), stat(s.agent_actions, "Agent actions")),
    h("div", { className: "card" }, timeline(data.events)));
}

/* ---------- router ---------- */
const routes = [
  [/^#\/dashboard$/, renderDashboard],
  [/^#\/report\/(lost|found)$/, (k) => renderReport(k)],
  [/^#\/browse$/, renderBrowse],
  [/^#\/item\/(\d+)$/, (id) => renderItem(id)],
  [/^#\/match\/(\d+)$/, (id) => renderMatch(id)],
  [/^#\/notifications$/, renderNotifications],
  [/^#\/admin$/, renderAdmin],
];

async function route() {
  if (!state.user) return renderAuth();
  highlightNav();
  const hash = location.hash || "#/dashboard";
  const hit = routes.find(([re]) => re.test(hash));
  if (!hit) { location.hash = "#/dashboard"; return; }
  try { await hit[1](...hash.match(hit[0]).slice(1)); }
  catch (err) { setView("Error", h("div", { className: "card callout danger" }, err.message)); }
  refreshUnread();
}

async function boot() {
  $("#logout-btn").addEventListener("click", async () => {
    await api("/api/auth/logout", { method: "POST" }).catch(() => {});
    state.user = null; renderAuthChrome();
  });
  window.addEventListener("hashchange", route);
  state.meta = await api("/api/meta");
  try { state.user = await api("/api/me"); } catch { state.user = null; }
  renderAuthChrome();
  if (state.user) route();
  setInterval(refreshUnread, 30000);
}

boot();
