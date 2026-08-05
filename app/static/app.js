/* PassHolder — SPA istemci mantığı (vanilla JS, build adımı yok). */
"use strict";

// ---------------- Durum ----------------
const state = {
  token: null,
  entries: [],
  tags: [],
  activeTag: "",
  query: "",
  selectedId: null,
  settings: { auto_lock_seconds: 300, clipboard_clear_seconds: 20 },
  revealTimers: {},     // detay parolası için
  clipboardTimer: null,
  clipboardCountdown: null,
  inactivityTimer: null,
  lockTicker: null,
};

// ---------------- Kısayollar / yardımcılar ----------------
const $ = (id) => document.getElementById(id);
const el = (sel, root = document) => root.querySelector(sel);
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
  ));
}

function toast(msg, type = "") {
  const t = $("toast");
  t.textContent = msg;
  t.className = "toast" + (type ? " " + type : "");
  t.hidden = false;
  clearTimeout(t._timer);
  t._timer = setTimeout(() => { t.hidden = true; }, 3200);
}

// Ortak API çağrısı; token'ı başlıkta gönderir, 401'de kilit ekranına döner.
async function api(path, opts = {}) {
  const headers = Object.assign({ "Content-Type": "application/json" }, opts.headers || {});
  if (state.token) headers["X-Session-Token"] = state.token;
  const res = await fetch(path, Object.assign({}, opts, { headers }));
  if (res.status === 401 && state.token) {
    // Oturum kilitlendi (otomatik kilit veya geçersiz token)
    lockUI("Oturum zaman aşımına uğradı. Lütfen tekrar giriş yapın.");
    throw new Error("locked");
  }
  let data = null;
  try { data = await res.json(); } catch (_) { data = null; }
  if (!res.ok) {
    const detail = (data && data.detail) || "Bilinmeyen bir hata oluştu.";
    throw new Error(detail);
  }
  return data;
}

// ---------------- Parola gücü ----------------
function strength(pw) {
  if (!pw) return { score: 0, label: "" };
  let pool = 0;
  if (/[a-z]/.test(pw)) pool += 26;
  if (/[A-Z]/.test(pw)) pool += 26;
  if (/[0-9]/.test(pw)) pool += 10;
  if (/[^a-zA-Z0-9]/.test(pw)) pool += 30;
  const entropy = pw.length * Math.log2(pool || 1);
  let score = 0;
  if (entropy >= 35) score = 1;
  if (entropy >= 55) score = 2;
  if (entropy >= 75) score = 3;
  if (entropy >= 100) score = 4;
  const labels = ["Çok zayıf", "Zayıf", "Orta", "Güçlü", "Çok güçlü"];
  return { score, label: labels[score], entropy };
}
function paintStrength(pw, barEl, labelEl) {
  const { score, label } = strength(pw);
  const colors = ["#ff6b6b", "#ff9f43", "#fbbf24", "#4ade80", "#22c55e"];
  barEl.style.width = pw ? ((score + 1) * 20) + "%" : "0";
  barEl.style.background = colors[score];
  labelEl.textContent = pw ? label : "";
}

// ---------------- Başlangıç ----------------
async function boot() {
  const s = await api("/api/status");
  if (!s.initialized) return showGate("setup");
  if (!s.unlocked) return showGate("unlock");
  // Sunucu açık ama token yok (ör. sayfa yenilendi) -> tekrar kilit aç iste.
  showGate("unlock");
}

function showGate(mode) {
  $("app").hidden = true;
  $("gate").hidden = false;
  $("setupForm").hidden = mode !== "setup";
  $("unlockForm").hidden = mode !== "unlock";
  stopTimers();
  if (mode === "setup") setTimeout(() => $("setupPw").focus(), 50);
  else setTimeout(() => $("unlockPw").focus(), 50);
}

function lockUI(message) {
  state.token = null;
  state.selectedId = null;
  clearClipboardTimer(true);
  showGate("unlock");
  if (message) { $("unlockErr").textContent = message; }
}

// ---------------- Kurulum ----------------
$("setupPw").addEventListener("input", (e) =>
  paintStrength(e.target.value, $("setupStrengthBar"), $("setupStrengthLabel")));

$("setupBtn").addEventListener("click", doSetup);
$("setupPw2").addEventListener("keydown", (e) => { if (e.key === "Enter") doSetup(); });

async function doSetup() {
  const pw = $("setupPw").value;
  const pw2 = $("setupPw2").value;
  const err = $("setupErr");
  err.textContent = "";
  if (pw.length < 8) { err.textContent = "Master parola en az 8 karakter olmalıdır."; return; }
  if (pw !== pw2) { err.textContent = "Parolalar eşleşmiyor."; return; }
  try {
    const r = await api("/api/setup", { method: "POST", body: JSON.stringify({ password: pw }) });
    state.token = r.token;
    $("setupPw").value = $("setupPw2").value = "";
    await enterApp();
    toast("Kasa oluşturuldu.", "ok");
  } catch (e) { err.textContent = e.message; }
}

// ---------------- Kilit açma ----------------
$("unlockBtn").addEventListener("click", doUnlock);
$("unlockPw").addEventListener("keydown", (e) => { if (e.key === "Enter") doUnlock(); });

async function doUnlock() {
  const pw = $("unlockPw").value;
  const err = $("unlockErr");
  err.textContent = "";
  if (!pw) { err.textContent = "Lütfen master parolanızı girin."; return; }
  try {
    const r = await api("/api/unlock", { method: "POST", body: JSON.stringify({ password: pw }) });
    state.token = r.token;
    $("unlockPw").value = "";
    await enterApp();
  } catch (e) { err.textContent = e.message; }
}

// Göster/gizle düğmeleri (kilit ekranı)
document.querySelectorAll("[data-toggle]").forEach((b) => {
  b.addEventListener("click", () => {
    const inp = $(b.dataset.toggle);
    inp.type = inp.type === "password" ? "text" : "password";
  });
});

// ---------------- Uygulamaya giriş ----------------
async function enterApp() {
  $("gate").hidden = true;
  $("app").hidden = false;
  state.settings = await api("/api/settings");
  await refreshAll();
  startTimers();
}

async function refreshAll() {
  await Promise.all([loadTags(), loadEntries()]);
}

async function loadTags() {
  state.tags = await api("/api/tags");
  renderTags();
}

async function loadEntries() {
  const params = new URLSearchParams();
  if (state.query) params.set("query", state.query);
  if (state.activeTag) params.set("tag", state.activeTag);
  state.entries = await api("/api/entries?" + params.toString());
  renderList();
}

// ---------------- Etiketler (sol) ----------------
function renderTags() {
  const nav = $("tagNav");
  const total = state.entries.length;
  let html = tagButton("", "Tüm Kayıtlar", null, state.activeTag === "");
  for (const t of state.tags) {
    html += tagButton(t.tag, t.tag, t.count, state.activeTag === t.tag);
  }
  nav.innerHTML = html;
  nav.querySelectorAll(".tag-item").forEach((b) => {
    b.addEventListener("click", () => {
      state.activeTag = b.dataset.tag;
      loadEntries().then(renderTags);
    });
  });
}
function tagButton(tag, label, count, active) {
  return `<button class="tag-item ${active ? "active" : ""}" data-tag="${esc(tag)}">
    <span class="dot"></span><span class="tlabel">${esc(label)}</span>
    ${count != null ? `<span class="count">${count}</span>` : ""}
  </button>`;
}

// ---------------- Liste (orta) ----------------
function renderList() {
  const box = $("entryList");
  if (!state.entries.length) {
    box.innerHTML = `<div class="list-empty">${state.query || state.activeTag ? "Eşleşen kayıt bulunamadı." : "Henüz kayıt yok. “Yeni” ile ekleyin."}</div>`;
    return;
  }
  box.innerHTML = state.entries.map((e) => `
    <div class="entry-card ${e.id === state.selectedId ? "active" : ""}" data-id="${esc(e.id)}">
      <div class="entry-title">${esc(e.title || "(başlıksız)")}</div>
      <div class="entry-sub">${esc(e.username || e.url || "—")}</div>
      ${e.tags.length ? `<div class="entry-tags">${e.tags.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : ""}
    </div>`).join("");
  box.querySelectorAll(".entry-card").forEach((c) =>
    c.addEventListener("click", () => selectEntry(c.dataset.id)));
}

// ---------------- Detay (sağ) ----------------
async function selectEntry(id) {
  state.selectedId = id;
  renderList();
  clearRevealTimers();
  let e;
  try { e = await api("/api/entries/" + encodeURIComponent(id)); }
  catch (err) { toast(err.message, "err"); return; }
  const urlHtml = e.url
    ? (/^https?:\/\//i.test(e.url)
        ? `<a href="${esc(e.url)}" target="_blank" rel="noopener noreferrer">${esc(e.url)}</a>`
        : esc(e.url))
    : '<span class="muted">—</span>';

  $("detailEmpty").hidden = true;
  const c = $("detailContent");
  c.hidden = false;
  c.innerHTML = `
    <div class="detail-head-row">
      <div>
        <h2 class="detail-title">${esc(e.title || "(başlıksız)")}</h2>
        ${e.tags.length ? `<div class="entry-tags">${e.tags.map((t) => `<span class="chip">${esc(t)}</span>`).join("")}</div>` : ""}
      </div>
      <div class="detail-actions">
        <button class="btn ghost" id="editBtn" type="button">Düzenle</button>
        <button class="btn danger" id="delBtn" type="button">Sil</button>
      </div>
    </div>

    ${field("Kullanıcı adı / E-posta", e.username
        ? `<span class="val">${esc(e.username)}</span>${copyBtn("username")}`
        : '<span class="val muted">—</span>')}

    <div class="dfield">
      <div class="dfield-label">Parola</div>
      <div class="dfield-value mono">
        <span class="val" id="pwVal">${e.has_password ? "•".repeat(Math.min(e.password_length, 24)) : '<span class="muted">—</span>'}</span>
        ${e.has_password ? `
          <button class="mini-btn" id="revealBtn" title="Göster/Gizle" type="button">
            <svg viewBox="0 0 24 24"><path d="M12 5c-7 0-10 7-10 7s3 7 10 7 10-7 10-7-3-7-10-7zm0 11a4 4 0 1 1 0-8 4 4 0 0 1 0 8zm0-2a2 2 0 1 0 0-4 2 2 0 0 0 0 4z"/></svg>
          </button>
          <button class="mini-btn" id="copyPwBtn" title="Kopyala" type="button">
            <svg viewBox="0 0 24 24"><path d="M16 1H4a2 2 0 0 0-2 2v12h2V3h12V1zm3 4H8a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2zm0 16H8V7h11v14z"/></svg>
          </button>
          <span class="copy-countdown" id="pwCountdown"></span>
        ` : ""}
      </div>
    </div>

    ${field("URL", urlHtml + (e.url ? copyBtn("url") : ""))}
    ${field("Notlar", e.notes ? `<span class="val detail-notes">${esc(e.notes)}</span>` : '<span class="val muted">—</span>')}

    <div class="detail-meta">
      <span>Oluşturma: ${fmtDate(e.created_at)}</span>
      <span>Son güncelleme: ${fmtDate(e.updated_at)}</span>
    </div>`;

  // olay bağlama
  el("#editBtn", c).addEventListener("click", () => openEntryModal(e.id));
  el("#delBtn", c).addEventListener("click", () => deleteEntry(e.id, e.title));
  const copyU = el('[data-copy="username"]', c);
  if (copyU) copyU.addEventListener("click", () => copyText(e.username, "Kullanıcı adı kopyalandı."));
  const copyUrl = el('[data-copy="url"]', c);
  if (copyUrl) copyUrl.addEventListener("click", () => copyText(e.url, "URL kopyalandı."));

  if (e.has_password) {
    el("#revealBtn", c).addEventListener("click", () => toggleReveal(e.id));
    el("#copyPwBtn", c).addEventListener("click", () => copyPassword(e.id));
  }
}

function field(label, inner) {
  return `<div class="dfield"><div class="dfield-label">${esc(label)}</div>
    <div class="dfield-value">${inner}</div></div>`;
}
function copyBtn(kind) {
  return `<button class="mini-btn" data-copy="${kind}" title="Kopyala" type="button">
    <svg viewBox="0 0 24 24"><path d="M16 1H4a2 2 0 0 0-2 2v12h2V3h12V1zm3 4H8a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2zm0 16H8V7h11v14z"/></svg>
  </button>`;
}
function fmtDate(iso) {
  try { return new Date(iso).toLocaleString("tr-TR"); } catch { return iso; }
}

// Parolayı göster/gizle (detayda)
async function toggleReveal(id) {
  const val = $("pwVal");
  if (val.dataset.revealed === "1") { maskPassword(); return; }
  try {
    const r = await api("/api/entries/" + encodeURIComponent(id) + "/password");
    val.textContent = r.password;
    val.dataset.revealed = "1";
    // 30 sn sonra otomatik gizle (ekranda düz metin kalmasın)
    clearRevealTimers();
    state.revealTimers.t = setTimeout(maskPassword, 30000);
  } catch (e) { toast(e.message, "err"); }
}
function maskPassword() {
  const val = $("pwVal");
  if (!val) return;
  const len = (val.textContent || "").length;
  val.textContent = "•".repeat(Math.min(len || 8, 24));
  val.dataset.revealed = "0";
  clearRevealTimers();
}
function clearRevealTimers() {
  if (state.revealTimers.t) { clearTimeout(state.revealTimers.t); state.revealTimers.t = null; }
}

// ---------------- Pano (clipboard) ----------------
async function copyPassword(id) {
  try {
    const r = await api("/api/entries/" + encodeURIComponent(id) + "/password");
    await copyText(r.password, "Parola kopyalandı.", true);
  } catch (e) { toast(e.message, "err"); }
}

async function copyText(text, okMsg, isPassword = false) {
  try {
    await navigator.clipboard.writeText(text);
  } catch (_) {
    toast("Panoya kopyalanamadı (tarayıcı izni gerekli olabilir).", "err");
    return;
  }
  toast(okMsg, "ok");
  if (isPassword) startClipboardClear(text);
}

// Parola 20 sn sonra panodan silinir; geri sayım gösterilir.
function startClipboardClear(copiedValue) {
  clearClipboardTimer();
  let remaining = state.settings.clipboard_clear_seconds || 20;
  const cd = $("pwCountdown");
  const paint = () => { if (cd) cd.textContent = `Pano ${remaining} sn sonra temizlenecek`; };
  paint();
  state.clipboardCountdown = setInterval(() => {
    remaining -= 1;
    if (remaining <= 0) { paint(); return; }
    paint();
  }, 1000);
  state.clipboardTimer = setTimeout(async () => {
    try {
      // Yalnızca hâlâ bizim değerimiz duruyorsa temizle (mümkünse).
      let cur = null;
      try { cur = await navigator.clipboard.readText(); } catch (_) { cur = null; }
      if (cur === null || cur === copiedValue) {
        await navigator.clipboard.writeText("");
      }
    } catch (_) { /* sessiz geç */ }
    clearClipboardTimer(true);
    if (cd) { cd.textContent = "Pano temizlendi."; setTimeout(() => { if (cd) cd.textContent = ""; }, 2500); }
  }, (state.settings.clipboard_clear_seconds || 20) * 1000);
}
function clearClipboardTimer(silent) {
  if (state.clipboardTimer) { clearTimeout(state.clipboardTimer); state.clipboardTimer = null; }
  if (state.clipboardCountdown) { clearInterval(state.clipboardCountdown); state.clipboardCountdown = null; }
  if (silent) { const cd = $("pwCountdown"); if (cd) cd.textContent = ""; }
}

// ---------------- Kayıt oluştur / düzenle ----------------
function openEntryModal(id = null) {
  const editing = !!id;
  const e = editing ? state.entries.find((x) => x.id === id) : null;
  openModal(`
    <div class="modal-head">
      <h2>${editing ? "Kaydı Düzenle" : "Yeni Kayıt"}</h2>
      <button class="close-x" data-close type="button">&times;</button>
    </div>
    <div class="modal-body">
      <div class="field"><label>Başlık</label><input id="mTitle" type="text" placeholder="ör. GitHub — kişisel" /></div>
      <div class="field"><label>Kullanıcı adı / E-posta</label><input id="mUser" type="text" autocomplete="off" /></div>
      <div class="field">
        <label>Parola</label>
        <div class="gen-inline">
          <div class="pw-row" style="flex:1">
            <input id="mPass" type="password" autocomplete="new-password" />
            <button class="icon-btn" id="mPassToggle" type="button" title="Göster/Gizle">
              <svg viewBox="0 0 24 24"><path d="M12 5c-7 0-10 7-10 7s3 7 10 7 10-7 10-7-3-7-10-7zm0 11a4 4 0 1 1 0-8 4 4 0 0 1 0 8zm0-2a2 2 0 1 0 0-4 2 2 0 0 0 0 4z"/></svg>
            </button>
          </div>
          <button class="btn" id="mGenBtn" type="button" title="Üret">Üret</button>
        </div>
        <div class="strength"><div class="strength-bar" id="mStrengthBar"></div></div>
        <div class="strength-label" id="mStrengthLabel"></div>
      </div>
      <div class="field"><label>URL</label><input id="mUrl" type="text" placeholder="https://…" /></div>
      <div class="field"><label>Etiketler (virgülle ayırın)</label><input id="mTags" type="text" placeholder="github, kişisel" /></div>
      <div class="field"><label>Notlar</label><textarea id="mNotes"></textarea></div>
    </div>
    <div class="modal-foot">
      <button class="btn ghost" data-close type="button">İptal</button>
      <button class="btn primary" id="mSave" type="button">${editing ? "Kaydet" : "Oluştur"}</button>
    </div>
  `);

  // düzenleme ise mevcut değerleri doldur (parola dahil - sunucudan çek)
  if (editing) {
    $("mTitle").value = e.title || "";
    $("mUser").value = e.username || "";
    $("mUrl").value = e.url || "";
    $("mTags").value = (e.tags || []).join(", ");
    $("mNotes").value = e.notes || "";
    if (e.has_password) {
      api("/api/entries/" + encodeURIComponent(id) + "/password")
        .then((r) => { $("mPass").value = r.password; refreshMStrength(); })
        .catch(() => {});
    }
  }

  const refreshMStrength = () => paintStrength($("mPass").value, $("mStrengthBar"), $("mStrengthLabel"));
  $("mPass").addEventListener("input", refreshMStrength);
  $("mPassToggle").addEventListener("click", () => {
    const p = $("mPass"); p.type = p.type === "password" ? "text" : "password";
  });
  $("mGenBtn").addEventListener("click", () => openGenerator((pw) => {
    $("mPass").value = pw; refreshMStrength();
  }));
  $("mSave").addEventListener("click", () => saveEntry(id));
  setTimeout(() => $("mTitle").focus(), 60);
}

async function saveEntry(id) {
  const body = {
    title: $("mTitle").value.trim(),
    username: $("mUser").value.trim(),
    password: $("mPass").value,
    url: $("mUrl").value.trim(),
    notes: $("mNotes").value,
    tags: $("mTags").value.split(",").map((t) => t.trim()).filter(Boolean),
  };
  if (!body.title && !body.username && !body.password) {
    toast("En azından bir başlık girin.", "err"); return;
  }
  try {
    let newId = id;
    if (id) {
      await api("/api/entries/" + encodeURIComponent(id), { method: "PUT", body: JSON.stringify(body) });
    } else {
      const r = await api("/api/entries", { method: "POST", body: JSON.stringify(body) });
      newId = r.id;
    }
    // parolayı bellekten temizle
    $("mPass").value = "";
    closeModal();
    await refreshAll();
    if (newId) selectEntry(newId);
    toast(id ? "Kayıt güncellendi." : "Kayıt eklendi.", "ok");
  } catch (e) { toast(e.message, "err"); }
}

async function deleteEntry(id, title) {
  if (!confirm(`"${title || "(başlıksız)"}" kaydını silmek istediğinize emin misiniz? Bu işlem geri alınamaz.`)) return;
  try {
    await api("/api/entries/" + encodeURIComponent(id), { method: "DELETE" });
    state.selectedId = null;
    $("detailContent").hidden = true;
    $("detailEmpty").hidden = false;
    await refreshAll();
    toast("Kayıt silindi.", "ok");
  } catch (e) { toast(e.message, "err"); }
}

// ---------------- Parola üretici ----------------
function openGenerator(onUse) {
  openModal(`
    <div class="modal-head">
      <h2>Parola Üretici</h2>
      <button class="close-x" data-close type="button">&times;</button>
    </div>
    <div class="modal-body">
      <div class="field">
        <label>Uzunluk</label>
        <div class="range-row">
          <input id="gLen" type="range" min="8" max="64" value="20" />
          <span class="range-val" id="gLenVal">20</span>
        </div>
      </div>
      <div class="opt-grid">
        <label class="checkbox"><input type="checkbox" id="gLower" checked /> Küçük harf (a-z)</label>
        <label class="checkbox"><input type="checkbox" id="gUpper" checked /> Büyük harf (A-Z)</label>
        <label class="checkbox"><input type="checkbox" id="gDigits" checked /> Rakam (0-9)</label>
        <label class="checkbox"><input type="checkbox" id="gSymbols" checked /> Sembol (!@#…)</label>
      </div>
      <label class="checkbox"><input type="checkbox" id="gSimilar" /> Benzer karakterleri hariç tut (l 1 I O 0 …)</label>
      <div class="gen-out" style="margin-top:16px">
        <input id="gOut" type="text" readonly />
        <button class="icon-btn" id="gCopy" type="button" title="Kopyala">
          <svg viewBox="0 0 24 24"><path d="M16 1H4a2 2 0 0 0-2 2v12h2V3h12V1zm3 4H8a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2z"/></svg>
        </button>
      </div>
      <div class="strength" style="margin-top:8px"><div class="strength-bar" id="gStrengthBar"></div></div>
      <div class="strength-label" id="gStrengthLabel"></div>
    </div>
    <div class="modal-foot">
      <button class="btn" id="gRegen" type="button">Yeniden Üret</button>
      ${onUse ? '<button class="btn primary" id="gUse" type="button">Bu Parolayı Kullan</button>' : ""}
    </div>
  `);

  const gen = async () => {
    const body = {
      length: parseInt($("gLen").value, 10),
      lowercase: $("gLower").checked, uppercase: $("gUpper").checked,
      digits: $("gDigits").checked, symbols: $("gSymbols").checked,
      exclude_similar: $("gSimilar").checked,
    };
    if (!body.lowercase && !body.uppercase && !body.digits && !body.symbols) {
      toast("En az bir karakter seti seçin.", "err"); return;
    }
    try {
      const r = await api("/api/generate-password", { method: "POST", body: JSON.stringify(body) });
      $("gOut").value = r.password;
      paintStrength(r.password, $("gStrengthBar"), $("gStrengthLabel"));
    } catch (e) { toast(e.message, "err"); }
  };
  $("gLen").addEventListener("input", () => { $("gLenVal").textContent = $("gLen").value; gen(); });
  ["gLower", "gUpper", "gDigits", "gSymbols", "gSimilar"].forEach((id) =>
    $(id).addEventListener("change", gen));
  $("gRegen").addEventListener("click", gen);
  $("gCopy").addEventListener("click", () => copyText($("gOut").value, "Kopyalandı.", true));
  if (onUse) $("gUse").addEventListener("click", () => { onUse($("gOut").value); closeModal(); });
  gen();
}

// ---------------- Ayarlar ----------------
function openSettings() {
  const s = state.settings;
  openModal(`
    <div class="modal-head"><h2>Ayarlar</h2><button class="close-x" data-close type="button">&times;</button></div>
    <div class="modal-body">
      <div class="field">
        <label>Otomatik kilit süresi (dakika)</label>
        <input id="sLock" type="number" min="0.5" step="0.5" value="${(s.auto_lock_seconds / 60)}" />
        <div class="hint">Bu süre boyunca işlem yapılmazsa kasa kilitlenir ve anahtar bellekten silinir.</div>
      </div>
      <div class="field">
        <label>Pano temizleme süresi (saniye)</label>
        <input id="sClip" type="number" min="5" max="300" step="1" value="${s.clipboard_clear_seconds}" />
        <div class="hint">Kopyalanan parola bu süre sonunda panodan otomatik silinir.</div>
      </div>
    </div>
    <div class="modal-foot">
      <button class="btn ghost" data-close type="button">İptal</button>
      <button class="btn primary" id="sSave" type="button">Kaydet</button>
    </div>
  `);
  $("sSave").addEventListener("click", async () => {
    const body = {
      auto_lock_seconds: Math.round(parseFloat($("sLock").value) * 60),
      clipboard_clear_seconds: parseInt($("sClip").value, 10),
    };
    try {
      state.settings = await api("/api/settings", { method: "PUT", body: JSON.stringify(body) });
      closeModal();
      restartInactivity();
      toast("Ayarlar kaydedildi.", "ok");
    } catch (e) { toast(e.message, "err"); }
  });
}

// ---------------- Yedekleme / geri yükleme ----------------
function openBackup() {
  openModal(`
    <div class="modal-head"><h2>Yedekle / Geri Yükle</h2><button class="close-x" data-close type="button">&times;</button></div>
    <div class="modal-body">
      <div class="field">
        <label>Şifreli Yedek Al</label>
        <p class="muted">Kasanızın tamamını şifreli bir dosya olarak indirir. Yedek yalnızca mevcut master parolanızla açılabilir.</p>
        <button class="btn primary" id="bExport" type="button" style="margin-top:8px">Yedeği İndir (.phbackup)</button>
      </div>
      <hr style="border:none;border-top:1px solid var(--border-soft);margin:20px 0" />
      <div class="field">
        <label>Yedekten Geri Yükle</label>
        <p class="muted">Bir yedek dosyası seçin ve o yedeğin master parolasını girin. <strong>Bu işlem mevcut kasanın üzerine yazar.</strong></p>
        <input id="bFile" type="file" accept=".phbackup,.json,application/json" style="margin-top:8px" />
        <div class="field" style="margin-top:10px">
          <label>Yedeğin master parolası</label>
          <input id="bPass" type="password" autocomplete="off" />
        </div>
        <button class="btn danger" id="bImport" type="button">Geri Yükle</button>
      </div>
    </div>
  `);

  $("bExport").addEventListener("click", async () => {
    try {
      const data = await api("/api/backup");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const a = document.createElement("a");
      const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, "-");
      a.href = URL.createObjectURL(blob);
      a.download = `passholder-${stamp}.phbackup`;
      a.click();
      URL.revokeObjectURL(a.href);
      toast("Yedek indirildi.", "ok");
    } catch (e) { toast(e.message, "err"); }
  });

  $("bImport").addEventListener("click", async () => {
    const file = $("bFile").files[0];
    const pass = $("bPass").value;
    if (!file) { toast("Lütfen bir yedek dosyası seçin.", "err"); return; }
    if (!pass) { toast("Yedeğin master parolasını girin.", "err"); return; }
    if (!confirm("Mevcut kasanın üzerine yazılacak. Devam edilsin mi?")) return;
    try {
      const text = await file.text();
      const backup = JSON.parse(text);
      await api("/api/restore", { method: "POST", body: JSON.stringify({ backup, password: pass }) });
      closeModal();
      lockUI("Geri yükleme başarılı. Lütfen yedeğin parolasıyla giriş yapın.");
      toast("Geri yükleme tamamlandı.", "ok");
    } catch (e) { toast(e.message, "err"); }
  });
}

// ---------------- Sağlık paneli ----------------
async function openHealth() {
  let h;
  try { h = await api("/api/health"); } catch (e) { toast(e.message, "err"); return; }
  const weakList = h.weak.length
    ? h.weak.map((w) => `<div class="health-item"><span>${esc(w.title)}</span><span class="badge bad">${w.length} karakter</span></div>`).join("")
    : '<div class="muted" style="padding:8px 0">Zayıf parola yok. 👍</div>'.replace("👍", "");
  const reusedList = h.reused.length
    ? h.reused.map((r) => `<div class="health-item"><span>${r.titles.map(esc).join(", ")}</span><span class="badge warn">${r.count}× tekrar</span></div>`).join("")
    : '<div class="muted" style="padding:8px 0">Tekrar kullanılan parola yok.</div>';
  openModal(`
    <div class="modal-head"><h2>Sağlık Paneli</h2><button class="close-x" data-close type="button">&times;</button></div>
    <div class="modal-body">
      <div class="health-grid">
        <div class="health-card"><div class="health-num">${h.total}</div><div class="health-lbl">Toplam kayıt</div></div>
        <div class="health-card"><div class="health-num ${h.weak_count ? "warn" : "ok"}">${h.weak_count}</div><div class="health-lbl">Zayıf parola</div></div>
        <div class="health-card"><div class="health-num ${h.reused_count ? "bad" : "ok"}">${h.reused_count}</div><div class="health-lbl">Tekrar kullanım</div></div>
      </div>
      <div class="health-section-title">Zayıf parolalar (12 karakterden kısa ya da düşük çeşitlilik)</div>
      <div class="health-list">${weakList}</div>
      <div class="health-section-title">Tekrar kullanılan parolalar</div>
      <div class="health-list">${reusedList}</div>
    </div>
  `);
}

// ---------------- Modal altyapısı ----------------
function openModal(html) {
  const root = $("modalRoot");
  root.innerHTML = `<div class="modal">${html}</div>`;
  root.hidden = false;
  root.querySelectorAll("[data-close]").forEach((b) => b.addEventListener("click", closeModal));
  root.addEventListener("mousedown", onBackdrop);
}
function onBackdrop(e) { if (e.target.id === "modalRoot") closeModal(); }
function closeModal() {
  const root = $("modalRoot");
  root.hidden = true;
  root.innerHTML = "";
  root.removeEventListener("mousedown", onBackdrop);
}
function modalOpen() { return !$("modalRoot").hidden; }

// ---------------- Kilit / etkinlik zamanlayıcıları ----------------
function startTimers() {
  restartInactivity();
  // Sunucu ile senkron kalan geri sayım göstergesi
  state.lockTicker = setInterval(async () => {
    try {
      const s = await api("/api/session");
      const sec = s.seconds_until_lock;
      const m = Math.floor(sec / 60), ss = sec % 60;
      $("lockTimer").textContent = sec > 0 ? `${m}:${String(ss).padStart(2, "0")}` : "";
    } catch (_) { /* 401 zaten kilit ekranına götürür */ }
  }, 5000);
}
function stopTimers() {
  if (state.inactivityTimer) clearTimeout(state.inactivityTimer);
  if (state.lockTicker) clearInterval(state.lockTicker);
  clearClipboardTimer(true);
  clearRevealTimers();
}
// İstemci tarafı: kullanıcı hareketsizse sunucuya kilitleme isteği gönder.
function restartInactivity() {
  if (state.inactivityTimer) clearTimeout(state.inactivityTimer);
  const ms = (state.settings.auto_lock_seconds || 300) * 1000;
  state.inactivityTimer = setTimeout(() => doLock(true), ms);
}
["mousemove", "keydown", "click", "scroll"].forEach((ev) =>
  document.addEventListener(ev, () => { if (state.token) restartInactivity(); }, { passive: true }));

async function doLock(auto = false) {
  try { await api("/api/lock", { method: "POST" }); } catch (_) {}
  lockUI(auto ? "Hareketsizlik nedeniyle kasa kilitlendi." : "");
}

// ---------------- Klavye kısayolları ----------------
document.addEventListener("keydown", (e) => {
  const inApp = !$("app").hidden;
  if (e.key === "Escape") {
    if (modalOpen()) { closeModal(); return; }
  }
  if (!inApp) return;
  const mod = e.ctrlKey || e.metaKey;
  if (mod && e.key.toLowerCase() === "k") { e.preventDefault(); $("search").focus(); $("search").select(); }
  else if (mod && e.key.toLowerCase() === "n") { e.preventDefault(); if (!modalOpen()) openEntryModal(); }
  else if (mod && e.key.toLowerCase() === "l") { e.preventDefault(); doLock(false); }
});

// ---------------- Arama (anlık, debounce) ----------------
let searchTimer = null;
$("search").addEventListener("input", (e) => {
  state.query = e.target.value.trim();
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => loadEntries(), 160);
});

// ---------------- Buton bağlamaları ----------------
$("btnNew").addEventListener("click", () => openEntryModal());
$("btnLock").addEventListener("click", () => doLock(false));
$("btnSettings").addEventListener("click", openSettings);
$("btnBackup").addEventListener("click", openBackup);
$("btnHealth").addEventListener("click", openHealth);

// ---------------- Başlat ----------------
$("gate").hidden = false;
boot().catch((e) => toast(e.message || "Başlatma hatası.", "err"));
