"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const state = { me: null, csrf: null, draft: null, accounts: [], posts: [], integrations: null, imageUrl: null };
  const TZ = "Asia/Tashkent";

  // ---------- helpers ----------
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k === "style") node.setAttribute("style", v);
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else if (v !== null && v !== undefined && v !== false) node.setAttribute(k, v);
    }
    for (const c of children) if (c !== null && c !== undefined && c !== false) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
    return node;
  }
  function msg(kind, text, ...extra) { return el("div", { class: `msg ${kind}` }, text, ...extra); }
  function show(box, kind, text, ...extra) {
    const target = typeof box === "string" ? $(box) : box;
    target.replaceChildren(text ? msg(kind, text, ...extra) : "");
  }
  let toastTimer = null;
  function toast(kind, text) {
    show("toast", kind, text);
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => $("toast").replaceChildren(), 6000);
  }
  function empty(title, text, action) {
    return el("div", { class: "empty" }, el("b", { text: title }), text, action ? el("div", { style: "margin-top:14px" }, action) : null);
  }
  const fmtNum = (n) => (typeof n === "number" ? n.toLocaleString("uz-UZ") : "—");
  const fmtDate = (iso) => new Date(iso).toLocaleString("uz-UZ", { timeZone: TZ, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  const dayKey = (d) => new Intl.DateTimeFormat("en-CA", { timeZone: TZ }).format(d); // YYYY-MM-DD in Tashkent
  const isAdmin = () => state.me && state.me.role === "super_admin";

  const ERRORS = {
    PROVIDER_NOT_CONNECTED: "Xizmat ulanmagan",
    NOT_AUTHENTICATED: "Qayta kirish kerak",
    ACCESS_DENIED: "Ruxsat yo'q",
    CSRF_FAILED: "Sahifani yangilang (xavfsizlik tokeni eskirgan)",
    RATE_LIMITED: "Juda ko'p so'rov — bir daqiqadan keyin urinib ko'ring",
    LLM_INVALID_OUTPUT: "AI noto'g'ri formatda javob berdi — qayta urinib ko'ring",
    LLM_TEMPORARY_ERROR: "AI xizmati vaqtincha band — keyinroq urinib ko'ring",
    META_TOKEN_INVALID: "Instagram tokeni yaroqsiz — akkauntni qayta ulang",
    META_PERMISSION_ERROR: "Instagram ruxsatlari yetarli emas",
    STORAGE_UPLOAD_FAILED: "Rasmni saqlab bo'lmadi — rasm saqlash (R2/S3) sozlamalarini tekshiring",
  };
  async function api(path, opts = {}) {
    const headers = Object.assign({}, opts.headers || {});
    const method = (opts.method || "GET").toUpperCase();
    if (method !== "GET" && state.csrf) headers["X-CSRF-Token"] = state.csrf;
    let body = opts.body;
    if (body && !(body instanceof FormData)) { headers["Content-Type"] = "application/json"; body = JSON.stringify(body); }
    const res = await fetch(path, { method, headers, body, credentials: "same-origin" });
    if (res.status === 204) return null;
    let data = null;
    try { data = await res.json(); } catch (_) { /* non-JSON */ }
    if (!res.ok) {
      const e = (data && data.error) || {};
      let text = (ERRORS[e.code] ? ERRORS[e.code] + ": " : "") + (e.message || `Xatolik (HTTP ${res.status})`);
      if (e.details && Array.isArray(e.details.errors)) text += "\n" + e.details.errors.map((x) => `• ${(x.loc || []).slice(1).join(".")}: ${x.msg}`).join("\n");
      const err = new Error(text); err.status = res.status; err.code = e.code; throw err;
    }
    return data;
  }
  async function busy(btn, label, fn) {
    const old = btn.textContent; btn.disabled = true; btn.textContent = label;
    try { return await fn(); } finally { btn.disabled = false; btn.textContent = old; }
  }

  // ---------- theme ----------
  const savedTheme = (() => { try { return localStorage.getItem("theme"); } catch (_) { return null; } })();
  if (savedTheme) document.documentElement.dataset.theme = savedTheme;
  $("themeBtn").addEventListener("click", () => {
    const cur = document.documentElement.dataset.theme || "light";
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch (_) { /* storage unavailable */ }
  });

  // ---------- views ----------
  const VIEWS = {
    overview: ["Boshqaruv", "Instagram akkaunt va agentning joriy holati."],
    agent: ["Agent", "Agent 29 ta hookni baholaydi, post yozadi va sifatini tekshiradi. Joylash faqat sizning tasdig'ingiz bilan."],
    posts: ["Postlar", "Rejadagi postlar va joylash tarixi. Rejadagi post o'z vaqtida server tomonidan avtomatik joylanadi."],
    accounts: ["Instagram akkauntlar", "Statistika to'g'ridan-to'g'ri Instagram API'dan olinadi."],
    keys: ["API kalitlar", "AI, Meta va rasm saqlash xizmatlari uchun kalitlar."],
  };
  const loaders = {};
  function openView(name) {
    if (!VIEWS[name] || (name === "keys" && !isAdmin())) name = "overview";
    document.querySelectorAll("#nav button").forEach((b) => b.classList.toggle("active", b.dataset.view === name));
    document.querySelectorAll(".view").forEach((s) => s.classList.toggle("hidden", s.id !== "view-" + name));
    $("pageTitle").textContent = VIEWS[name][0];
    $("pageSub").textContent = VIEWS[name][1];
    history.replaceState(null, "", location.pathname + "?view=" + name);
    (loaders[name] || (() => {}))();
  }
  document.querySelectorAll("#nav button").forEach((b) => b.addEventListener("click", () => openView(b.dataset.view)));
  document.addEventListener("click", (ev) => {
    const g = ev.target.closest("[data-goto]");
    if (g) { ev.preventDefault(); openView(g.dataset.goto); }
  });

  // ---------- shared data ----------
  async function loadIntegrations() {
    const data = await api("/api/v1/settings/integrations");
    state.integrations = data;
    const box = $("agentState");
    const on = !!data.active_llm;
    box.className = "agent-state " + (on ? "on" : "off");
    const llm = data.items.find((i) => i.key === data.active_llm);
    box.replaceChildren(el("span", { class: "dot" }), el("span", { text: on ? `Agent tayyor · ${llm ? llm.name : data.active_llm}` : "AI kaliti kiritilmagan" }));
    return data;
  }
  async function loadAccounts() {
    state.accounts = await api("/api/v1/instagram/accounts");
    const sel = $("pubAccount");
    const keep = sel.value;
    sel.replaceChildren(...(state.accounts.length
      ? state.accounts.map((a) => el("option", { value: a.id, text: "@" + a.username + (a.status !== "connected" ? ` (${a.status})` : "") }))
      : [el("option", { value: "", text: "Avval Instagram akkaunt ulang" })]));
    if (keep && state.accounts.some((a) => a.id === keep)) sel.value = keep;
    const first = state.accounts[0];
    $("wsName").textContent = first ? "@" + first.username : "Xasan AI";
    $("wsSub").textContent = first ? (state.accounts.length > 1 ? `+${state.accounts.length - 1} ta akkaunt` : "Instagram ulangan") : "Instagram ulanmagan";
    const wsAv = $("wsAvatar");
    wsAv.textContent = first && first.profile_picture_url ? "" : (first ? first.username[0].toUpperCase() : "X");
    wsAv.style.backgroundImage = first && first.profile_picture_url ? `url("${encodeURI(first.profile_picture_url)}")` : "";
    updatePreview();
    return state.accounts;
  }
  async function loadPosts() {
    state.posts = await api("/api/v1/instagram/posts?limit=200");
    $("navCountPosts").textContent = state.posts.length ? String(state.posts.length) : "";
    return state.posts;
  }
  const STATUS = {
    published: ["live", "Joylandi"], failed: ["bad", "Xato"], publishing: ["warn", "Joylanmoqda"],
    scheduled: ["warn", "Rejada"], draft: ["warn", "Qoralama"], cancelled: ["bad", "Bekor qilindi"],
    container_created: ["warn", "Joylanmoqda"], manual_action_required: ["bad", "Tekshirish kerak"],
  };
  const statusPill = (s) => { const [k, t] = STATUS[s] || ["warn", s]; return el("span", { class: "status " + k }, el("span", { class: "dot" }), t); };

  // ---------- overview ----------
  function kpi(label, value, hint, cls = "") {
    return el("div", { class: "stat " + cls }, el("div", { class: "l", text: label }), el("div", { class: "v", text: value }), el("div", { class: "h", text: hint || "" }));
  }
  loaders.overview = async () => {
    const [integ, accs, posts] = await Promise.allSettled([loadIntegrations(), loadAccounts(), loadPosts()]);
    const postsOk = posts.status === "fulfilled";
    const published = state.posts.filter((p) => p.status === "published").length;
    const failed = state.posts.filter((p) => p.status === "failed").length;
    const services = integ.status === "fulfilled" ? integ.value.items.filter((i) => i.connected).length : null;
    const total = integ.status === "fulfilled" ? integ.value.items.length : null;
    const hasAcc = accs.status === "fulfilled" && state.accounts.length > 0;
    const accCard = kpi("Obunachilar", hasAcc ? "…" : "—",
      hasAcc ? "@" + state.accounts[0].username : "Akkaunt ulanmagan");
    $("kpis").replaceChildren(
      accCard,
      kpi("Joylangan", postsOk ? fmtNum(published) : "—", "Agent orqali, jami"),
      kpi("Xato bilan tugagan", postsOk ? fmtNum(failed) : "—", failed ? "Sababi Postlar bo'limida" : "Xato yo'q"),
      kpi("Ulangan xizmatlar", services === null ? "—" : `${services} / ${total}`, "AI, Meta, rasm saqlash"));
    if (hasAcc) {
      const a = state.accounts[0];
      api(`/api/v1/instagram/accounts/${a.id}/info`).then((i) => {
        accCard.querySelector(".v").textContent = fmtNum(i.followers_count);
        accCard.querySelector(".h").textContent = `@${a.username} · Instagram'da ${fmtNum(i.media_count)} ta post`;
      }).catch((e) => { accCard.querySelector(".h").textContent = "Statistika olinmadi: " + e.message; });
    }
    renderChart(postsOk);
    renderIntegrations(integ);
    renderActivity(posts);
  };
  function renderChart(ok) {
    const box = $("chart");
    if (!ok) { box.replaceChildren(empty("Ma'lumot olinmadi", "Postlar ro'yxatini yuklab bo'lmadi.")); return; }
    const days = [];
    const now = Date.now();
    for (let i = 13; i >= 0; i--) days.push(dayKey(new Date(now - i * 86400000)));
    const counts = Object.fromEntries(days.map((d) => [d, 0]));
    for (const p of state.posts) if (p.status === "published") { const k = dayKey(new Date(p.created_at)); if (k in counts) counts[k]++; }
    const max = Math.max(...Object.values(counts));
    if (max === 0) {
      box.replaceChildren(empty("So'nggi 14 kunda post joylanmagan", "Agent post joylagach, grafik shu yerda paydo bo'ladi.",
        el("button", { class: "btn", type: "button", "data-goto": "agent", text: "Agentni ochish" })));
      return;
    }
    const top = Math.max(2, Math.ceil(max / 2) * 2); // even axis max so the midline is a whole number
    const ticks = [0, top / 2, top];
    const y = el("div", { class: "y" }, ...ticks.map((t) => el("span", { style: `bottom:${(t / top) * 100}%`, text: t })));
    const plot = el("div", { class: "plot" },
      ...ticks.slice(1).map((t) => el("div", { class: "grid", style: `bottom:${(t / top) * 100}%` })),
      ...days.map((d) => {
        const n = counts[d];
        return el("div", { class: "bar", title: `${d}: ${n} ta post` },
          n ? el("i", { style: `height:${(n / top) * 100}%` }) : null,
          el("span", { text: d.slice(8) }));
      }));
    box.replaceChildren(y, plot);
  }
  function renderIntegrations(res) {
    const box = $("integrations");
    if (res.status !== "fulfilled") { box.replaceChildren(el("li", {}, msg("error", res.reason.message))); return; }
    const data = res.value;
    box.replaceChildren(...data.items.map((i) => el("li", {},
      el("span", { class: "dot " + (i.connected ? "ok" : "no") }),
      el("span", { class: "name", text: i.name }),
      i.key === data.active_llm ? el("span", { class: "tag", text: "faol" }) : null,
      el("span", { class: "det", text: i.detail || (i.connected ? "Ulangan" : "Ulanmagan") }))));
  }
  function renderActivity(res) {
    const box = $("activity");
    if (res.status !== "fulfilled") { box.replaceChildren(msg("error", res.reason.message)); return; }
    if (!state.posts.length) { box.replaceChildren(empty("Hali faoliyat yo'q", "Agent bajargan ishlar shu yerda ko'rinadi.")); return; }
    box.replaceChildren(postsTable(state.posts.slice(0, 6)));
  }
  function postsTable(rows) {
    return el("table", {},
      el("thead", {}, el("tr", {}, el("th", { text: "Sana" }), el("th", { text: "Akkaunt" }), el("th", { text: "Caption" }), el("th", { text: "Holat" }), el("th", { text: "" }))),
      el("tbody", {}, ...rows.map((p) => el("tr", {},
        el("td", { class: "nowrap mono", text: fmtDate(p.created_at) }),
        el("td", { class: "nowrap", text: "@" + p.username }),
        el("td", { class: "cap" }, p.caption, p.error ? el("div", { class: "err", text: p.error }) : null),
        el("td", { class: "nowrap" }, statusPill(p.status)),
        el("td", { class: "nowrap" }, p.permalink ? el("a", { href: p.permalink, target: "_blank", rel: "noopener noreferrer", text: "Ochish" }) : null)))));
  }

  // ---------- posts ----------
  function schedTable(rows) {
    return el("table", {},
      el("thead", {}, el("tr", {}, el("th", { text: "Vaqt" }), el("th", { text: "Akkaunt" }), el("th", { text: "Caption" }), el("th", { text: "Holat" }), el("th", { text: "" }))),
      el("tbody", {}, ...rows.map((p) => el("tr", {},
        el("td", { class: "nowrap mono", text: fmtDate(p.scheduled_at) }),
        el("td", { class: "nowrap", text: "@" + p.username }),
        el("td", { class: "cap" }, p.caption,
          p.error ? el("div", { class: "err", text: p.error + (p.next_attempt_at ? ` — qayta urinish: ${fmtDate(p.next_attempt_at)}` : "") }) : null),
        el("td", { class: "nowrap" }, statusPill(p.status)),
        el("td", { class: "nowrap" }, p.status === "scheduled"
          ? el("button", { class: "btn sm danger", type: "button", onclick: (ev) => cancelScheduled(p, ev.target) }, "Bekor qilish") : null)))));
  }
  async function cancelScheduled(p, btn) {
    if (!confirm(`${fmtDate(p.scheduled_at)} dagi rejadagi post bekor qilinsinmi?`)) return;
    await busy(btn, "…", async () => {
      try { await api(`/api/v1/instagram/scheduled/${p.id}/cancel`, { method: "POST" }); toast("success", "Rejadagi post bekor qilindi"); loaders.posts(); }
      catch (e) { toast("error", e.message); }
    });
  }
  loaders.posts = async () => {
    const box = $("postsTable");
    api("/api/v1/instagram/scheduled").then((d) => {
      $("schedState").textContent = d.scheduler_enabled ? "Avtomatik joylash yoqilgan" : "Avtomatik joylash o'chirilgan (SCHEDULER_ENABLED=false)";
      $("schedTable").replaceChildren(d.items.length ? schedTable(d.items)
        : empty("Rejada post yo'q", "Agent sahifasida «Rejalashtirish»ni tanlab, postni kerakli vaqtga qo'ying."));
    }).catch((e) => show("schedTable", "error", e.message));
    try {
      await loadPosts();
      const history = state.posts.filter((p) => !["scheduled", "publishing", "container_created", "manual_action_required"].includes(p.status));
      box.replaceChildren(history.length ? postsTable(history)
        : empty("Hali post yo'q", "Agentga topshiriq bering va natijani Instagram'ga joylang.",
          el("button", { class: "btn", type: "button", "data-goto": "agent", text: "Agentni ochish" })));
    } catch (e) { show(box, "error", e.message); }
  };

  // ---------- accounts ----------
  loaders.accounts = async () => {
    const box = $("accountCards");
    try { await loadAccounts(); } catch (e) { show(box, "error", e.message); return; }
    if (!state.accounts.length) {
      box.replaceChildren(empty("Akkaunt ulanmagan", "«Akkaunt ulash» tugmasi orqali Meta'da ruxsat bering yoki pastda token bilan ulang."));
      return;
    }
    box.replaceChildren(...state.accounts.map((a) => {
      const followers = el("div", { class: "num" }, "…", el("small", { text: "obunachi" }));
      const media = el("div", { class: "num" }, "…", el("small", { text: "post" }));
      const av = el("span", { class: "ig-av" });
      if (a.profile_picture_url) av.style.backgroundImage = `url("${encodeURI(a.profile_picture_url)}")`;
      const ok = a.status === "connected";
      const row = el("div", { class: "acc-row" }, av,
        el("div", { class: "who" }, el("b", { text: "@" + a.username }),
          el("span", {}, el("span", { class: "status " + (ok ? "ok" : "warn") }, el("span", { class: "dot" }), ok ? "Ulangan" : a.status), a.name ? " · " + a.name : "")),
        followers, media,
        el("div", { class: "acts" },
          el("button", { class: "btn sm", type: "button", onclick: () => { openView("agent"); $("pubAccount").value = a.id; updatePreview(); } }, "Post tayyorlash"),
          isAdmin() ? el("button", { class: "btn sm danger", type: "button", onclick: () => disconnect(a) }, "Uzish") : null));
      api(`/api/v1/instagram/accounts/${a.id}/info`).then((i) => {
        followers.firstChild.textContent = fmtNum(i.followers_count); media.firstChild.textContent = fmtNum(i.media_count);
      }).catch((e) => { followers.firstChild.textContent = "—"; media.firstChild.textContent = "—"; row.append(el("div", { class: "err", text: "Statistika olinmadi: " + e.message })); });
      return row;
    }));
  };
  async function disconnect(a) {
    if (!confirm(`@${a.username} akkauntini uzasizmi? Saqlangan token o'chiriladi.`)) return;
    try { await api(`/api/v1/instagram/accounts/${a.id}`, { method: "DELETE" }); toast("success", `@${a.username} uzildi`); loaders.accounts(); }
    catch (e) { show("accMsg", "error", e.message); }
  }
  $("tokenBtn").addEventListener("click", (ev) => busy(ev.target, "Ulanmoqda…", async () => {
    const token = $("tokenIn").value.trim();
    if (!token) return show("accMsg", "error", "Tokenni kiriting");
    try {
      const accs = await api("/api/v1/instagram/accounts/token", { method: "POST", body: { access_token: token } });
      $("tokenIn").value = "";
      show("accMsg", "success", "Ulandi: " + accs.map((a) => "@" + a.username).join(", "));
      loaders.accounts();
    } catch (e) { show("accMsg", "error", e.message); }
  }));

  // ---------- agent ----------
  loaders.agent = async () => {
    try { await Promise.all([loadAccounts(), loadIntegrations()]); }
    catch (e) { show("pubMsg", "error", e.message); }
  };
  function updateCounts() {
    const c = $("caption").value;
    $("capCount").textContent = c.length;
    $("tagCount").textContent = (c.match(/#[\p{L}\p{N}_]+/gu) || []).length;
    $("pvCap").textContent = c || "Caption shu yerda ko'rinadi.";
  }
  function updatePreview() {
    const a = state.accounts.find((x) => x.id === $("pubAccount").value) || state.accounts[0];
    $("pvUser").textContent = a ? a.username : "akkaunt";
    $("pvAvatar").style.backgroundImage = a && a.profile_picture_url ? `url("${encodeURI(a.profile_picture_url)}")` : "";
  }
  $("pubAccount").addEventListener("change", updatePreview);
  const whenMode = () => document.querySelector('input[name="when"]:checked').value;
  function localInput(date) { // "YYYY-MM-DDTHH:MM" in Tashkent time for <input type=datetime-local>
    const p = Object.fromEntries(new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23" })
      .formatToParts(date).map((x) => [x.type, x.value]));
    return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}`;
  }
  document.querySelectorAll('input[name="when"]').forEach((r) => r.addEventListener("change", () => {
    const later = whenMode() === "later";
    $("whenAtWrap").classList.toggle("hidden", !later);
    $("pubBtn").textContent = later ? "Rejaga qo'shish" : "Instagram'ga joylash";
    if (later && !$("whenAt").value) {
      const d = new Date(Date.now() + 3600000); d.setMinutes(0, 0, 0);
      $("whenAt").value = localInput(d);
    }
    $("whenAt").min = localInput(new Date(Date.now() + 120000));
  }));
  $("caption").addEventListener("input", updateCounts);
  $("image").addEventListener("change", () => {
    const f = $("image").files[0];
    if (state.imageUrl) URL.revokeObjectURL(state.imageUrl);
    state.imageUrl = f ? URL.createObjectURL(f) : null;
    const box = $("pvImg");
    box.style.backgroundImage = state.imageUrl ? `url("${state.imageUrl}")` : "";
    box.replaceChildren(state.imageUrl ? "" : el("span", { text: "Rasm tanlang" }));
    setStep("image", f ? "done" : "wait", f ? "Rasm tanlandi" : "Rasm kutilmoqda", f ? `${f.name} · ${(f.size / 1048576).toFixed(1)} MB` : "Instagram post uchun rasm tanlang");
  });

  // Timeline: each step reflects something that actually happened (no simulated progress).
  const hhmmss = (d = new Date()) => d.toLocaleTimeString("uz-UZ", { timeZone: TZ, hour12: false });
  function step(id, cls, title, detail, ...extra) {
    const at = extra.length && extra[0] instanceof Date ? extra.shift() : new Date();
    return el("li", { class: cls, "data-step": id },
      el("span", { class: "t", text: hhmmss(at) }), el("span", { class: "ic" }),
      el("div", {}, el("b", { text: title }), detail ? el("div", { class: "detail", text: detail }) : null, ...extra));
  }
  function setStep(id, cls, title, detail) {
    const old = document.querySelector(`#timeline [data-step="${id}"]`);
    if (old) old.replaceWith(step(id, cls, title, detail));
  }
  // Command bar: grows with content; Enter runs, Shift+Enter adds a new line.
  const topicEl = $("topic");
  const grow = () => { topicEl.style.height = "auto"; topicEl.style.height = Math.min(topicEl.scrollHeight, 160) + "px"; };
  topicEl.addEventListener("input", grow);
  topicEl.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("taskForm").requestSubmit(); }
  });
  let tick = null;
  $("taskForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    const btn = $("genBtn");
    if (btn.disabled) return;
    const topic = $("topic").value.trim();
    if (topic.length < 3) { toast("error", "Topshiriqni yozing (kamida 3 belgi)"); return; }
    const brief = {
      topic, language: $("lang").value,
      audience: $("audience").value.trim() || null, goal: $("goal").value.trim() || null,
      facts: $("facts").value.split("\n").map((s) => s.trim()).filter(Boolean).slice(0, 20),
      cta_hint: $("ctaHint").value.trim() || null,
      banned_topics: $("banned").value.split(",").map((s) => s.trim()).filter(Boolean),
    };
    const started = Date.now();
    state.startedAt = new Date(started);
    const tl = $("timeline");
    tl.replaceChildren(
      step("brief", "done", "Topshiriq qabul qilindi", `${brief.facts.length} ta fakt · ${brief.banned_topics.length} ta taqiqlangan mavzu · til: ${brief.language}`),
      step("ai", "run", "AI ishlamoqda", "29 ta hook baholanmoqda, eng yaxshisi bilan post yozilmoqda. Odatda 30–90 soniya."));
    $("runMeta").textContent = "0 s";
    clearInterval(tick);
    tick = setInterval(() => { $("runMeta").textContent = Math.round((Date.now() - started) / 1000) + " s"; }, 1000);
    busy(btn, "Agent ishlamoqda…", async () => {
      try {
        const r = await api("/api/v1/content/preview", { method: "POST", body: brief });
        clearInterval(tick);
        state.draft = r;
        renderRun(r, started);
      } catch (e) {
        clearInterval(tick);
        $("runMeta").textContent = `${((Date.now() - started) / 1000).toFixed(1)} s`;
        setStep("ai", "fail", "Agent to'xtadi", e.message);
        if (e.code === "PROVIDER_NOT_CONNECTED" && isAdmin()) {
          tl.append(step("fix", "wait", "AI kalitini kiriting", null, el("button", { class: "btn link", type: "button", "data-goto": "keys", text: "Kalitlar sahifasini ochish" })));
        }
      }
    });
  });
  function renderRun(r, started) {
    const secs = ((Date.now() - started) / 1000).toFixed(1);
    const hooks = el("div", { class: "hooks" }, ...r.top_hooks.map((h) =>
      el("div", { class: "hook" + (h.hook_key === r.selected_hook_key ? " sel" : "") },
        el("div", { class: "row" }, el("span", { text: `${h.rank}. ${h.name}` }), el("span", { class: "mono", text: `${h.score}/100` })),
        el("div", { class: "meter" }, el("i", { style: `width:${Math.max(0, Math.min(100, Number(h.score) || 0))}%` })),
        el("p", { text: h.hook_text }),
        h.rationale ? el("p", { class: "muted", text: h.rationale }) : null)));
    const sel = r.top_hooks.find((h) => h.hook_key === r.selected_hook_key);
    const caption = r.draft.caption + (r.draft.hashtags.length ? "\n\n" + r.draft.hashtags.join(" ") : "");
    const issues = r.qc_issues.map((i) => `${i.severity === "error" ? "Xato" : "Ogohlantirish"}: ${i.message}`).join("\n");
    const errCount = r.qc_issues.filter((i) => i.severity === "error").length;
    const file = $("image").files[0];
    $("timeline").replaceChildren(
      step("brief", "done", "Topshiriq qabul qilindi", `Mavzu: ${r.brief.topic}`, state.startedAt),
      step("hooks", "done", "29 ta hook baholandi", `Eng yuqori 3 tasi. Tanlangan: ${sel ? sel.name : r.selected_hook_key}`, hooks),
      step("write", "done", "Post yozildi", `${caption.length} belgi · ${r.draft.hashtags.length} hashtag` + (r.draft.image_prompt ? `\nRasm g'oyasi: ${r.draft.image_prompt}` : "")),
      step("qc", r.qc_passed ? "done" : "fail", r.qc_passed ? "Sifat tekshiruvidan o'tdi" : `Sifat tekshiruvida ${errCount} ta xato`,
        issues || "Tasdiqlanmagan raqamlar, taqiqlangan mavzular va Instagram limitlari tekshirildi"),
      step("image", file ? "done" : "wait", file ? "Rasm tanlandi" : "Rasm kutilmoqda", file ? file.name : "Nashr panelida rasm tanlang"),
      step("publish", "wait", "Sizning tasdig'ingiz kutilmoqda", "Agent postni sizning tasdig'ingizsiz joylamaydi. Captionni ko'rib chiqing va «Instagram'ga joylash»ni bosing."));
    $("runMeta").textContent = `${secs} s · ${r.provider} / ${r.model} · ${r.input_tokens + r.output_tokens} token`;
    $("caption").value = caption;
    $("altText").value = r.draft.alt_text || "";
    updateCounts();
    toast(r.qc_passed ? "success" : "error", r.qc_passed ? "Post tayyor — ko'rib chiqing va joylang" : "Post tayyor, lekin sifat tekshiruvida xatolar bor — captionni tahrirlang");
  }
  $("pubBtn").addEventListener("click", (ev) => {
    const account = $("pubAccount").value;
    const caption = $("caption").value.trim();
    const file = $("image").files[0];
    if (!account) return show("pubMsg", "error", "Instagram akkaunt tanlang (avval Instagram sahifasidan ulang)");
    if (!caption) return show("pubMsg", "error", "Caption bo'sh");
    if (!file) return show("pubMsg", "error", "Rasm tanlang");
    if (state.draft && !state.draft.qc_passed && !confirm("Sifat tekshiruvida xatolar bor edi. Baribir joylaysizmi?")) return;
    const accName = $("pubAccount").selectedOptions[0].textContent;
    const later = whenMode() === "later";
    const at = $("whenAt").value;
    if (later && !at) return show("pubMsg", "error", "Sana va vaqtni tanlang");
    const atText = later ? at.replace("T", " ") : "";
    if (!confirm(later
      ? `${accName} uchun post ${atText} (Toshkent vaqti) ga rejalashtirilsinmi? O'sha vaqtda server uni avtomatik joylaydi.`
      : `${accName} akkauntiga hozir joylansinmi? Bu haqiqiy Instagram post bo'ladi.`)) return;
    const fd = new FormData();
    fd.append("image", file); fd.append("caption", caption);
    if ($("altText").value.trim()) fd.append("alt_text", $("altText").value.trim());
    fd.append("ai_generated_media", $("aiMedia").checked ? "true" : "false");
    if ($("topic").value.trim()) fd.append("topic", $("topic").value.trim());
    if (later) {
      fd.append("scheduled_at", at);
      busy(ev.target, "Saqlanmoqda…", async () => {
        try {
          const r = await api(`/api/v1/instagram/accounts/${account}/schedule`, { method: "POST", body: fd });
          setStep("publish", "done", "Rejaga qo'shildi", `${fmtDate(r.scheduled_at)} da avtomatik joylanadi`);
          show("pubMsg", "success", `Rejaga qo'shildi: ${fmtDate(r.scheduled_at)}. Postlar bo'limida kuzatishingiz yoki bekor qilishingiz mumkin.`);
          toast("success", "Rejaga qo'shildi");
        } catch (e) { show("pubMsg", "error", e.message); }
      });
      return;
    }
    setStep("publish", "run", "Joylanmoqda", "Rasm yuklanmoqda → Instagram qayta ishlamoqda → nashr");
    busy(ev.target, "Joylanmoqda…", async () => {
      show("pubMsg", "info", "Rasm yuklanmoqda, Instagram uni qayta ishlamoqda. Bu 1 daqiqagacha cho'zilishi mumkin.");
      try {
        const r = await api(`/api/v1/instagram/accounts/${account}/publish`, { method: "POST", body: fd });
        setStep("publish", "done", "Instagram'ga joylandi", r.cropped ? "Rasm Instagram nisbatiga moslab kesildi" : `Media ID: ${r.ig_media_id}`);
        show("pubMsg", "success", "Instagram'ga joylandi. ",
          r.permalink ? el("a", { href: r.permalink, target: "_blank", rel: "noopener noreferrer", text: "Postni ochish" }) : `Media ID: ${r.ig_media_id}`);
        toast("success", "Instagram'ga joylandi");
      } catch (e) {
        setStep("publish", "fail", "Joylanmadi", e.message);
        show("pubMsg", "error", e.message);
      }
    });
  });

  // ---------- keys ----------
  const GROUPS = { ai: "AI — kamida bittasini to'ldiring", meta: "Meta / Instagram", storage: "Rasm saqlash (ixtiyoriy) — bo'sh qolsa, rasmlar serverning o'zida saqlanadi" };
  loaders.keys = async () => {
    try {
      const data = await api("/api/v1/settings/keys");
      $("redirectUri").textContent = data.meta_redirect_uri;
      const form = $("keysForm"); form.replaceChildren();
      for (const [g, title] of Object.entries(GROUPS)) {
        form.append(el("h3", { text: title }));
        for (const f of data.fields.filter((x) => x.group === g)) {
          const status = el("span", { class: "state " + (f.is_set ? "ok" : "no"), text: f.is_set ? (f.source === "site" ? "saqlangan" : "server env") : "kiritilmagan" });
          let input;
          if (f.choices) {
            input = el("select", { "data-key": f.key, id: "k-" + f.key }, ...f.choices.map((c) => el("option", { value: c, text: c, selected: (f.value || "auto") === c ? "selected" : null })));
          } else {
            input = el("input", { "data-key": f.key, id: "k-" + f.key, type: f.secret ? "password" : "text", autocomplete: "off",
              placeholder: f.secret ? (f.is_set ? "O'rnatilgan — yangilash uchun yangisini kiriting" : "Kiriting") : (f.help || "") });
            if (!f.secret && f.value) input.value = f.value;
            input.dataset.original = f.secret ? "" : (f.value || "");
          }
          const clear = f.source === "site" ? el("button", { class: "btn link", type: "button", style: "font-size:12px", onclick: () => saveKeys({ [f.key]: null }) }, "O'chirish") : null;
          form.append(el("div", {},
            el("label", { for: "k-" + f.key }, el("span", { class: "key-head" }, el("span", { text: f.label }), el("span", { class: "state" }, status, clear))),
            input,
            f.help ? el("div", { class: "help", text: f.help }) : null));
        }
      }
    } catch (e) { show("keysMsg", "error", e.message); }
  };
  async function saveKeys(values) {
    try {
      await api("/api/v1/settings/keys", { method: "PUT", body: { values } });
      show("keysMsg", "success", "Saqlandi");
      loaders.keys(); loadIntegrations().catch(() => {});
    } catch (e) { show("keysMsg", "error", e.message); }
  }
  $("saveKeysBtn").addEventListener("click", (ev) => busy(ev.target, "Saqlanmoqda…", async () => {
    const values = {};
    document.querySelectorAll("#keysForm [data-key]").forEach((i) => {
      const v = i.value.trim();
      if (i.tagName === "SELECT") values[i.dataset.key] = v;
      else if (v && v !== i.dataset.original) values[i.dataset.key] = v;
    });
    await saveKeys(values);
  }));

  // ---------- boot ----------
  $("logoutBtn").addEventListener("click", async () => {
    try { await api("/api/v1/auth/logout", { method: "POST" }); } finally { location.href = "/"; }
  });
  (async () => {
    const params = new URLSearchParams(location.search);
    const errorMap = {
      access_denied: "Bu Google hisobiga ruxsat berilmagan. Faqat administrator yoki taklif qilingan hisoblar kira oladi.",
      google_oauth_failed: "Google orqali kirish bajarilmadi. Qayta urinib ko'ring.",
      instagram_denied: "Instagram ulanishi bekor qilindi.",
      state_expired: "Ulanish sessiyasi eskirdi. Qayta urinib ko'ring.",
      meta_not_configured: "Avval Kalitlar sahifasida Meta sozlamalarini kiriting.",
    };
    const err = params.get("error");
    try {
      const me = await api("/api/v1/auth/me");
      state.me = me.user; state.csrf = me.csrf_token;
    } catch (_) {
      $("login").classList.remove("hidden");
      if (err) show("loginMsg", "error", errorMap[err] || "Xatolik: " + err);
      return;
    }
    $("app").classList.remove("hidden");
    $("whoName").textContent = state.me.name || state.me.email;
    $("whoRole").textContent = state.me.role;
    if (!isAdmin()) document.querySelectorAll("[data-admin]").forEach((b) => b.classList.add("hidden"));
    if (err) toast("error", errorMap[err] || "Xatolik: " + err);
    if (params.get("connected")) toast("success", `${params.get("connected")} ta Instagram akkaunt ulandi`);
    openView(params.get("view") || (params.get("connected") ? "accounts" : "overview"));
  })();
})();
