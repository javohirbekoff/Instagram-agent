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
  document.documentElement.dataset.theme = savedTheme || "dark";
  $("themeBtn").addEventListener("click", () => {
    const cur = document.documentElement.dataset.theme || "dark";
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch (_) { /* storage unavailable */ }
  });

  // ---------- views ----------
  const VIEWS = {
    overview: ["Boshqaruv", "Instagram akkaunt va agentning joriy holati."],
    autopilot: ["Avtopilot", "Agent o'zi mavzu tanlaydi, post, Reels va Story yaratadi, sifatini tekshiradi, joylaydi va natijalarni tahlil qiladi."],
    replies: ["Javoblar", "Agent izohlar va Direct xabarlarga o'zi javob beradi. Bilmagan savollarini sizga qoldiradi."],
    agent: ["Agent", "Qo'lda post tayyorlash: agent 29 ta hookni baholaydi, post yozadi va sifatini tekshiradi."],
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
    $("pageH1").textContent = VIEWS[name][0];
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
  const NS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs = {}, ...kids) {
    const n = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    for (const c of kids) n.append(c instanceof Node ? c : document.createTextNode(String(c)));
    return n;
  }
  const ICONS = {
    check: "M20 6 9 17l-5-5", x: "M18 6 6 18M6 6l12 12", clock: "M12 7v5l3 2M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0",
    key: "M15 7a4 4 0 1 1-3.9 4.9L4 19v2h3v-2h2v-2h2l1.1-1.1A4 4 0 0 1 15 7z", link: "M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1",
    spark: "M12 3v4M12 17v4M3 12h4M17 12h4M6 6l2.5 2.5M15.5 15.5 18 18M6 18l2.5-2.5M15.5 8.5 18 6", ban: "M5 5l14 14M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0", alert: "M12 8v5M12 16.5v.5M10.3 3.9 2.4 18a2 2 0 0 0 1.7 3h15.8a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
  };
  const icon = (name) => svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("path", { d: ICONS[name] }));
  const FEED = {
    published: ["ok", "check"], publish_failed: ["bad", "x"], publish_interrupted: ["bad", "alert"],
    publish_retry_scheduled: ["warn", "clock"], post_scheduled: ["", "clock"], post_cancelled: ["", "ban"],
    token_refreshed: ["ok", "key"], token_refresh_failed: ["bad", "key"], instagram_connected: ["ok", "link"],
    draft_generated: ["agent", "spark"],
    autopilot_created: ["agent", "spark"], autopilot_failed: ["warn", "alert"], autopilot_stopped: ["bad", "alert"],
    autopilot_resumed: ["ok", "check"], autopilot_needs_niche: ["warn", "alert"], autopilot_reels_unavailable: ["warn", "alert"],
    insights_permission_missing: ["warn", "key"],
    replies_sent: ["agent", "check"], replies_permission_missing: ["warn", "key"],
    command_done: ["agent", "spark"], plan_task_missed: ["warn", "alert"], plan_task_failed: ["bad", "alert"],
  };
  const WHO = { agent: "Agent", system: "Avtomatik", user: "Siz" };
  function ago(iso) {
    const s = Math.round((Date.now() - new Date(iso).getTime()) / 1000);
    if (s < 60) return "hozir";
    if (s < 3600) return `${Math.floor(s / 60)} daq`;
    if (s < 86400) return `${Math.floor(s / 3600)} soat`;
    return `${Math.floor(s / 86400)} kun`;
  }
  function until(iso) {
    const m = Math.max(0, Math.round((new Date(iso).getTime() - Date.now()) / 60000));
    if (m < 60) return `${m} daq`;
    const h = Math.floor(m / 60);
    if (h < 24) return `${h} soat ${m % 60} daq`;
    return `${Math.floor(h / 24)} kun ${h % 24} soat`;
  }
  function kpi(label, value, hint) {
    return el("div", { class: "stat" }, el("div", { class: "l", text: label }), el("div", { class: "v" }, value), el("div", { class: "h", text: hint || "" }));
  }
  const skel = () => el("span", { class: "sk" });

  loaders.overview = async () => {
    $("kpis").replaceChildren(kpi("Joylangan · 30 kun", skel()), kpi("Rejada", skel()), kpi("Keyingi post", skel()), kpi("Xato bilan tugagan", skel()));
    const [integ, accs, posts, sched, feed] = await Promise.allSettled([
      loadIntegrations(), loadAccounts(), loadPosts(), api("/api/v1/instagram/scheduled"), api("/api/v1/activity?limit=12")]);
    const postsOk = posts.status === "fulfilled";
    const queue = sched.status === "fulfilled" ? sched.value.items.filter((p) => p.status === "scheduled") : null;
    const since30 = Date.now() - 30 * 86400000;
    const pub30 = state.posts.filter((p) => p.status === "published" && new Date(p.created_at).getTime() >= since30).length;
    const failed = state.posts.filter((p) => p.status === "failed").length;
    const hasAcc = accs.status === "fulfilled" && state.accounts.length > 0;
    const next = queue && queue.length ? queue[0] : null;

    $("kpis").replaceChildren(
      kpi("Joylangan · 30 kun", postsOk ? fmtNum(pub30) : "—", "Agent orqali"),
      kpi("Rejada", queue ? fmtNum(queue.length) : "—", queue && queue.length ? "Vaqti kelganda avtomatik joylanadi" : "Navbat bo'sh"),
      kpi("Keyingi post", next ? until(next.scheduled_at) : "—", next ? fmtDate(next.scheduled_at) + " · Toshkent" : "Rejalashtirilmagan"),
      kpi("Xato bilan tugagan", postsOk ? fmtNum(failed) : "—", failed ? "Sababi Postlar bo'limida" : "Xato yo'q"));

    renderHero(integ, hasAcc);
    renderChart();
    renderQueue(queue, sched);
    renderFeed(feed);
    renderIntegrations(integ);
    loadAnalytics();
  };

  function renderHero(integ, hasAcc) {
    const hero = $("hero");
    const items = integ.status === "fulfilled" ? integ.value.items : [];
    const conn = (k) => items.some((i) => i.key === k && i.connected);
    const aiOn = integ.status === "fulfilled" && !!integ.value.active_llm;
    const steps = [
      ["Google hisob", "Kirish sozlangan", true, null],
      ["AI kaliti", aiOn ? "Agent post yoza oladi" : "Claude, ChatGPT yoki Gemini kaliti", aiOn, isAdmin() ? ["API kalitlar", "keys"] : null],
      ["Instagram akkaunt", hasAcc ? "@" + state.accounts[0].username : "Token yoki Meta login orqali", hasAcc, ["Ulash", "accounts"]],
      ["Rasm saqlash", conn("storage") ? "Tayyor" : "Server internetga ochiq bo'lishi kerak", conn("storage"), isAdmin() ? ["Batafsil", "keys"] : null],
    ];
    const done = steps.filter((s) => s[2]).length;
    if (done < steps.length) {
      hero.replaceChildren(el("div", { class: "setup" },
        el("div", { class: "setup-head" },
          el("div", {}, el("h2", { text: "Agentni ishga tayyorlash" }), el("p", { text: "Barcha qadamlar bajarilgach, agent post yozib, Instagram'ga joylay oladi." })),
          el("div", { class: "prog" }, `${done}/${steps.length}`, el("span", { class: "bar" }, el("i", { style: `width:${(done / steps.length) * 100}%` })))),
        el("ol", { class: "steps" }, ...steps.map(([t, d, ok, act], i) => el("li", { class: ok ? "done" : "" },
          el("span", { class: "n", text: ok ? "✓" : i + 1 }), el("b", { text: t }), el("span", { text: d }),
          !ok && act ? el("button", { class: "btn sm", type: "button", "data-goto": act[1], text: act[0] }) : null)))));
    } else hero.replaceChildren();
    if (!hasAcc) return;
    const a = state.accounts[0];
    const av = el("span", { class: "ig-av" });
    if (a.profile_picture_url) av.style.backgroundImage = `url("${encodeURI(a.profile_picture_url)}")`;
    const fF = el("b", {}, skel()), fM = el("b", {}, skel());
    const banner = el("div", { class: "banner" }, av,
      el("div", {}, el("h2", { text: "@" + a.username }), el("div", { class: "sub", text: a.name || "Instagram professional akkaunt" }),
        el("div", { class: "facts" }, el("span", {}, fF, "obunachi"), el("span", {}, fM, "post"))),
      el("div", { class: "acts" },
        el("a", { class: "btn", href: `https://www.instagram.com/${encodeURIComponent(a.username)}/`, target: "_blank", rel: "noopener noreferrer", text: "Profilni ochish" }),
        el("button", { class: "btn primary", type: "button", "data-goto": "agent", text: "Yangi post" })));
    hero.append(banner);
    api(`/api/v1/instagram/accounts/${a.id}/info`).then((i) => {
      fF.textContent = fmtNum(i.followers_count); fM.textContent = fmtNum(i.media_count);
    }).catch((e) => {
      fF.textContent = "—"; fM.textContent = "—";
      banner.querySelector(".sub").textContent = "Statistika olinmadi: " + e.message;
    });
  }

  let chartRange = 14;
  document.querySelectorAll('input[name="range"]').forEach((r) => r.addEventListener("change", () => { chartRange = Number(r.value); renderChart(); }));
  function renderChart() {
    const box = $("chart");
    const days = [];
    for (let i = chartRange - 1; i >= 0; i--) days.push(dayKey(new Date(Date.now() - i * 86400000)));
    const counts = Object.fromEntries(days.map((d) => [d, 0]));
    for (const p of state.posts) if (p.status === "published") { const k = dayKey(new Date(p.created_at)); if (k in counts) counts[k]++; }
    const max = Math.max(0, ...Object.values(counts));
    if (max === 0) {
      box.replaceChildren(empty(`So'nggi ${chartRange} kunda post joylanmagan`, "Agent post joylagach, grafik shu yerda paydo bo'ladi.",
        el("button", { class: "btn", type: "button", "data-goto": "agent", text: "Agentni ochish" })));
      return;
    }
    const W = Math.max(box.clientWidth, 320), H = 220, L = 28, B = 22, T = 8;
    const top = Math.max(2, Math.ceil(max / 2) * 2), ph = H - B - T, slot = (W - L) / days.length;
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `So'nggi ${chartRange} kunda joylangan postlar` });
    for (const t of [0, top / 2, top]) {
      const y = T + ph - (t / top) * ph;
      g.append(svg("line", { class: t ? "gl" : "base", x1: L, x2: W, y1: y, y2: y }), svg("text", { class: "yl", x: L - 8, y: y + 4, "text-anchor": "end" }, t));
    }
    const tip = el("div", { class: "tip hidden" });
    const every = chartRange > 14 ? 5 : 1;
    days.forEach((d, i) => {
      const n = counts[d], x = L + i * slot, bw = Math.min(22, slot * 0.6), h = n ? Math.max(3, (n / top) * ph) : 2;
      const col = svg("g", { class: "col" },
        svg("rect", { class: "band", x: x + 1, y: T, width: slot - 2, height: ph, rx: 3 }),
        svg("rect", { class: n ? "b" : "b zero", x: x + (slot - bw) / 2, y: T + ph - h, width: bw, height: h, rx: 2 }));
      if (i % every === 0 || i === days.length - 1) g.append(svg("text", { class: "xl", x: x + slot / 2, y: H - 4, "text-anchor": "middle" }, d.slice(8)));
      col.addEventListener("mouseenter", () => {
        tip.replaceChildren(el("b", { text: `${n} ta post` }), " · " + new Date(d + "T12:00:00").toLocaleDateString("uz-UZ", { day: "numeric", month: "long" }));
        tip.style.left = `${((x + slot / 2) / W) * 100}%`; tip.style.top = `${((T + ph - h) / H) * 100}%`;
        tip.classList.remove("hidden");
      });
      col.addEventListener("mouseleave", () => tip.classList.add("hidden"));
      g.append(col);
    });
    box.replaceChildren(g, tip);
  }
  window.addEventListener("resize", () => { if (!$("view-overview").classList.contains("hidden")) renderChart(); });

  const MONTHS = ["yan", "fev", "mar", "apr", "may", "iyn", "iyl", "avg", "sen", "okt", "noy", "dek"];
  function renderQueue(queue, res) {
    const box = $("queue");
    if (!queue) { box.replaceChildren(el("li", {}, msg("error", res.reason.message))); return; }
    if (!queue.length) { box.replaceChildren(el("li", { class: "empty-li" }, empty("Navbat bo'sh", "Postni kerakli vaqtga rejalashtirsangiz, shu yerda ko'rinadi."))); return; }
    box.replaceChildren(...queue.slice(0, 5).map((p) => {
      const d = new Date(p.scheduled_at);
      const day = d.toLocaleDateString("uz-UZ", { timeZone: TZ, day: "2-digit" });
      const mon = MONTHS[Number(new Intl.DateTimeFormat("en-CA", { timeZone: TZ, month: "numeric" }).format(d)) - 1];
      const hm = d.toLocaleTimeString("uz-UZ", { timeZone: TZ, hour: "2-digit", minute: "2-digit", hour12: false });
      return el("li", {},
        el("div", { class: "when" }, el("b", { text: day }), el("span", { text: mon })),
        el("div", {}, el("div", { class: "cap", text: p.caption }), el("div", { class: "meta", text: `${hm} · @${p.username} · ${until(p.scheduled_at)} qoldi` })));
    }));
  }

  function renderFeed(res) {
    const box = $("feed");
    if (res.status !== "fulfilled") { box.replaceChildren(el("li", {}, msg("error", res.reason.message))); return; }
    if (!res.value.length) { box.replaceChildren(el("li", {}, empty("Hali faoliyat yo'q", "Agent, rejalashtiruvchi va siz bajargan har bir amal shu yerda yoziladi."))); return; }
    box.replaceChildren(...res.value.map((r) => {
      const [cls, ic] = FEED[r.action] || [r.level === "error" ? "bad" : r.level === "warning" ? "warn" : "", "spark"];
      return el("li", { class: cls },
        el("span", { class: "ico" }, icon(ic)),
        el("div", {}, el("div", {}, r.message, r.permalink ? el("span", {}, " · ", el("a", { href: r.permalink, target: "_blank", rel: "noopener noreferrer", text: "ochish" })) : null),
          el("div", { class: "who", text: WHO[r.actor] || r.actor })),
        el("span", { class: "ago", title: fmtDate(r.at), text: ago(r.at) }));
    }));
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
  function postsTable(rows) {
    return el("table", {},
      el("thead", {}, el("tr", {}, el("th", { text: "Sana" }), el("th", { text: "Akkaunt" }), el("th", { text: "Caption" }), el("th", { text: "Holat" }), el("th", { text: "" }))),
      el("tbody", {}, ...rows.map((p) => el("tr", {},
        el("td", { class: "nowrap mono", text: fmtDate(p.created_at) }),
        el("td", { class: "nowrap", text: "@" + p.username }),
        el("td", { class: "cap" }, fmtTag(p), p.caption, p.error ? el("div", { class: "err", text: p.error }) : null),
        el("td", { class: "nowrap" }, statusPill(p.status)),
        el("td", { class: "nowrap acts-cell" }, p.status === "published" ? statBtn(p.id) : null,
          p.permalink ? el("a", { href: p.permalink, target: "_blank", rel: "noopener noreferrer", text: "Ochish" }) : null)))));
  }

  // ---------- posts ----------
  function schedTable(rows) {
    return el("table", {},
      el("thead", {}, el("tr", {}, el("th", { text: "Vaqt" }), el("th", { text: "Akkaunt" }), el("th", { text: "Caption" }), el("th", { text: "Holat" }), el("th", { text: "" }))),
      el("tbody", {}, ...rows.map((p) => el("tr", {},
        el("td", { class: "nowrap mono", text: fmtDate(p.scheduled_at) }),
        el("td", { class: "nowrap", text: "@" + p.username }),
        el("td", { class: "cap" }, fmtTag(p), p.caption,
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

  $("cookieBtn").addEventListener("click", (ev) => busy(ev.target, "Ulanmoqda…", async () => {
    let text = $("cookieText").value.trim();
    const file = $("cookieFile").files[0];
    if (!text && file) {
      if (file.size > 200000) return show("cookieMsg", "error", "Fayl juda katta — faqat instagram.com cookies'ini eksport qiling");
      text = (await file.text()).trim();
    }
    if (!text) return show("cookieMsg", "error", "Cookies faylini tanlang yoki matnini qo'ying");
    if (!$("cookieRisk").checked) return show("cookieMsg", "error", "Avval xavfni tasdiqlang (belgini qo'ying)");
    try {
      const accs = await api("/api/v1/instagram/accounts/cookies", { method: "POST", body: { cookies: text, accept_risk: true } });
      $("cookieText").value = ""; $("cookieFile").value = "";
      show("cookieMsg", "success", "Ulandi: " + accs.map((a) => "@" + a.username).join(", "));
      loaders.accounts();
    } catch (e) { show("cookieMsg", "error", e.message); }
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

  // ---------- autopilot ----------
  const FMT = { image_post: "Post", reel: "Reels", story: "Story", carousel: "Karusel" };
  function fmtTag(p) {
    if (!p.format || (p.format === "image_post" && !p.autopilot)) return null;
    return el("span", {}, el("span", { class: "fmt", text: (FMT[p.format] || p.format) + (p.autopilot ? " · avto" : "") }), " ");
  }
  const MODES = {
    on: ["Ishlayapti", "Agent o'zi kontent yaratib, belgilangan vaqtlarda joylaydi."],
    off: ["O'chirilgan", "Avtopilot o'chiq. Postlar faqat siz tayyorlaganda joylanadi."],
    paused: ["Vaqtincha to'xtagan", "Xatodan keyin biroz kutib, o'zi qayta urinadi."],
    stopped: ["To'xtatildi", "24 soatda 3 ta joylash xatosi. Sababini Postlar bo'limida ko'ring va «Davom ettirish»ni bosing."],
    waiting: ["Kutmoqda", "AI yoki Instagram akkaunt ulanmagan."],
    reauth: ["To'xtatildi: cookies eskirdi", "Instagram sessiyani yopdi. Brauzerdan yangi cookies olib, «Cookies orqali ulash» orqali qayta ulang — avtopilot o'zi davom etadi."],
  };
  const AP_KEYS = ["autopilot_niche", "autopilot_audience", "autopilot_language", "autopilot_brand_voice", "autopilot_cta",
    "autopilot_banned_topics", "autopilot_posts_per_day", "autopilot_reels_per_day", "autopilot_stories_per_day",
    "autopilot_window", "autopilot_min_gap_minutes", "autopilot_min_quality"];
  loaders.autopilot = async () => {
    let st;
    try { st = await api("/api/v1/autopilot/status"); }
    catch (e) { show("apState", "error", e.message); return; }
    state.autopilot = st;
    const [title, sub] = MODES[st.mode] || [st.mode, ""];
    const lines = [];
    if (st.account) lines.push(`Akkaunt: @${st.account} · joylash vaqti ${st.window} (Toshkent) · sifat chegarasi ${st.min_quality}/100`);
    if (st.next && st.enabled) lines.push(`Keyingi: ${FMT[st.next.format]} — ${fmtDate(st.next.at)}`);
    else if (st.enabled) lines.push("Bugungi reja bajarildi yoki joylash vaqti tugadi — ertaga davom etadi.");
    if (st.llm_limit) lines.push("Diqqat: " + st.llm_limit.message);
    if (st.paused_until) lines.push(`Qayta urinish: ${fmtDate(st.paused_until)}`);
    if (!st.niche_set) lines.push("Maslahat: pastda akkaunt mavzusini kiriting — aks holda Instagram bio ishlatiladi.");
    if (!st.reels_ready) lines.push("Serverda FFmpeg yo'q — Reels yaratilmaydi.");
    const ai = st.ai_media;
    if (ai) {
      const WHO_MAKES = { claude: "Claude chizadi", openai: "OpenAI", gemini: "Gemini" };
      if (!ai.on) lines.push("AI rasm va video o'chirilgan — postlar chiroyli matnli dizaynda chiqadi.");
      else if (!ai.image_provider && !ai.video_ready) lines.push("Rasm va video uchun AI ulanmagan (Claude obunasi yoki kalit) — hozircha matnli dizayn ishlatilmoqda.");
      else lines.push(`Rasm: ${ai.image_provider ? `${WHO_MAKES[ai.image_provider] || ai.image_provider}, bugun ${ai.images.done}/${ai.images.cap}` : "—"} · Reels video: ${ai.video_provider ? `${WHO_MAKES[ai.video_provider] || ai.video_provider}, bugun ${ai.videos.done}/${ai.videos.cap}` : "matnli video"}.`);
      if (ai.last_error) lines.push("Oxirgi AI media xatosi (dizayn ishlatildi): " + ai.last_error);
    }
    $("apState").replaceChildren(
      el("div", { class: "ap-mode " + st.mode }, el("span", { class: "dot" }), title),
      el("div", { class: "muted", style: "margin-top:4px", text: sub }),
      el("ul", { class: "ap-lines" }, ...lines.map((l) => el("li", { text: l }))),
      st.last_error ? msg("error", `Oxirgi xato (${fmtDate(st.last_error_at)}): ${st.last_error}`) : "");
    $("navAuto").textContent = st.mode === "on" ? "on" : "";
    const tg = $("apToggle");
    tg.textContent = st.enabled ? "O'chirish" : "Yoqish";
    tg.className = "btn sm " + (st.enabled ? "danger" : "primary");
    $("apResume").classList.toggle("hidden", !isAdmin() || !(st.mode === "paused" || st.mode === "stopped"));
    const t = st.today;
    const cell = (label, k) => {
      const d = t[k];
      return el("div", { class: "stat" }, el("div", { class: "l", text: label + " · bugun" }),
        el("div", { class: "v", text: `${d.done} / ${d.cap}` }),
        el("div", { class: "ap-bar" }, el("i", { style: `width:${d.cap ? Math.min(100, (d.done / d.cap) * 100) : 0}%` })));
    };
    const pf = st.performance.formats || {};
    const allMeasured = Object.values(pf).reduce((a, f) => a + (f.measured || 0), 0);
    $("apToday").replaceChildren(cell("Postlar", "image_post"), cell("Reels", "reel"), cell("Story", "story"),
      kpi("Tahlil qilingan", fmtNum(allMeasured), "So'nggi 30 kun"));
    renderPerf(st.performance);
    renderStrategy(st.strategy);
    loadPlanList();
    if (isAdmin()) loadApForm();
  };
  function renderStrategy(sg) {
    const box = $("apStrategy");
    $("stratAt").textContent = sg && sg.at ? "Yangilandi: " + fmtDate(sg.at) : "";
    if (!sg) {
      box.replaceChildren(empty("Strategiya hali tayyor emas", "Agent profilni kuniga bir marta tahlil qiladi va g'oya hamda hooklarni shundan oladi. Hozir ko'rish uchun «Hozir tahlil qilish»ni bosing."));
      return;
    }
    const list = (cls, title, items) => (items && items.length)
      ? el("div", { class: "pd-list " + cls }, el("div", { class: "an-title", text: title }), el("ul", {}, ...items.map((t) => el("li", { text: t }))))
      : null;
    box.replaceChildren(el("div", { class: "sg" },
      el("p", { class: "sg-sum", text: sg.summary || "" }),
      el("div", { class: "pd-lists" },
        list("good", "Nima ishlayapti", sg.working),
        list("bad", "Nimani o'zgartirish kerak", sg.change),
        list("next", "Asosiy mavzular", sg.pillars)),
      sg.hooks && sg.hooks.length ? el("div", {}, el("div", { class: "an-title", text: "Yangi hooklar" }),
        el("div", { class: "sg-hooks" }, ...sg.hooks.map((h) => el("span", { class: "sg-hook", text: h })))) : null,
      sg.ideas && sg.ideas.length ? el("div", {}, el("div", { class: "an-title", text: "Keyingi g'oyalar" }),
        el("ol", { class: "sg-ideas" }, ...sg.ideas.map((i) => el("li", { text: i })))) : null,
      sg.best_time ? el("div", { class: "muted small", text: "Eng yaxshi vaqt: " + sg.best_time }) : null));
  }
  $("stratBtn").addEventListener("click", (ev) => busy(ev.target, "Tahlil qilinmoqda…", async () => {
    try {
      const sg = await api("/api/v1/autopilot/strategy", { method: "POST" });
      renderStrategy(sg && sg.summary ? sg : null);
      toast("success", "Profil tahlil qilindi — agent yangi g'oyalarni shundan oladi");
    } catch (e) { toast("error", e.message); }
  }));
  function renderPerf(perf) {
    const box = $("apPerf");
    if (!perf.posts.length) { box.replaceChildren(empty("Hali natija yo'q", "Post joylangach, 1 soat ichida Instagram statistikasi shu yerda ko'rinadi.")); return; }
    const n = (v) => (v === null || v === undefined ? "—" : fmtNum(Math.round(v)));
    box.replaceChildren(el("table", {},
      el("thead", {}, el("tr", {}, el("th", { text: "Sana" }), el("th", { text: "Mavzu" }), el("th", { text: "Qamrov" }), el("th", { text: "Like" }), el("th", { text: "Saqlash" }), el("th", { text: "ER" }), el("th", { text: "" }))),
      el("tbody", {}, ...perf.posts.slice(0, 15).map((p) => el("tr", {},
        el("td", { class: "nowrap mono", text: fmtDate(p.published_at) }),
        el("td", { class: "cap" }, fmtTag(p) || el("span", { class: "fmt", text: FMT[p.format] || p.format }), " ", p.topic),
        el("td", { class: "nowrap mono", text: n(p.reach) }),
        el("td", { class: "nowrap mono", text: n(p.likes) }),
        el("td", { class: "nowrap mono", text: n(p.saved) }),
        el("td", { class: "nowrap mono", text: p.engagement_rate === null ? "—" : p.engagement_rate + "%" }),
        el("td", { class: "nowrap acts-cell" }, statBtn(p.id), p.permalink ? el("a", { href: p.permalink, target: "_blank", rel: "noopener noreferrer", text: "Ochish" }) : null))))));
  }
  async function loadApForm() {
    const form = $("apForm");
    try {
      const data = await api("/api/v1/settings/keys");
      form.replaceChildren(...data.fields.filter((f) => AP_KEYS.includes(f.key)).map((f) => {
        let input;
        if (f.choices) input = el("select", { "data-ap": f.key, id: "ap-" + f.key }, ...f.choices.map((c) => el("option", { value: c, text: c, selected: f.value === c ? "selected" : null })));
        else { input = el("input", { "data-ap": f.key, id: "ap-" + f.key, type: "text", autocomplete: "off", placeholder: f.help || "" }); input.value = f.value || ""; }
        input.dataset.original = f.value || "";
        return el("div", {}, el("label", { for: "ap-" + f.key, text: f.label }), input, f.help ? el("div", { class: "help", text: f.help }) : null);
      }));
    } catch (e) { show("apMsg", "error", e.message); }
  }
  $("apSave").addEventListener("click", (ev) => busy(ev.target, "Saqlanmoqda…", async () => {
    const values = {};
    document.querySelectorAll("#apForm [data-ap]").forEach((i) => {
      const v = i.value.trim();
      if (v !== i.dataset.original) values[i.dataset.ap] = v || null;
    });
    if (!Object.keys(values).length) { show("apMsg", "info", "O'zgarish yo'q"); return; }
    try { await api("/api/v1/settings/keys", { method: "PUT", body: { values } }); show("apMsg", "success", "Saqlandi"); loaders.autopilot(); }
    catch (e) { show("apMsg", "error", e.message); }
  }));
  $("apToggle").addEventListener("click", (ev) => busy(ev.target, "…", async () => {
    const on = state.autopilot && state.autopilot.enabled;
    if (on && !confirm("Avtopilot o'chirilsinmi? Navbatdagi postlar bekor qilinmaydi (Postlar bo'limida bekor qilish mumkin).")) return;
    try { await api("/api/v1/settings/keys", { method: "PUT", body: { values: { autopilot_enabled: on ? "off" : "on" } } }); toast("success", on ? "Avtopilot o'chirildi" : "Avtopilot yoqildi"); loaders.autopilot(); }
    catch (e) { toast("error", e.message); }
  }));
  $("apRunNow").addEventListener("click", (ev) => busy(ev.target, "Boshlanmoqda…", async () => {
    try { await api("/api/v1/autopilot/run-now", { method: "POST" }); toast("success", "Agent kontent tayyorlashni boshladi (1–5 daqiqa). Natija faoliyat lentasida va Postlar bo'limida chiqadi."); }
    catch (e) { toast("error", e.message); }
  }));
  $("apResume").addEventListener("click", (ev) => busy(ev.target, "…", async () => {
    try { await api("/api/v1/autopilot/resume", { method: "POST" }); toast("success", "Avtopilot davom etmoqda"); loaders.autopilot(); }
    catch (e) { toast("error", e.message); }
  }));

  // ---------- agent commands ----------
  const FMT_LONG = { image_post: "Post", reel: "Reels", story: "Story" };
  const fmtLocal = (iso) => new Date(iso).toLocaleString("uz-UZ", { timeZone: TZ, day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  let cmdPoll = null;
  document.querySelectorAll("#cmdChips [data-cmd]").forEach((c) => c.addEventListener("click", () => {
    $("cmdIn").value = c.dataset.cmd; $("cmdIn").focus();
  }));
  $("cmdIn").addEventListener("keydown", (ev) => { if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); $("cmdSend").click(); } });
  $("cmdSend").addEventListener("click", async () => {
    const text = $("cmdIn").value.trim();
    if (text.length < 3) { show("cmdOut", "error", "Buyruqni yozing (kamida 3 belgi)."); $("cmdIn").focus(); return; }
    const btn = $("cmdSend");
    btn.disabled = true;
    $("cmdOut").replaceChildren(el("div", { class: "cmd-run" }, el("span", { class: "spin", "aria-hidden": "true" }),
      el("div", {}, el("b", { text: "Agent buyruqni tahlil qilmoqda…" }), el("div", { class: "muted", text: "Odatda 20–90 soniya. Sahifani yopsangiz ham ish davom etadi." }))));
    try {
      const { job_id } = await api("/api/v1/agent/command", { method: "POST", body: { text } });
      watchJob(job_id, btn);
    } catch (e) { btn.disabled = false; show("cmdOut", "error", e.message); }
  });
  function watchJob(id, btn) {
    clearTimeout(cmdPoll);
    const started = Date.now();
    const tick = async () => {
      let job;
      try { job = await api(`/api/v1/agent/command/${encodeURIComponent(id)}`); }
      catch (e) { if (Date.now() - started > 600000) { btn.disabled = false; show("cmdOut", "error", e.message); return; } cmdPoll = setTimeout(tick, 4000); return; }
      if (job.status === "running") {
        if (Date.now() - started > 600000) { btn.disabled = false; show("cmdOut", "error", "Juda uzoq davom etdi. «Oldingi buyruqlar»dan natijani keyinroq ko'ring."); return; }
        cmdPoll = setTimeout(tick, 3000); return;
      }
      btn.disabled = false;
      if (job.status === "failed") { show("cmdOut", "error", "Buyruq bajarilmadi: " + (job.error || "noma'lum xato")); return; }
      renderCmdResult(job.result);
      toast("success", "Buyruq bajarildi");
      if (job.result.tasks && job.result.tasks.length) loadPlanList();
      if (job.result.report) loadAnalytics();
    };
    tick();
  }
  function renderCmdResult(r) {
    const parts = [el("div", { class: "cmd-sum" }, el("b", { text: "Agent: " }), r.summary)];
    if (r.done && r.done.length) parts.push(msg("success", "Aniq bajarilgan ishlar:", el("ul", {}, ...r.done.map((d) => el("li", { text: d })))));
    if (r.tasks && r.tasks.length) {
      parts.push(el("div", { class: "an-title", text: `Rejalashtirildi — ${r.tasks.length} ta vazifa` }),
        el("ul", { class: "cmd-tasks" }, ...r.tasks.slice(0, 40).map((t) => el("li", {},
          el("span", { class: "fmt", text: FMT_LONG[t.format] || t.format }), " ",
          el("span", { class: "mono nowrap", text: fmtLocal(t.at) }), " — ", t.topic))),
        r.tasks.length > 40 ? el("div", { class: "muted", text: `…va yana ${r.tasks.length - 40} ta (Avtopilot bo'limida to'liq ro'yxat)` }) : null,
        el("div", { class: "muted", text: "Har bir vazifa vaqtidan ~1 soat oldin tayyorlanadi, sifat tekshiriladi va o'z vaqtida joylanadi." }));
    }
    if (r.settings && r.settings.length) parts.push(msg("success", "Sozlamalar yangilandi: " + r.settings.join(", ")));
    if (r.notes && r.notes.length) parts.push(msg("info", "Eslatmalar:", el("ul", {}, ...r.notes.map((n) => el("li", { text: n })))));
    if (r.questions && r.questions.length) parts.push(msg("info", "Agent aniqlashtirmoqchi:", el("ul", {}, ...r.questions.map((q) => el("li", { text: q })))));
    if (r.report) {
      const rep = r.report;
      parts.push(el("div", { class: "an-title", text: `Statistika tahlili — oxirgi ${rep.days} kun` }));
      const ins = (rep.stats && rep.stats.insights) || {};
      const cells = [["Qamrov", ins.reach], ["Ko'rishlar", ins.views], ["Profil tashriflari", ins.profile_views], ["Faol foydalanuvchilar", ins.accounts_engaged], ["Reaksiyalar", ins.total_interactions]]
        .filter(([, v]) => typeof v === "number");
      if (cells.length) parts.push(el("div", { class: "an-kpis" }, ...cells.map(([l, v]) => el("div", { class: "an-kpi" }, el("div", { class: "l", text: l }), el("div", { class: "v", text: fmtNum(v) })))));
      parts.push(el("p", { class: "cmd-analysis", text: rep.analysis }));
      if (rep.recommendations && rep.recommendations.length) parts.push(el("div", { class: "an-title", text: "Tavsiyalar" }), el("ol", { class: "cmd-tasks" }, ...rep.recommendations.map((x) => el("li", { text: x }))));
    }
    if (!r.tasks.length && !r.report && !(r.settings && r.settings.length) && !(r.questions && r.questions.length)) parts.push(msg("info", "Buyruqdan bajariladigan vazifa topilmadi. Aniqroq yozing: nima, qachon (sana va soat), qaysi format."));
    $("cmdOut").replaceChildren(el("div", { class: "cmd-res" }, ...parts));
  }
  $("cmdHistBtn").addEventListener("click", async (ev) => busy(ev.target, "…", async () => {
    try {
      const items = await api("/api/v1/agent/commands");
      if (!items.length) { show("cmdOut", "info", "Hali buyruq berilmagan."); return; }
      $("cmdOut").replaceChildren(el("div", { class: "cmd-res" }, el("div", { class: "an-title", text: "Oldingi buyruqlar" }),
        el("ul", { class: "cmd-hist" }, ...items.map((h) => el("li", {},
          el("button", { class: "btn link", type: "button", text: h.command || "—", onclick: () => openJob(h.id) }),
          el("span", { class: "muted", text: ` · ${h.status === "done" ? "bajarildi" : h.status === "failed" ? "xato" : "ishlanmoqda"}${h.finished_at ? " · " + fmtDate(h.finished_at) : ""}` }))))));
    } catch (e) { show("cmdOut", "error", e.message); }
  }));
  $("cmdClearBtn").addEventListener("click", async (ev) => {
    if (!confirm("Agent tarixi tozalansinmi? Oldingi buyruqlar va faollik lentasi o'chiriladi. Postlar, reja, sozlamalar va statistika o'chmaydi.")) return;
    await busy(ev.target, "…", async () => {
      try {
        await api("/api/v1/agent/commands", { method: "DELETE" });
        if (isAdmin()) await api("/api/v1/activity", { method: "DELETE" });
        show("cmdOut", "success", "Tarix tozalandi.");
        loaders.overview();
      } catch (e) { show("cmdOut", "error", e.message); }
    });
  });
  async function openJob(id) {
    try {
      const job = await api(`/api/v1/agent/command/${encodeURIComponent(id)}`);
      if (job.status === "done") renderCmdResult(job.result);
      else if (job.status === "failed") show("cmdOut", "error", "Buyruq bajarilmadi: " + (job.error || ""));
      else { $("cmdSend").disabled = true; watchJob(id, $("cmdSend")); }
    } catch (e) { show("cmdOut", "error", e.message); }
  }

  // ---------- analytics dashboard ----------
  let anRange = 7;
  document.querySelectorAll('input[name="anRange"]').forEach((r) => r.addEventListener("change", () => { anRange = Number(r.value); loadAnalytics(); }));
  const KPI_DEF = [
    ["reach", "Qamrov", "Postlaringizni ko'rgan noyob akkauntlar"],
    ["views", "Ko'rishlar", "Barcha ko'rishlar soni"],
    ["profile_views", "Profil tashriflari", "Profilingizni ochganlar"],
    ["accounts_engaged", "Faol auditoriya", "Like, izoh, saqlash qilganlar"],
    ["total_interactions", "Reaksiyalar", "Like + izoh + saqlash + ulashish"],
    ["likes", "Like", "Shu davrdagi postlarga bosilgan like"],
    ["comments", "Izohlar", "Shu davrdagi postlarga yozilgan izohlar"],
    ["engagement_rate", "Engagement (ER)", "Bitta postga o'rtacha reaksiya ÷ obunachilar"],
    ["posts", "Postlar", "Shu davrda joylangan postlar"],
    ["follows", "Obunachilar", "Hozirgi obunachilar soni"],
  ];
  async function loadAnalytics() {
    const k = $("anKpis");
    if (!k) return;
    k.replaceChildren(...KPI_DEF.map(([, l]) => el("div", { class: "an-kpi" }, el("div", { class: "l", text: l }), el("div", { class: "v" }, skel()))));
    $("anErr").replaceChildren();
    let ov;
    try { ov = await api(`/api/v1/analytics/overview?days=${anRange}`); }
    catch (e) { k.replaceChildren(); show("anErr", "error", "Statistika olinmadi: " + e.message); return; }
    const ins = ov.insights || {};
    const acc = ov.account || {};
    $("anSub").textContent = acc.username ? `@${acc.username} · oxirgi ${ov.days} kun` : `oxirgi ${ov.days} kun`;
    k.replaceChildren(...KPI_DEF.map(([key, l, h]) => {
      const v = key === "follows" ? acc.followers_count : ins[key];
      const txt = typeof v !== "number" ? "—" : key === "engagement_rate" ? `${v}%` : fmtNum(Math.round(v));
      return el("div", { class: "an-kpi", title: h }, el("div", { class: "l", text: l }), el("div", { class: "v", text: txt }), el("div", { class: "h", text: h }));
    }));
    const sm = ov.series_metric === "interactions" ? "reaksiya" : "qamrov";
    $("anReachTitle").textContent = ov.series_metric === "interactions" ? "Kunlik reaksiyalar (like + izoh)" : "Kunlik qamrov";
    renderReach(ov.reach_series || [], sm);
    renderMedia(ov.media || []);
    renderFormats((ov.performance && ov.performance.formats) || {});
    renderHours(ov.best_hours || []);
    renderTop(ov.performance || { posts: [] });
    if (ov.errors && ov.errors.length) show("anErr", "info", "Ba'zi ma'lumotlar olinmadi:", el("ul", {}, ...ov.errors.map((x) => el("li", { text: x }))));
    else if (ov.notes && ov.notes.length) show("anErr", "info", "Eslatma:", el("ul", {}, ...ov.notes.map((x) => el("li", { text: x }))));
  }
  function renderMedia(rows) {
    if (!rows.length) { $("anMedia").replaceChildren(); return; }
    const n = (v) => (v === null || v === undefined ? "—" : fmtNum(Math.round(v)));
    $("anMedia").replaceChildren(el("div", { class: "an-title pad", text: "Akkauntdagi oxirgi postlar" }), el("table", {},
      el("thead", {}, el("tr", {}, ...["Sana", "Post", "Like", "Izoh", "Ko'rishlar", "ER", ""].map((t) => el("th", { text: t })))),
      el("tbody", {}, ...rows.map((p) => el("tr", {},
        el("td", { class: "nowrap mono", text: p.timestamp ? fmtDate(p.timestamp) : "—" }),
        el("td", { class: "cap" }, el("span", { class: "fmt", text: ({ FEED: "Post", REELS: "Reels", CAROUSEL: "Karusel" })[p.format] || p.format }), " ", p.caption || ""),
        el("td", { class: "nowrap mono", text: n(p.likes) }), el("td", { class: "nowrap mono", text: n(p.comments) }),
        el("td", { class: "nowrap mono", text: n(p.views) }),
        el("td", { class: "nowrap mono", text: p.engagement_rate === null || p.engagement_rate === undefined ? "—" : p.engagement_rate + "%" }),
        el("td", { class: "nowrap" }, p.permalink ? el("a", { href: p.permalink, target: "_blank", rel: "noopener noreferrer", text: "Ochish" }) : null))))));
  }
  function renderReach(series, label = "qamrov") {
    const box = $("anReach");
    const pts = series.map(([d, v]) => [d, Number(v) || 0]);
    if (pts.length < 2) { box.replaceChildren(empty("Ma'lumot yetarli emas", "Bu davrda post yo'q yoki Instagram kunlik ma'lumot bermadi.")); return; }
    const W = Math.max(box.clientWidth, 300), H = 180, L = 36, B = 20, T = 10, ph = H - B - T;
    const max = Math.max(1, ...pts.map((p) => p[1]));
    const step = (W - L - 6) / (pts.length - 1);
    const xy = pts.map(([, v], i) => [L + i * step, T + ph - (v / max) * ph]);
    const line = xy.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join(" ");
    const g = svg("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Kunlik qamrov grafigi" });
    for (const t of [0, max / 2, max]) {
      const y = T + ph - (t / max) * ph;
      g.append(svg("line", { class: t ? "gl" : "base", x1: L, x2: W, y1: y, y2: y }), svg("text", { class: "yl", x: L - 6, y: y + 4, "text-anchor": "end" }, t >= 1000 ? (t / 1000).toFixed(1) + "k" : Math.round(t)));
    }
    g.append(svg("path", { class: "area", d: `${line} L${xy[xy.length - 1][0]},${T + ph} L${L},${T + ph} Z` }), svg("path", { class: "line", d: line }));
    const tip = el("div", { class: "tip hidden" });
    const every = Math.ceil(pts.length / Math.max(2, Math.min(7, Math.floor((W - L) / 64))));
    pts.forEach(([d, v], i) => {
      const [x, y] = xy[i];
      const day = new Date(d);
      if (i % every === 0 || i === pts.length - 1) g.append(svg("text", { class: "xl", x, y: H - 4, "text-anchor": i === 0 ? "start" : i === pts.length - 1 ? "end" : "middle" }, day.toLocaleDateString("uz-UZ", { timeZone: TZ, day: "2-digit", month: "2-digit" })));
      const hit = svg("rect", { class: "hit", x: x - step / 2, y: T, width: Math.max(step, 6), height: ph, fill: "transparent" });
      const dot = svg("circle", { class: "dot", cx: x, cy: y, r: 3.5 });
      hit.addEventListener("mouseenter", () => {
        tip.replaceChildren(el("b", { text: fmtNum(Math.round(v)) }), ` ${label} · ` + day.toLocaleDateString("uz-UZ", { timeZone: TZ, day: "numeric", month: "long" }));
        tip.style.left = `${(x / W) * 100}%`; tip.style.top = `${(y / H) * 100}%`; tip.classList.remove("hidden"); dot.classList.add("on");
      });
      hit.addEventListener("mouseleave", () => { tip.classList.add("hidden"); dot.classList.remove("on"); });
      g.append(dot, hit);
    });
    box.replaceChildren(g, tip);
  }
  function hbars(rows) {
    const max = Math.max(1, ...rows.map((r) => r.value));
    return el("div", { class: "hbars" }, ...rows.map((r) => el("div", { class: "hbar" },
      el("span", { class: "k", text: r.label }),
      el("span", { class: "track" }, el("i", { style: `width:${Math.max(2, (r.value / max) * 100)}%` })),
      el("span", { class: "v mono", text: r.text }))));
  }
  function renderFormats(formats) {
    const rows = Object.entries(formats).filter(([, f]) => f.count).map(([k, f]) => ({
      label: FMT_LONG[k] || k, value: f.avg_reach || 0,
      text: f.measured ? `${fmtNum(f.avg_reach || 0)} qamrov · ${f.avg_engagement_rate ?? 0}% ER · ${f.count} ta` : `${f.count} ta · o'lchanmoqda`,
    }));
    $("anFormats").replaceChildren(rows.length ? hbars(rows) : el("div", { class: "muted", text: "Agent joylagan postlar o'lchangach ko'rinadi (30 kun)." }));
  }
  function renderHours(hours) {
    const rows = hours.slice(0, 5).map((h) => ({ label: `${String(h.hour).padStart(2, "0")}:00`, value: h.avg_engagement_rate, text: `${h.avg_engagement_rate}% ER · ${h.posts} ta` }));
    $("anHours").replaceChildren(rows.length ? hbars(rows) : el("div", { class: "muted", text: "Kamida bir nechta post o'lchangach aniqlanadi." }));
  }
  function renderTop(perf) {
    const posts = (perf.posts || []).filter((p) => p.reach !== null && p.reach !== undefined);
    if (!posts.length) { $("anTop").replaceChildren(); return; }
    const ranked = [...posts].sort((a, b) => (b.engagement_rate || 0) - (a.engagement_rate || 0)).slice(0, 8);
    const n = (v) => (v === null || v === undefined ? "—" : fmtNum(Math.round(v)));
    $("anTop").replaceChildren(el("div", { class: "an-title pad", text: "Eng yaxshi postlar (30 kun)" }), el("table", {},
      el("thead", {}, el("tr", {}, ...["Sana", "Mavzu", "Qamrov", "Like", "Izoh", "Saqlash", "Ulashish", "ER", ""].map((t) => el("th", { text: t })))),
      el("tbody", {}, ...ranked.map((p) => el("tr", {},
        el("td", { class: "nowrap mono", text: fmtDate(p.published_at) }),
        el("td", { class: "cap" }, el("span", { class: "fmt", text: FMT_LONG[p.format] || p.format }), " ", p.topic),
        el("td", { class: "nowrap mono", text: n(p.reach) }), el("td", { class: "nowrap mono", text: n(p.likes) }),
        el("td", { class: "nowrap mono", text: n(p.comments) }), el("td", { class: "nowrap mono", text: n(p.saved) }),
        el("td", { class: "nowrap mono", text: n(p.shares) }),
        el("td", { class: "nowrap mono", text: p.engagement_rate === null ? "—" : p.engagement_rate + "%" }),
        el("td", { class: "nowrap acts-cell" }, statBtn(p.id), p.permalink ? el("a", { href: p.permalink, target: "_blank", rel: "noopener noreferrer", text: "Ochish" }) : null))))));
  }

  // ---------- command plan list ----------
  async function loadPlanList() {
    const box = $("planList");
    if (!box) return;
    let items;
    try { items = await api("/api/v1/agent/plan"); }
    catch (e) { box.replaceChildren(msg("error", e.message)); return; }
    $("planCount").textContent = items.length ? `${items.length} ta vazifa kutmoqda` : "";
    if (!items.length) { box.replaceChildren(empty("Reja bo'sh", "Bosh sahifadagi «Agentga buyruq» oynasiga reja yozing — masalan, «30 kunlik reja tuz».")); return; }
    box.replaceChildren(el("table", {},
      el("thead", {}, el("tr", {}, el("th", { text: "Vaqt (Toshkent)" }), el("th", { text: "Format" }), el("th", { text: "Mavzu" }), el("th", { text: "" }))),
      el("tbody", {}, ...items.map((t) => el("tr", {},
        el("td", { class: "nowrap mono", text: t.at ? fmtLocal(t.at) : "—" }),
        el("td", {}, el("span", { class: "fmt", text: FMT_LONG[t.format] || t.format })),
        el("td", { class: "cap", text: t.topic }),
        el("td", { class: "nowrap" }, isAdmin() ? el("button", { class: "btn sm danger", type: "button", text: "Bekor qilish", onclick: (ev) => busy(ev.target, "…", async () => {
          if (!confirm("Bu vazifa bekor qilinsinmi?")) return;
          try { await api(`/api/v1/agent/plan/${t.id}/cancel`, { method: "POST" }); toast("success", "Vazifa bekor qilindi"); loadPlanList(); }
          catch (e) { toast("error", e.message); }
        }) }) : null))))));
  }

  // ---------- auto-replies ----------
  const RP_KEYS = ["replies_comments", "replies_dms", "replies_per_hour", "replies_knowledge"];
  const RP_STATUS = { replied: ["live", "Javob berildi"], needs_owner: ["warn", "Sizni kutmoqda"], skipped: ["", "O'tkazib yuborildi"], failed: ["bad", "Yuborilmadi"] };
  let rpFilter = "";
  document.querySelectorAll('input[name="rpFilter"]').forEach((r) => r.addEventListener("change", () => { rpFilter = r.value; loadReplyList(); }));
  loaders.replies = async () => {
    let s;
    try { s = await api("/api/v1/replies/summary"); }
    catch (e) { show("rpState", "error", e.message); return; }
    const on = s.comments_on || s.dms_on;
    const chan = [s.comments_on ? "izohlar" : null, s.dms_on ? "Direct'" : null].filter(Boolean).join(" va ");
    const lines = [on ? `Agent ${chan}ga har 2 daqiqada javob yozadi · soatiga ko'pi bilan ${s.per_hour} ta.` : "Avtomatik javob o'chirilgan — pastdagi sozlamalarda yoqing."];
    if (s.llm_limit) lines.push("Diqqat: " + s.llm_limit.message);
    if (!s.knowledge_set) lines.push("Maslahat: «Agent biladigan ma'lumotlar»ga narx, manzil, ish vaqtini yozing — shunda agent ko'proq savolga o'zi javob beradi.");
    $("rpState").replaceChildren(
      el("div", { class: "ap-mode " + (on ? "on" : "off") }, el("span", { class: "dot" }), on ? "Ishlayapti" : "O'chirilgan"),
      el("ul", { class: "ap-lines" }, ...lines.map((l) => el("li", { text: l }))),
      ...Object.values(s.problems || {}).map((p) => msg("error", p)));
    const t = s.today;
    $("rpStats").replaceChildren(
      kpi("Izohlarga javob · bugun", fmtNum(t.comments), s.comments_on ? "Yoqilgan" : "O'chirilgan"),
      kpi("Direct javob · bugun", fmtNum(t.dms), s.dms_on ? "Yoqilgan" : "O'chirilgan"),
      kpi("Sizni kutmoqda · bugun", fmtNum(t.needs_owner), t.needs_owner ? "Pastda «Sizni kutmoqda»" : "Hammasi javob oldi"),
      kpi("Javoblar · 7 kun", fmtNum(s.week.replied), `${fmtNum(s.week.skipped)} ta spam/keraksiz o'tkazildi`));
    $("navReplies").textContent = t.needs_owner ? String(t.needs_owner) : "";
    loadReplyList();
    if (isAdmin()) loadRpForm();
  };
  async function loadReplyList() {
    const box = $("rpList");
    const q = rpFilter === "dm" || rpFilter === "comment" ? `kind=${rpFilter}` : rpFilter ? `status=${rpFilter}` : "";
    let items;
    try { items = await api("/api/v1/replies?limit=60&" + q); }
    catch (e) { box.replaceChildren(el("li", {}, msg("error", e.message))); return; }
    if (!items.length) { box.replaceChildren(el("li", { class: "empty-li" }, empty("Hozircha bo'sh", "Kimdir izoh yoki Direct'ga yozsa, agent javobi shu yerda ko'rinadi."))); return; }
    box.replaceChildren(...items.map((r) => {
      const [cls, label] = RP_STATUS[r.status] || ["", r.status];
      return el("li", { class: "rp-item" },
        el("div", { class: "rp-top" },
          el("span", { class: "fmt", text: r.kind === "dm" ? "Direct" : "Izoh" }),
          el("b", { text: r.author ? "@" + r.author : "Foydalanuvchi" }),
          el("span", { class: "status " + cls }, el("span", { class: "dot" }), label),
          el("span", { class: "ago", title: fmtDate(r.at), text: ago(r.at) })),
        el("div", { class: "rp-in", text: r.text }),
        r.reply ? el("div", { class: "rp-out" }, el("span", { class: "muted", text: "Agent: " }), r.reply) : null,
        r.reason && r.status !== "replied" ? el("div", { class: "rp-why", text: r.reason }) : null);
    }));
  }
  const KNOWLEDGE_MAX = 30000;
  function knowledgeBox(f, input) {
    const count = el("span", { class: "muted" });
    const tick = () => { count.textContent = `${input.value.length.toLocaleString("ru-RU")} / ${KNOWLEDGE_MAX.toLocaleString("ru-RU")} belgi`; };
    input.addEventListener("input", tick); tick();
    const file = el("input", { type: "file", accept: ".txt,.md,.csv,.docx,.pdf", id: "kbFile" });
    const out = el("div", { class: "help" });
    const upload = el("button", { class: "btn sm", type: "button", onclick: (ev) => busy(ev.target, "O'qilmoqda…", async () => {
      if (!file.files.length) { out.replaceChildren(msg("error", "Avval faylni tanlang")); return; }
      if (input.value.trim() !== input.dataset.original.trim()) { out.replaceChildren(msg("error", "Avval yozgan o'zgarishlaringizni «Saqlash» bilan saqlang")); return; }
      const fd = new FormData(); fd.append("file", file.files[0]);
      try {
        const r = await api("/api/v1/settings/knowledge-file", { method: "POST", body: fd });
        input.value = r.replies_knowledge; input.dataset.original = r.replies_knowledge; tick(); file.value = "";
        out.replaceChildren(msg("success", `Qo'shildi: ${r.added.toLocaleString("ru-RU")} belgi. Endi agent shu ma'lumotlar asosida javob beradi.`));
      } catch (e) { out.replaceChildren(msg("error", e.message)); }
    }) }, "Fayldan qo'shish");
    return el("div", { class: "wide" },
      el("label", { for: "rp-" + f.key, text: f.label }), input,
      el("div", { class: "help" }, f.help || "", " · ", count),
      el("div", { class: "cc-check" },
        el("div", { class: "help", text: "Yoki tayyor faylingizni yuklang (.txt, .docx, .pdf, .csv — 10 MB gacha): matni yuqoridagi ro'yxat oxiriga qo'shiladi, keyin uni tahrirlashingiz mumkin. Yozing: savol — javob, narxlar, manzil, ish vaqti, yetkazib berish, qaytarish shartlari." }),
        file, upload, out));
  }
  async function loadRpForm() {
    const form = $("rpForm");
    try {
      const data = await api("/api/v1/settings/keys");
      form.replaceChildren(...data.fields.filter((f) => RP_KEYS.includes(f.key)).map((f) => {
        let input;
        if (f.choices) input = el("select", { "data-rp": f.key, id: "rp-" + f.key }, ...f.choices.map((c) => el("option", { value: c, text: c === "on" ? "Yoqilgan" : c === "off" ? "O'chirilgan" : c, selected: f.value === c ? "selected" : null })));
        else if (f.key === "replies_knowledge") { input = el("textarea", { "data-rp": f.key, id: "rp-" + f.key, rows: "12", placeholder: "Masalan:\nNarx: oylik kurs 450 000 so'm\nManzil: Toshkent, Chilonzor 5\nIsh vaqti: 9:00–18:00\nTelefon: +998 ..." }); input.value = f.value || ""; }
        else { input = el("input", { "data-rp": f.key, id: "rp-" + f.key, type: "text", inputmode: "numeric", autocomplete: "off" }); input.value = f.value || ""; }
        input.dataset.original = f.value || "";
        if (f.key === "replies_knowledge") return knowledgeBox(f, input);
        return el("div", {}, el("label", { for: "rp-" + f.key, text: f.label }), input, f.help ? el("div", { class: "help", text: f.help }) : null);
      }));
    } catch (e) { show("rpMsg", "error", e.message); }
  }
  $("rpSave").addEventListener("click", (ev) => busy(ev.target, "Saqlanmoqda…", async () => {
    const values = {};
    document.querySelectorAll("#rpForm [data-rp]").forEach((i) => {
      const v = i.value.trim();
      if (v !== i.dataset.original) values[i.dataset.rp] = v || null;
    });
    if (!Object.keys(values).length) { show("rpMsg", "info", "O'zgarish yo'q"); return; }
    try { await api("/api/v1/settings/keys", { method: "PUT", body: { values } }); show("rpMsg", "success", "Saqlandi"); loaders.replies(); }
    catch (e) { show("rpMsg", "error", e.message); }
  }));
  $("rpRunNow").addEventListener("click", (ev) => busy(ev.target, "Boshlanmoqda…", async () => {
    try { await api("/api/v1/replies/run-now", { method: "POST" }); toast("success", "Agent yangi izoh va xabarlarni tekshirmoqda. Natija 1 daqiqada shu yerda chiqadi."); setTimeout(() => { if (!$("view-replies").classList.contains("hidden")) loaders.replies(); }, 45000); }
    catch (e) { toast("error", e.message); }
  }));

  // ---------- one post: statistics + AI analysis ----------
  const statBtn = (id) => el("button", { class: "btn sm", type: "button", text: "Statistika", onclick: () => openPost(id) });
  const MAIN_METRICS = ["reach", "views", "likes", "comments", "saved", "shares", "total_interactions", "replies", "ig_reels_avg_watch_time"];
  const SRC = { generated_image: "AI rasm", generated_video: "AI video", rendered: "Dizayn", upload: "Yuklangan" };
  $("postDlgClose").addEventListener("click", () => $("postDlg").close());
  $("postDlg").addEventListener("click", (e) => { if (e.target === $("postDlg")) $("postDlg").close(); });
  async function openPost(id) {
    const dlg = $("postDlg"), body = $("postDlgBody");
    body.replaceChildren(el("div", { class: "cmd-run" }, el("span", { class: "spin" }), "Instagram'dan yangi raqamlar olinmoqda…"));
    if (!dlg.open) dlg.showModal();
    let d;
    try { d = await api(`/api/v1/analytics/posts/${encodeURIComponent(id)}`); }
    catch (e) { body.replaceChildren(msg("error", e.message)); return; }
    $("postDlgTitle").textContent = `${FMT_LONG[d.format] || d.format} statistikasi`;
    const m = d.metrics || {};
    const num = (k) => (k === "ig_reels_avg_watch_time" ? (m[k] / 1000).toFixed(1) + " s" : fmtNum(Math.round(m[k])));
    const keys = MAIN_METRICS.filter((k) => typeof m[k] === "number");
    const media = d.media && d.media.url
      ? (d.media.kind === "video" ? el("video", { src: d.media.url, controls: "", muted: "", playsinline: "", preload: "metadata", class: "pd-media" }) : el("img", { src: d.media.url, alt: "", class: "pd-media", loading: "lazy" }))
      : el("div", { class: "pd-media pd-none", text: "Media yo'q" });
    const c = d.compare || {};
    const cmpRow = (label, pct, avgText) => {
      if (pct === null || pct === undefined) return null;
      const good = pct >= 100;
      return el("div", { class: "pd-cmp" }, el("span", { text: label }),
        el("span", { class: "track" }, el("i", { class: good ? "up" : "down", style: `width:${Math.min(100, pct / 2)}%` }), el("b", { class: "mid" })),
        el("span", { class: "mono " + (good ? "good" : "bad"), text: `${pct}% ${good ? "▲" : "▼"}` }),
        el("span", { class: "muted", text: avgText }));
    };
    const facts = [
      el("span", { text: fmtDate(d.published_at) }),
      d.autopilot ? el("span", { class: "fmt", text: "agent" }) : null,
      d.media && d.media.source ? el("span", { class: "fmt", text: SRC[d.media.source] || d.media.source }) : null,
      d.quality && d.quality.score ? el("span", { text: `sifat ${d.quality.score}/100` }) : null,
      d.rank ? el("span", { text: `${d.rank.of} ta ichida ${d.rank.place}-o'rin` }) : null,
    ].filter(Boolean);
    const analysisBox = el("div", { class: "pd-ai" });
    renderAnalysis(analysisBox, d.analysis, d.id);
    body.replaceChildren(
      el("div", { class: "pd-grid" },
        media,
        el("div", { class: "pd-main" },
          el("div", { class: "pd-facts" }, ...facts),
          el("div", { class: "pd-topic", text: d.topic }),
          keys.length ? el("div", { class: "an-kpis pd-kpis" }, ...keys.map((k) => el("div", { class: "an-kpi" }, el("div", { class: "l", text: d.labels[k] || k }), el("div", { class: "v", text: num(k) }))),
            d.engagement_rate !== null && d.engagement_rate !== undefined ? el("div", { class: "an-kpi hl" }, el("div", { class: "l", text: "Faollik (ER)" }), el("div", { class: "v", text: d.engagement_rate + "%" })) : null)
            : msg("info", d.age_hours < 1 ? "Instagram statistikasi joylangandan ~1 soat keyin paydo bo'ladi." : "Instagram hali raqam bermadi."),
          (c.reach || c.engagement_rate) ? el("div", {}, el("div", { class: "an-title", text: "O'rtacha natijangizga nisbatan (30 kun)" }),
            cmpRow("Qamrov", c.reach, `o'rtacha ${fmtNum(c.avg_reach)}`), cmpRow("Faollik", c.engagement_rate, `o'rtacha ${c.avg_engagement_rate}%`)) : null,
          d.collected_at ? el("div", { class: "muted small", text: "Yangilangan: " + fmtDate(d.collected_at) }) : null,
          ...(d.notes || []).map((n) => msg("info", n)),
          d.permalink ? el("a", { class: "btn sm", href: d.permalink, target: "_blank", rel: "noopener noreferrer", text: "Instagram'da ochish" }) : null)),
      analysisBox,
      d.caption ? el("details", { class: "pd-cap" }, el("summary", { text: "Caption matni" }), el("div", { text: d.caption })) : "");
  }
  function renderAnalysis(box, a, id) {
    const btn = isAdmin() ? el("button", { class: "btn primary sm", type: "button", text: a ? "Qayta tahlil qilish" : "AI tahlil qilsin", onclick: (ev) => busy(ev.target, "Tahlil qilinmoqda…", async () => {
      try { renderAnalysis(box, await api(`/api/v1/analytics/posts/${encodeURIComponent(id)}/analyze`, { method: "POST" }), id); }
      catch (e) { box.append(msg("error", e.message)); }
    }) }) : null;
    const head = el("div", { class: "pd-ai-head" }, el("h3", { text: "AI tahlil" }), btn);
    if (!a) { box.replaceChildren(head, el("div", { class: "muted", text: "Agent bu postning raqamlarini o'rtacha natijangiz bilan solishtirib, nima ishladi va keyingi safar nima qilish kerakligini aytadi." })); return; }
    const list = (title, items, cls) => items && items.length ? el("div", { class: "pd-list " + cls }, el("div", { class: "an-title", text: title }), el("ul", {}, ...items.map((x) => el("li", { text: x })))) : null;
    box.replaceChildren(head,
      el("div", { class: "pd-verdict" }, el("span", { class: "pd-score " + (a.score >= 70 ? "good" : a.score >= 45 ? "mid" : "bad"), text: a.score }), el("p", { text: a.verdict })),
      el("div", { class: "pd-lists" }, list("Yaxshi tomonlari", a.strengths, "good"), list("Kamchiliklari", a.weaknesses, "bad"), list("Keyingi safar", a.next_steps, "next")),
      a.at ? el("div", { class: "muted small", text: "Tahlil: " + fmtDate(a.at) }) : "");
  }

  // ---------- keys ----------
  const GROUPS = { access: "Kirish — saytga qaysi Google akkauntlar bilan kirish mumkin", ai: "AI — kamida bittasini to'ldiring", media: "Rasm va video — agent o'zi yaratadi. Kalitsiz: Claude obunangiz illyustratsiya chizadi. Ixtiyoriy: OpenAI/Gemini kaliti bilan fotosuratga o'xshash rasm va video", meta: "Meta / Instagram", storage: "Rasm saqlash (ixtiyoriy) — bo'sh qolsa, rasmlar serverning o'zida saqlanadi" };
  loaders.keys = async () => {
    try {
      const data = await api("/api/v1/settings/keys");
      $("redirectUri").textContent = data.meta_redirect_uri;
      const form = $("keysForm"); form.replaceChildren();
      for (const [g, title] of Object.entries(GROUPS)) {
        form.append(el("h3", { text: title }));
        if (g === "access") {
          const env = data.env_admin_emails || [];
          form.append(el("div", { class: "help" },
            env.length ? `Doimiy admin (serverdagi GOOGLE_ADMIN_EMAIL): ${env.join(", ")}. ` : "",
            `Hozir siz ${state.me.email} bilan kirgansiz. Boshqa Google akkaunt bilan kirish uchun uni pastdagi ro'yxatga qo'shib saqlang, keyin yuqoridagi "Akkauntni almashtirish" tugmasini bosing.`));
        }
        for (const f of data.fields.filter((x) => x.group === g)) {
          const status = el("span", { class: "state " + (f.is_set ? "ok" : "no"), text: f.is_set ? (f.source === "site" ? "saqlangan" : f.source === "default" ? "standart" : "server env") : "kiritilmagan" });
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
          if (f.key === "elevenlabs_api_key") {
            const out = el("div", { class: "help" });
            const file = el("input", { type: "file", accept: "audio/*,.m4a,.mp3,.wav,.ogg", id: "voiceSample" });
            form.append(el("div", { class: "cc-check" },
              el("div", { class: "help", text: "O'z ovozingiz: 1–3 daqiqa tinch joyda, oddiy ohangda o'zbekcha gapirib yozib oling (telefon diktofoni yetarli), shu yerga yuklang. Avval ElevenLabs kalitini saqlang." }),
              file,
              el("button", { class: "btn sm", type: "button", onclick: (ev) => busy(ev.target, "Yuklanmoqda…", async () => {
                if (!file.files.length) { out.replaceChildren(msg("error", "Avval audio faylni tanlang")); return; }
                const fd = new FormData(); fd.append("file", file.files[0]);
                try {
                  await api("/api/v1/settings/voice-sample", { method: "POST", body: fd });
                  await loaders.keys();
                  show("keysMsg", "success", "Tayyor: endi Reels sizning ovozingiz bilan chiqadi.");
                } catch (e) { out.replaceChildren(msg("error", e.message)); }
              }) }, "Ovozimni yuklash"), out));
          }
          if (f.key === "claude_code_enabled") {
            const out = el("div", { class: "help" });
            form.append(el("div", { class: "cc-check" },
              el("button", { class: "btn sm", type: "button", onclick: (ev) => busy(ev.target, "Tekshirilmoqda…", async () => {
                try {
                  const r = await api("/api/v1/settings/claude-code/check", { method: "POST" });
                  const ok = r.installed && r.logged_in && r.subscription;
                  out.replaceChildren(msg(ok ? "success" : "error",
                    !r.installed ? (r.detail || "Claude Code topilmadi")
                    : !r.logged_in ? "Claude Code o'rnatilgan, lekin kirilmagan. Terminalda `claude` ni ochib, Pro akkauntingiz bilan kiring."
                    : !r.subscription ? `Claude Code API kaliti bilan kirgan (${r.auth_method}). Obuna hisobidan ishlashi uchun claude.ai akkaunti bilan qayta kiring.`
                    : `Tayyor: Claude Code obunangiz bilan kirgan (${r.auth_method}).`));
                } catch (e) { out.replaceChildren(msg("error", e.message)); }
              }) }, "Claude Code ulanishini tekshirish"), out));
          }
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

  // ---------- templates ----------
  document.querySelectorAll("#chips [data-tpl]").forEach((b) => b.addEventListener("click", () => {
    const t = $("topic");
    t.value = b.dataset.tpl;
    t.dispatchEvent(new Event("input"));
    t.focus();
    const i = t.value.indexOf("…");
    if (i >= 0) t.setSelectionRange(i, i + 1); // cursor lands on the part to fill in
  }));

  // ---------- command palette (Ctrl/Cmd + K) ----------
  function commands() {
    const list = [
      ["Boshqaruv", "sahifa", () => openView("overview")],
      ["Avtopilot", "sahifa", () => openView("autopilot")],
      ["Javoblar — izoh va Direct", "sahifa", () => openView("replies")],
      ["Agent — yangi post", "sahifa", () => { openView("agent"); $("topic").focus(); }],
      ["Postlar va reja", "sahifa", () => openView("posts")],
      ["Instagram akkauntlar", "sahifa", () => openView("accounts")],
    ];
    if (isAdmin()) list.push(["API kalitlar", "sahifa", () => openView("keys")]);
    list.push(
      ["Tungi / kunduzgi rejim", "amal", () => $("themeBtn").click()],
      ["Ma'lumotlarni yangilash", "amal", () => openView(new URLSearchParams(location.search).get("view") || "overview")],
      ["Google akkauntni almashtirish", "amal", () => $("switchBtn").click()],
      ["Chiqish", "amal", () => $("logoutBtn").click()],
    );
    return list;
  }
  let palItems = [], palSel = 0, palReturn = null;
  function renderPalette() {
    const q = $("paletteIn").value.trim().toLowerCase();
    palItems = commands().filter(([t]) => t.toLowerCase().includes(q));
    palSel = Math.min(palSel, Math.max(0, palItems.length - 1));
    $("paletteList").replaceChildren(...(palItems.length ? palItems.map(([t, kind], i) =>
      el("li", { role: "option", "aria-selected": i === palSel ? "true" : "false",
        onmousemove: () => { if (palSel !== i) { palSel = i; renderPalette(); } },
        onclick: () => runPalette(i) }, t, el("small", { text: kind })))
      : [el("li", { class: "none", text: "Hech narsa topilmadi" })]));
  }
  function openPalette() {
    if (!state.me) return;
    palReturn = document.activeElement;
    $("palette").classList.remove("hidden");
    $("paletteIn").value = ""; palSel = 0; renderPalette();
    $("paletteIn").focus();
  }
  function closePalette() {
    $("palette").classList.add("hidden");
    if (palReturn && palReturn.focus) palReturn.focus();
  }
  function runPalette(i) {
    const item = palItems[i];
    closePalette();
    if (item) item[2]();
  }
  $("cmdkBtn").addEventListener("click", openPalette);
  $("paletteIn").addEventListener("input", () => { palSel = 0; renderPalette(); });
  $("palette").addEventListener("click", (e) => { if (e.target === $("palette")) closePalette(); });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); $("palette").classList.contains("hidden") ? openPalette() : closePalette(); return; }
    if ($("palette").classList.contains("hidden")) return;
    if (e.key === "Escape") { e.preventDefault(); closePalette(); }
    else if (e.key === "ArrowDown") { e.preventDefault(); palSel = (palSel + 1) % Math.max(1, palItems.length); renderPalette(); }
    else if (e.key === "ArrowUp") { e.preventDefault(); palSel = (palSel - 1 + palItems.length) % Math.max(1, palItems.length); renderPalette(); }
    else if (e.key === "Enter") { e.preventDefault(); runPalette(palSel); }
  });

  // ---------- boot ----------
  $("logoutBtn").addEventListener("click", async () => {
    try { await api("/api/v1/auth/logout", { method: "POST" }); } finally { location.href = "/"; }
  });
  // Sign out, then go straight to Google's account chooser (prompt=select_account).
  $("switchBtn").addEventListener("click", async () => {
    try { await api("/api/v1/auth/logout", { method: "POST" }); } catch (_) { /* already signed out */ }
    location.href = "/api/v1/auth/google/login";
  });
  (async () => {
    const params = new URLSearchParams(location.search);
    const errorMap = {
      access_denied: "Bu Google hisobiga ruxsat berilmagan. Faqat administrator yoki taklif qilingan hisoblar kira oladi.",
      google_oauth_failed: "Google orqali kirish bajarilmadi. Qayta urinib ko'ring.",
      google_denied: "Google'da kirish bekor qilindi. Qayta urinib ko'ring va akkauntni tanlang.",
      missing_code: "Google javobi to'liq kelmadi. Qayta urinib ko'ring.",
      rate_limited: "Juda ko'p urinish bo'ldi. Bir daqiqadan keyin qayta urinib ko'ring.",
      instagram_denied: "Instagram ulanishi bekor qilindi.",
      state_expired: "Ulanish sessiyasi eskirdi. Qayta urinib ko'ring.",
      meta_not_configured: "Avval API kalitlar → Meta bo'limida «Meta App ID» va «Meta App Secret» ni kiriting.",
    };
    const err = params.get("error");
    const reason = params.get("reason");
    const who = params.get("email");
    const reasonMap = {
      not_invited: `${who || "Bu akkaunt"} ga ruxsat berilmagan. Admin akkaunt bilan kirib, "API kalitlar → Kirish" bo'limiga shu manzilni qo'shing (yoki serverdagi GOOGLE_ADMIN_EMAIL ga yozing) va qayta urinib ko'ring.`,
      removed_from_admins: `${who || "Bu akkaunt"} admin ro'yxatidan olib tashlangan. Ro'yxatdagi akkaunt bilan kiring.`,
      deactivated: `${who || "Bu akkaunt"} o'chirib qo'yilgan. Administratorga murojaat qiling.`,
      email_not_verified: "Bu Google akkauntning email manzili tasdiqlanmagan.",
      google_sub_mismatch: `${who || "Bu email"} boshqa Google akkauntga bog'langan. Avval shu emailga ulangan akkaunt bilan kiring.`,
    };
    const metaMsg = params.get("msg");
    const errText = (reason && reasonMap[reason]) || (err === "meta_not_configured" && metaMsg) || errorMap[err] || (err && metaMsg ? "Instagram ulanmadi: " + metaMsg : "") || (err ? "Xatolik: " + err : "");
    try {
      const me = await api("/api/v1/auth/me");
      state.me = me.user; state.csrf = me.csrf_token;
    } catch (_) {
      $("login").classList.remove("hidden");
      if (err) show("loginMsg", "error", errText);
      return;
    }
    $("app").classList.remove("hidden");
    $("whoName").textContent = state.me.name || state.me.email;
    $("whoAv").textContent = (state.me.name || state.me.email || "?").trim().charAt(0).toUpperCase();
    $("whoRole").textContent = state.me.role;
    if (!isAdmin()) document.querySelectorAll("[data-admin]").forEach((b) => b.classList.add("hidden"));
    if (err) toast("error", errText);
    if (params.get("connected")) toast("success", `${params.get("connected")} ta Instagram akkaunt ulandi`);
    openView(params.get("view") || (params.get("connected") ? "accounts" : "overview"));
    // Keep the live feed and countdowns fresh while the overview is open (every 60 s).
    setInterval(() => {
      if (document.hidden || $("view-overview").classList.contains("hidden")) return;
      Promise.allSettled([api("/api/v1/activity?limit=12"), api("/api/v1/instagram/scheduled")]).then(([f, s]) => {
        renderFeed(f);
        if (s.status === "fulfilled") renderQueue(s.value.items.filter((p) => p.status === "scheduled"), s);
      });
    }, 60000);
  })();
})();
