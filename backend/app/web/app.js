"use strict";
(() => {
  const $ = (id) => document.getElementById(id);
  const state = { me: null, csrf: null, draft: null };

  // ---------- helpers ----------
  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = v;
      else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
      else if (v !== null && v !== undefined && v !== false) node.setAttribute(k, v);
    }
    for (const c of children) if (c !== null && c !== undefined) node.append(c instanceof Node ? c : document.createTextNode(String(c)));
    return node;
  }
  function show(box, kind, text) {
    const target = typeof box === "string" ? $(box) : box;
    target.replaceChildren(text ? el("div", { class: `msg ${kind}`, text }) : "");
  }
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
    STORAGE_UPLOAD_FAILED: "Rasmni saqlab bo'lmadi — S3/R2 sozlamalarini tekshiring",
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
      if (e.details && Array.isArray(e.details.errors)) text += "\n" + e.details.errors.map((x) => `• ${x.loc.slice(1).join(".")}: ${x.msg}`).join("\n");
      const err = new Error(text); err.status = res.status; err.code = e.code; throw err;
    }
    return data;
  }
  async function busy(btn, fn) {
    const old = btn.textContent; btn.disabled = true; btn.textContent = "⏳ " + old.replace(/^\S+\s/, "");
    try { return await fn(); } finally { btn.disabled = false; btn.textContent = old; }
  }

  // ---------- theme ----------
  const savedTheme = (() => { try { return localStorage.getItem("theme"); } catch (_) { return null; } })();
  if (savedTheme) document.documentElement.dataset.theme = savedTheme;
  $("themeBtn").addEventListener("click", () => {
    const cur = document.documentElement.dataset.theme || (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
    const next = cur === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch (_) { /* ignore */ }
  });

  // ---------- tabs ----------
  const loaders = {};
  function openTab(name) {
    if (name === "keys" && state.me.role !== "super_admin") name = "home";
    document.querySelectorAll("nav button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    document.querySelectorAll("section[id^=tab-]").forEach((s) => s.classList.toggle("hidden", s.id !== "tab-" + name));
    const url = new URL(location.href); url.searchParams.set("tab", name);
    history.replaceState(null, "", url.pathname + "?tab=" + name);
    (loaders[name] || (() => {}))();
  }
  document.querySelectorAll("nav button").forEach((b) => b.addEventListener("click", () => openTab(b.dataset.tab)));

  // ---------- home ----------
  loaders.home = async () => {
    try {
      const data = await api("/api/v1/settings/integrations");
      $("integrations").replaceChildren(...data.items.map((i) =>
        el("div", { class: "card", style: "margin:0" },
          el("div", {}, el("b", { text: i.name })),
          el("span", { class: "pill " + (i.connected ? "ok" : "bad"), text: i.connected ? "Ulangan" : "Ulanmagan" }),
          i.key === data.active_llm ? el("span", { class: "pill ok", style: "margin-left:6px", text: "Faol AI" }) : null,
          i.detail ? el("div", { class: "small muted", text: i.detail }) : null)));
    } catch (e) { show("integrations", "error", e.message); }
    try {
      const posts = await api("/api/v1/instagram/posts");
      if (!posts.length) { $("posts").replaceChildren(el("p", { class: "muted", text: "Hali post joylanmagan." })); return; }
      const statusPill = { published: "ok", failed: "bad" };
      $("posts").replaceChildren(el("table", {},
        el("tr", {}, el("th", { text: "Sana" }), el("th", { text: "Akkaunt" }), el("th", { text: "Caption" }), el("th", { text: "Holat" })),
        ...posts.map((p) => el("tr", {},
          el("td", { class: "small", text: new Date(p.created_at).toLocaleString("uz-UZ", { timeZone: "Asia/Tashkent" }) }),
          el("td", { text: "@" + p.username }),
          el("td", { class: "small" }, p.caption, p.error ? el("div", { class: "small", style: "color:var(--bad)", text: p.error }) : null),
          el("td", {}, el("span", { class: "pill " + (statusPill[p.status] || "warn"), text: p.status }),
            p.permalink ? el("div", {}, el("a", { href: p.permalink, target: "_blank", rel: "noopener noreferrer", text: "Ko'rish ↗" })) : null)))));
    } catch (e) { show("posts", "error", e.message); }
  };

  // ---------- accounts ----------
  async function loadAccounts() {
    const accs = await api("/api/v1/instagram/accounts");
    const sel = $("pubAccount");
    sel.replaceChildren(...(accs.length ? accs.map((a) => el("option", { value: a.id, text: "@" + a.username + (a.status !== "connected" ? ` (${a.status})` : "") }))
      : [el("option", { value: "", text: "— avval akkaunt ulang —" })]));
    return accs;
  }
  loaders.accounts = async () => {
    try {
      const accs = await loadAccounts();
      if (!accs.length) { $("accounts").replaceChildren(el("p", { class: "muted", text: "Hali akkaunt ulanmagan." })); return; }
      $("accounts").replaceChildren(el("table", {}, ...accs.map((a) => el("tr", {},
        el("td", {}, a.profile_picture_url ? el("img", { class: "avatar", src: a.profile_picture_url, alt: "" }) : null, el("b", { text: "@" + a.username }), a.name ? el("span", { class: "muted small", text: "  " + a.name }) : null),
        el("td", {}, el("span", { class: "pill " + (a.status === "connected" ? "ok" : "warn"), text: a.status })),
        el("td", {}, el("button", { class: "btn secondary", onclick: (ev) => showInfo(a, ev.target) }, "Statistika")),
        el("td", {}, state.me.role === "super_admin" ? el("button", { class: "btn danger", onclick: () => disconnect(a) }, "Uzish") : null)))));
    } catch (e) { show("accounts", "error", e.message); }
  };
  async function showInfo(a, btn) {
    await busy(btn, async () => {
      try {
        const i = await api(`/api/v1/instagram/accounts/${a.id}/info`);
        const parts = [];
        if (i.followers_count !== undefined) parts.push(`Obunachilar: ${i.followers_count}`);
        if (i.media_count !== undefined) parts.push(`Postlar: ${i.media_count}`);
        show("accMsg", "success", `@${a.username} — ` + (parts.join(" · ") || "Instagram statistikani qaytarmadi"));
      } catch (e) { show("accMsg", "error", e.message); }
    });
  }
  async function disconnect(a) {
    if (!confirm(`@${a.username} akkauntini uzasizmi? Token o'chiriladi.`)) return;
    try { await api(`/api/v1/instagram/accounts/${a.id}`, { method: "DELETE" }); loaders.accounts(); }
    catch (e) { show("accMsg", "error", e.message); }
  }
  $("tokenBtn").addEventListener("click", (ev) => busy(ev.target, async () => {
    const token = $("tokenIn").value.trim();
    if (!token) return show("accMsg", "error", "Token kiriting");
    try {
      const accs = await api("/api/v1/instagram/accounts/token", { method: "POST", body: { access_token: token } });
      $("tokenIn").value = "";
      show("accMsg", "success", "Ulandi: " + accs.map((a) => "@" + a.username).join(", "));
      loaders.accounts();
    } catch (e) { show("accMsg", "error", e.message); }
  }));

  // ---------- create ----------
  loaders.create = async () => { try { await loadAccounts(); } catch (e) { show("pubMsg", "error", e.message); } };
  function updateCounts() {
    const c = $("caption").value;
    $("capCount").textContent = c.length;
    $("tagCount").textContent = (c.match(/#[\p{L}\p{N}_]+/gu) || []).length;
  }
  $("caption").addEventListener("input", updateCounts);
  $("image").addEventListener("change", () => {
    const f = $("image").files[0];
    const img = $("imgPreview");
    if (!f) { img.classList.add("hidden"); return; }
    img.src = URL.createObjectURL(f); img.classList.remove("hidden");
  });
  $("genBtn").addEventListener("click", (ev) => busy(ev.target, async () => {
    const topic = $("topic").value.trim();
    if (topic.length < 3) return show("genMsg", "error", "Mavzuni kiriting (kamida 3 belgi)");
    show("genMsg", "info", "AI ishlamoqda: 29 ta hook baholanmoqda va post yozilmoqda (30–90 soniya)...");
    const brief = {
      topic, language: $("lang").value,
      audience: $("audience").value.trim() || null, goal: $("goal").value.trim() || null,
      facts: $("facts").value.split("\n").map((s) => s.trim()).filter(Boolean).slice(0, 20),
      cta_hint: $("ctaHint").value.trim() || null,
      banned_topics: $("banned").value.split(",").map((s) => s.trim()).filter(Boolean),
    };
    try {
      const r = await api("/api/v1/content/preview", { method: "POST", body: brief });
      state.draft = r;
      $("caption").value = r.draft.caption + "\n\n" + r.draft.hashtags.join(" ");
      $("altText").value = r.draft.alt_text || "";
      updateCounts();
      const issues = r.qc_issues.map((i) => `${i.severity === "error" ? "❌" : "⚠️"} ${i.message}`).join("\n");
      show("genMsg", r.qc_passed ? "success" : "error",
        (r.qc_passed ? "✅ Sifat tekshiruvidan o'tdi" : "Sifat tekshiruvida muammolar bor — captionni tahrirlang") +
        (issues ? "\n" + issues : "") + `\nAI: ${r.provider} / ${r.model} · tokenlar: ${r.input_tokens}+${r.output_tokens}` +
        (r.draft.image_prompt ? `\nRasm uchun g'oya: ${r.draft.image_prompt}` : ""));
      $("hooks").replaceChildren(el("h3", { text: "Eng mos 3 ta hook" }), ...r.top_hooks.map((h) =>
        el("div", { class: "hook" + (h.hook_key === r.selected_hook_key ? " sel" : "") },
          el("span", { class: "score", text: h.score }), " ", el("b", { text: `#${h.rank} ${h.name}` }),
          el("div", { text: h.hook_text }), el("div", { class: "small muted", text: h.rationale }))));
    } catch (e) { show("genMsg", "error", e.message); }
  }));
  $("pubBtn").addEventListener("click", (ev) => {
    const account = $("pubAccount").value;
    const caption = $("caption").value.trim();
    const file = $("image").files[0];
    if (!account) return show("pubMsg", "error", "Instagram akkaunt tanlang (avval ulang)");
    if (!caption) return show("pubMsg", "error", "Caption bo'sh");
    if (!file) return show("pubMsg", "error", "Rasm tanlang");
    if (state.draft && !state.draft.qc_passed && !confirm("Sifat tekshiruvida xatolar bor edi. Baribir joylaysizmi?")) return;
    const accName = $("pubAccount").selectedOptions[0].textContent;
    if (!confirm(`${accName} akkauntiga hozir joylansinmi? Bu haqiqiy Instagram post.`)) return;
    const fd = new FormData();
    fd.append("image", file); fd.append("caption", caption);
    if ($("altText").value.trim()) fd.append("alt_text", $("altText").value.trim());
    fd.append("ai_generated_media", $("aiMedia").checked ? "true" : "false");
    if ($("topic").value.trim()) fd.append("topic", $("topic").value.trim());
    busy(ev.target, async () => {
      show("pubMsg", "info", "Joylanmoqda: rasm yuklanmoqda → Instagram qayta ishlamoqda → nashr...");
      try {
        const r = await api(`/api/v1/instagram/accounts/${account}/publish`, { method: "POST", body: fd });
        const box = $("pubMsg");
        box.replaceChildren(el("div", { class: "msg success" }, "✅ Instagram'ga joylandi! " + (r.cropped ? "(rasm nisbatga moslab kesildi) " : ""),
          r.permalink ? el("a", { href: r.permalink, target: "_blank", rel: "noopener noreferrer", text: "Postni ochish ↗" }) : `Media ID: ${r.ig_media_id}`));
      } catch (e) { show("pubMsg", "error", e.message); }
    });
  });

  // ---------- keys ----------
  const GROUPS = { ai: "AI (kamida bittasini to'ldiring)", meta: "Meta / Instagram", storage: "Rasm saqlash (Cloudflare R2 / S3)" };
  loaders.keys = async () => {
    try {
      const data = await api("/api/v1/settings/keys");
      $("redirectUri").textContent = data.meta_redirect_uri;
      const form = $("keysForm"); form.replaceChildren();
      for (const [g, title] of Object.entries(GROUPS)) {
        form.append(el("h3", { text: title }));
        for (const f of data.fields.filter((x) => x.group === g)) {
          const status = f.is_set ? el("span", { class: "pill ok", text: f.source === "site" ? "saytda saqlangan" : "Railway'dan" }) : el("span", { class: "pill bad", text: "kiritilmagan" });
          let input;
          if (f.choices) {
            input = el("select", { "data-key": f.key }, ...f.choices.map((c) => el("option", { value: c, text: c, selected: (f.value || "auto") === c ? "selected" : null })));
          } else {
            input = el("input", { "data-key": f.key, type: f.secret ? "password" : "text", autocomplete: "off",
              placeholder: f.secret ? (f.is_set ? "•••••• o'rnatilgan (yangilash uchun kiriting)" : "kiriting") : (f.help || "") });
            if (!f.secret && f.value) input.value = f.value;
            input.dataset.original = f.secret ? "" : (f.value || "");
          }
          const clear = f.source === "site" ? el("button", { class: "btn secondary small", type: "button", style: "padding:4px 10px", onclick: () => saveKeys({ [f.key]: null }) }, "o'chirish") : null;
          form.append(el("label", {}, f.label + " ", status, " ", clear), input, f.help ? el("div", { class: "small muted", text: f.help }) : null);
        }
      }
    } catch (e) { show("keysMsg", "error", e.message); }
  };
  async function saveKeys(values) {
    try {
      await api("/api/v1/settings/keys", { method: "PUT", body: { values } });
      show("keysMsg", "success", "Saqlandi ✅");
      loaders.keys();
    } catch (e) { show("keysMsg", "error", e.message); }
  }
  $("saveKeysBtn").addEventListener("click", (ev) => busy(ev.target, async () => {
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
      access_denied: "Bu Google hisobiga ruxsat berilmagan. Faqat GOOGLE_ADMIN_EMAIL yoki taklif qilingan hisoblar kira oladi.",
      google_oauth_failed: "Google login bajarilmadi, qayta urinib ko'ring.",
      instagram_denied: "Instagram ulanishi bekor qilindi.",
      state_expired: "Ulanish sessiyasi eskirdi, qayta urinib ko'ring.",
      meta_not_configured: "Avval Kalitlar sahifasida Meta sozlamalarini kiriting.",
    };
    const err = params.get("error");
    if (err) show("globalMsg", "error", errorMap[err] || ("Xatolik: " + err));
    if (params.get("connected")) show("globalMsg", "success", `✅ ${params.get("connected")} ta Instagram akkaunt ulandi`);
    try {
      const me = await api("/api/v1/auth/me");
      state.me = me.user; state.csrf = me.csrf_token;
    } catch (e) {
      $("login").classList.remove("hidden");
      return;
    }
    $("who").textContent = state.me.email + " · " + state.me.role;
    $("nav").classList.remove("hidden"); $("logoutBtn").classList.remove("hidden");
    if (state.me.role !== "super_admin") document.querySelectorAll("[data-admin]").forEach((b) => b.classList.add("hidden"));
    openTab(params.get("tab") || "home");
  })();
})();
