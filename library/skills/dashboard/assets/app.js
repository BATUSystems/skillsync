/* dashboard — adapter strony: transport HTTP (/api/status, /api/doc, /api/approve, /api/descriptions, sesja /_api/v1/*), SSE (/events)
   z fallbackiem na polling co 5 s i watchdogiem, pamięć localStorage, motyw, adres w #hash. Widok rysuje wspólny
   renderer `dashboard-render.js` (window.DashboardRenderer, ten sam w webview Skippstera). Bez zależności.
   Serwer projektu z wieloma zakładkami (worktree): /api/tabs, `?tab=<id>` w adresie i w trasach, pasek zakładek `createTabBar`, stan per zakładka
   (plan, widok) i zakładka „Historia” (`?tab=history`, widok `createArchiveView`: /api/history, /api/plan-status). Serwer z jedną zakładką
   (albo starszy bez /api/tabs) działa jak dotąd: bez paska i bez parametru `tab`. Wyjątki na serwerze z jedną zakładką: pasek przy ukrytym worktree,
   przy nieznanym `?tab=` i przy zakładce, która zniknęła spod strony (zostaje oznaczona, aż użytkownik sam wybierze inną).
   Pozycja projektu „Milestone’y” (`?tab=milestones`, widok `createMilestoneView`, CORE-2100): dane z pól milestone’ów statusu zakładki na stronie (te same w każdej
   zakładce), widoczna tylko wtedy, gdy status je ma; pasek jest wtedy rysowany także przy jednej zakładce. Tylko pokazuje: żadnej zgody ani zapisu.
   Lista planów (CORE-2120-KOKPIT-PLANY): gdy serwer odpowiada na /api/plans, lewy panel (`createPlanList`, #wplans) zastępuje pasek zakładek: wybór planu ładuje status
   zakładki jego worktree (`tab` + `plan` z listy), adres to `?p=<id>`, `?view=done` (Zakończone) albo `?view=milestones`; stare `?tab=<id|history|milestones>` jest
   przekierowywane. Wiersz powiązania (`createPlanBind`, #wbind) mówi, dokąd idą zgody; plan bez worktree, ukryty, niejednoznaczny albo z `dashboard.plans` nie ładuje
   postępu ani zgód (treść z /api/doc albo /api/plan-doc). Serwer bez /api/plans zostaje przy pasku zakładek jak dotąd. */
(() => {
  "use strict";
  const store = {
    get(k) { try { return localStorage.getItem("dashboard:" + k) ?? localStorage.getItem("status-board:" + k); } catch { return null; } },
    set(k, v) { try { if (v == null) { localStorage.removeItem("dashboard:" + k); localStorage.removeItem("status-board:" + k); } else localStorage.setItem("dashboard:" + k, v); } catch { /* brak pamięci */ } },
  };
  const POLL_MS = 5000, WATCHDOG_MS = 40000;
  // Zgody daje zalogowana sesja originu strony (ciasteczko HttpOnly, token CSRF tylko w pamięci tej karty). Token zgód `#zgoda=` z 1.x już nie istnieje:
  // fragment jest usuwany z paska adresu (strona mówi, dlaczego), a zapamiętane stare tokeny znikają z localStorage przy starcie.
  const TAB_RE = /^(?:main|[0-9a-f]{12})$/;
  const PLAN_RE = /^[0-9a-f]{12}$/;
  const VIEW_DONE = "done", VIEW_MS = "milestones";   // `?view=` of the plan list: the finished plans and the milestones of the project
  const FILTERS = ["active", "waiting", "all"];
  const LINK_STATES = ["linked", "none", "ambiguous", "linked-hidden"];
  const HIST = "history";   // the id of the tab of finished plans in the address (`?tab=history`); it is no worktree, so it never matches TAB_RE
  const MS = "milestones";  // the project item of the milestones (`?tab=milestones`); no worktree either
  const ARCHIVE_PAGE = 100, ARCHIVE_POLL_MS = 15000, SESSION_POLL_MS = 30000;
  const OWNER_RENEW_MS = 10 * 60 * 1000;   // the owner identity session ends after 15 minutes without a renewal: the page renews it before that
  const OLD_TOKEN_KEY = /^(?:dashboard|status-board):approveToken(?::|$)/;
  const clearAddressBar = () => { try { history.replaceState(null, "", location.pathname + location.search); } catch { location.hash = ""; } };
  function dropOldTokens() {
    try {
      const keys = ["dashboard:approveToken", "status-board:approveToken"];
      for (let i = 0; i < localStorage.length; i += 1) keys.push(localStorage.key(i));
      for (const key of keys) if (OLD_TOKEN_KEY.test(key || "")) localStorage.removeItem(key);
    } catch { /* brak pamięci */ }
  }
  function dropTokenFromHash() {
    if (!(location.hash || "").startsWith("#zgoda=")) return false;
    clearAddressBar();   // the secret of an old address does not stay in the address bar
    return true;
  }
  const readTab = () => {
    const m = /(?:^|[?&])tab=([^&#]*)/.exec(location.search || "");
    if (!m) return null;
    try { const v = decodeURIComponent(m[1]); return TAB_RE.test(v) || v === HIST || v === MS ? v : null; } catch { return null; }
  };
  const readParam = (name) => {
    const m = new RegExp("(?:^|[?&])" + name + "=([^&#]*)").exec(location.search || "");
    if (!m) return null;
    try { return decodeURIComponent(m[1]); } catch { return null; }
  };
  const readPlanId = () => { const v = readParam("p"); return v !== null && PLAN_RE.test(v) ? v : null; };
  const readView = () => { const v = readParam("view"); return v === VIEW_DONE || v === VIEW_MS ? v : null; };
  const restOf = (search) => String(search || "").replace(/^\?/, "").split("&").filter((part) => part && !/^(?:tab|p|view)=/.test(part));
  const searchOf = (first, search) => { const parts = (first ? [first] : []).concat(restOf(search)); return parts.length ? "?" + parts.join("&") : ""; };
  const searchWithout = (search) => { const rest = String(search || "").replace(/^\?/, "").split("&").filter((part) => part && !/^tab=/.test(part)); return rest.length ? "?" + rest.join("&") : ""; };
  const searchWith = (search, id) => "?" + ["tab=" + id].concat(String(search || "").replace(/^\?/, "").split("&").filter((part) => part && !/^tab=/.test(part))).join("&");
  // Zakładki: `tab` to zakładka, którą pokazuje strona (żądania niosą `tab` na serwerze z więcej niż jedną zakładką albo gdy ta zakładka zniknęła), `current` to domyślna zakładka
  // serwera (katalog uruchomienia). Bez /api/tabs (starszy serwer) strona jest jednozakładkowa, jak dotąd.
  const firstTab = readTab();
  const firstView = readView();
  const st = { plan: store.get("plan"), tab: firstTab === HIST || firstTab === MS ? null : firstTab, archive: firstTab === HIST || firstView === VIEW_DONE, ms: firstTab === MS || firstView === VIEW_MS, msFocus: null,
    plansApi: null, pl: { state: "loading", items: [], error: "", truncated: false, problems: 0, seq: 0, inflight: false }, p: readPlanId(), bind: null, pdoc: null, pdocSeq: 0, histLite: null,
    filter: FILTERS.includes(store.get("filter")) ? store.get("filter") : "active", query: "", wt: {}, legacy: firstTab !== null, legacySel: null, msKnown: false, current: null, multi: false, tabs: [], names: {}, hidden: null, showAll: false, gone: {}, light: {}, tabsApi: true, started: false,
    unknownId: null, listed: false, desc: null, pack: null, pendingView: null, outcome: null, baseTitle: "", barLang: "", beat: 0, data: null,
    hcount: { value: null, at: 0, seq: 0, inflight: false },
    hist: { state: "idle", data: null, error: "", stale: "", limit: ARCHIVE_PAGE, sel: null, preview: null, confirm: null, notice: null, seq: 0, pseq: 0, refreshing: false, inflight: false, again: false, flight: new Set() },
    live: "connecting", es: null, pollTimer: null, lastEvent: 0, fetching: null, again: false, lastFetchOk: 0 };
  const plansMode = () => st.plansApi === true && Boolean(plansView);   // the list of plans is the navigation (the server answers /api/plans)
  const inArchive = () => (st.multi || plansMode()) && st.archive;   // the page shows the finished plans of all tabs, not the page of a tab
  // The milestones of the project: only while the status of the tab on the page carries them (an older server, a project without the files: no item, no view).
  // (`st.msKnown` keeps the last answer while a new tab loads, so the item does not blink out of the bar.)
  // An older `dashboard-render.js` (no `createMilestoneView`) or `index.html` (no `#wmilestones`) has no view: then no item and no view at all, also for `?tab=milestones`.
  const msCapable = typeof (window.DashboardRenderer || {}).createMilestoneView === "function" && Boolean(document.getElementById("wmilestones"));
  const hasMilestones = () => msCapable && Boolean(st.msKnown);
  const inProject = () => st.ms && hasMilestones() && !inArchive();
  // `st.tab` is the tab the page shows. The page holds a tab that is gone until the user chooses another one, also when one tab is left on the server:
  // nothing is then drawn or written for the remaining tab.
  const held = () => Boolean(st.tab && st.gone[st.tab]);
  const tabId = () => (st.multi || held() ? st.tab : null);       // the tab sent to the server (none = the default tab, as before)
  const planKey = () => (tabId() ? "plan:" + tabId() : "plan");
  const tabQuery = (first) => (tabId() ? (first ? "?" : "&") + "tab=" + tabId() : "");
  dropOldTokens();
  // The session of the page. `state`: loading (not asked yet), anonymous, user, none (a server without session routes, e.g. the read socket).
  const sess = { state: "loading", user: null, csrf: null, loginAllowed: true, passwordMin: null, passwordSignIn: false, passwordChange: true, alerts: [], expired: false, legacy: dropTokenFromHash(), seq: 0, sig: "",
    identity: null, identityTried: false };   // `identity`: `server.identity` of the session API (only on a machine with a paired browser)
  const rolesOf = (user) => (user && Array.isArray(user.roles) ? user.roles.filter((role) => typeof role === "string") : []);
  const canConsent = () => sess.state === "user" && !sess.user.mustChange && rolesOf(sess.user).includes("approver");

  // ------------------------------------------------------------------ motyw (pierwszy wybór ustawia theme.js w <head>)
  const darkQuery = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  const isDark = () => (document.documentElement.dataset.theme || (darkQuery && darkQuery.matches ? "dark" : "light")) === "dark";
  const theme = {
    isDark,
    toggle() {
      const next = isDark() ? "light" : "dark";
      document.documentElement.dataset.theme = next;
      store.set("theme", next);
    },
  };

  // ------------------------------------------------------------------ transport
  // ---- the session: read from the server, never from the browser's storage
  function sessionModel() {
    if (sess.state === "none") return null;
    const user = sess.user, tab = tabId();
    return { state: sess.state, login: user ? user.login || "" : "", name: user ? user.name || user.firstName || user.login || "" : "", roles: rolesOf(user), approver: rolesOf(user).includes("approver"),
      mustChange: Boolean(user && user.mustChange), loginAllowed: sess.loginAllowed, passwordMin: sess.passwordMin, passwordSignIn: sess.passwordSignIn, passwordChange: sess.passwordChange, expired: sess.expired, legacy: sess.legacy,
      alerts: sess.alerts || [], tab: tab && st.names[tab] ? st.names[tab].name : "",
      owner: ownerActive(), identity: sess.identity, cert: certMode(), certStop: st.certStop || null };
  }
  // The connection of the team certificate (the TLS listener of the server says so in `server.identity.cert`): the session comes from the certificate of
  // the browser (`POST /_identity/cert-session`), there is no login page, link, password or stream, and no prototype action.
  const certMode = () => Boolean(sess.identity && sess.identity.cert === true);
  const CERT_GATE_CODES = ["cert_required", "not_a_member", "cert_session_required", "registry_unavailable"];   // the refusals of the gate of the listener
  const certActive = () => Boolean(sess.state === "user" && certMode());
  // The session is the one of the owner identity of this computer (a paired browser, no password).
  const ownerActive = () => Boolean(sess.state === "user" && sess.identity && sess.identity.owner === true);
  // The signed-in account for the views that stand over the page of a tab (History, milestones): they show the name and „Wyloguj”.
  const viewAccount = () => (sess.state === "user" ? { account: { name: ownerActive() ? board.t("ui.session.owner") : sessionModel().name } } : {});
  function sessionChanged() {
    const sig = JSON.stringify([sess.state, sess.user && sess.user.login, rolesOf(sess.user), Boolean(sess.user && sess.user.mustChange), sess.loginAllowed, sess.passwordSignIn, sess.passwordChange, sess.expired, sess.alerts, sess.identity, st.certStop]);
    if (sig === sess.sig) return false;
    const first = sess.sig === "";
    sess.sig = sig;
    if (board.sessionChanged) board.sessionChanged();
    if (st.multi || loneBar()) renderBar();   // before the list of the tabs came there is no bar to draw
    return !first;
  }
  // `lost` = the server just refused a write for want of a session: the page says that it has expired. A late answer is dropped.
  async function loadSession({ lost = false } = {}) {
    const mine = ++sess.seq;
    try {
      const r = await fetch("/_api/v1/session", { cache: "no-store", credentials: "same-origin" });
      const body = r.ok ? await r.json().catch(() => null) : null;
      if (mine !== sess.seq) return;
      if (r.status === 404 || (r.ok && !(body && typeof body === "object" && "user" in body))) { sess.state = "none"; sess.user = null; sess.csrf = null; }
      else if (!r.ok) return;   // the next poll asks again
      else {
        const user = body.user && typeof body.user === "object" ? body.user : null;
        if (!user && (sess.state === "user" || lost)) sess.expired = true;
        if (user) sess.expired = false;
        sess.state = user ? "user" : "anonymous";
        sess.user = user;
        sess.csrf = user && typeof body.csrf === "string" ? body.csrf : null;
        const server = body.server && typeof body.server === "object" ? body.server : {};
        sess.loginAllowed = server.loginAllowed !== false;
        sess.passwordMin = user && Number.isInteger(server.passwordMin) ? server.passwordMin : null;
        sess.passwordSignIn = Boolean(user && server.passwordSignIn === true);
        sess.passwordChange = server.passwordChange !== false;   // false: this server takes no new password of this account
        sess.alerts = user && Array.isArray(server.alerts) ? server.alerts : [];   // failed sign-ins on approver accounts: sent to approvers only
        sess.identity = server.identity && typeof server.identity === "object" ? server.identity : null;
        if (user) sess.identityTried = false;   // a session that ends later may be made again once from the pairing
      }
      if (sessionChanged() && st.started) { refresh(); if (inArchive()) loadArchive({ silent: true }); }   // what the server shows depends on the session
      ownerSignIn();
    } catch { /* no connection: the live state says it */ }
  }
  // The owner identity (a browser paired with `skillsync identity pair`): the page makes the session by itself on the address of the identity,
  // once per lost session, never in the signed-out state (that needs the click of `resumeOwner`), and renews it before its idle limit.
  async function identitySession(resume) {
    const r = await fetch("/_identity/session", { method: "POST", cache: "no-store", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Status-Board": "1" }, body: JSON.stringify(resume ? { resume: true } : {}) });
    return r.ok;
  }
  function ownerSignIn() {
    const id = sess.identity;
    if (!id || id.paired !== true || id.here !== true || id.loggedOut === true || sess.state !== "anonymous" || sess.identityTried) return;
    sess.identityTried = true;
    identitySession(false).then((ok) => { if (ok) loadSession(); }).catch(() => {});
  }
  async function resumeOwner() {
    try {
      const ok = await identitySession(true);
      sess.identityTried = true;
      await loadSession();
      return { ok };
    } catch { return { ok: false }; }
  }
  // `{ok, text}`: `text` is the refusal in the language of the project, from the server (no certificate, not a member, a registry that is not approved).
  async function certSession() {
    const r = await fetch("/_identity/cert-session", { method: "POST", cache: "no-store", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Status-Board": "1" }, body: "{}" });
    const body = (await r.json().catch(() => ({}))) || {};
    return { ok: r.ok, text: typeof body.error === "string" ? body.error : "" };
  }
  async function certSignIn() {   // the button of the session bar and of the stop screen: a new session from the certificate, then the state of the page again
    try {
      const res = await certSession();
      st.certText = res.ok ? "" : res.text;
      if (res.ok && st.certStop) { location.reload(); return { ok: true }; }   // the page did not start (or lost its data): it starts again with the session
      await loadSession();
      if (res.ok) { st.certOut = false; st.certTried = false; if (st.started) refresh(); }
      return { ok: res.ok, text: res.text };
    } catch { return { ok: false, text: "" }; }
  }
  // Start on a TLS page: the session first (the data answers only to it), by itself once per load; the page that has none says why and stops.
  async function certStart() {
    if (certMode() && sess.state === "anonymous") {
      try { const res = await certSession(); st.certText = res.ok ? "" : res.text; if (res.ok) await loadSession(); } catch { /* no connection: the message below */ }
    }
    if (!certMode() || sess.state !== "user") { showCertStop({ text: st.certText || "", out: false }); return false; }
    return true;
  }
  // The state of the page for the renderer: nothing is shown but the stop screen (its text is the server's), and nothing is asked for any more.
  function showCertStop(info) {
    st.certStop = { text: info.text || "", out: info.out === true };
    st.data = null;
    st.halted = true;
    // The History and the milestones are data of the project too: they go, and the stop screen (the root of the tab) is shown even if the page stood on one of them.
    st.archive = false;
    st.ms = false;
    st.hist.data = null; st.hist.sel = null; st.hist.preview = null; st.hist.confirm = null; st.hist.notice = null;
    if (arch) arch.destroy();   // the views clear their own roots: no data of the project stays in a hidden panel
    if (msView) msView.destroy();
    showPanels();
    if (st.baseTitle) document.title = st.baseTitle;
    if (bar) bar.update({ tabs: [] });   // the row of the tabs names worktrees of the project: it goes too
    if (plansView) { plansView.update({ items: [], tabs: [] }); plansRoot.hidden = true; }   // so do the plans, their titles and the worktrees
    if (bindView) bindView.update(null);
    sessionChanged();
    board.sessionChanged();
  }
  // The gate of the TLS listener refused a read (no session, a certificate that is not in the registry any more, an unreadable registry): the data is dropped.
  // The session is asked for once, unless the user has just signed out (a logout is never undone by the page); then the stop screen.
  async function certGateStop(body) {
    st.data = null;
    if (!st.certTried && !st.certOut) {
      st.certTried = true;
      try {
        const res = await certSession();
        if (res.ok) { await loadSession(); st.again = true; return; }
        st.certText = res.text;
      } catch { /* no connection: the stop screen below */ }
    }
    showCertStop({ text: st.certText || (body && typeof body.error === "string" ? body.error : ""), out: st.certOut === true && !st.certText });
  }
  function writeHeaders() {
    const headers = { "Content-Type": "application/json", "X-Status-Board": "1" };
    if (sess.csrf) headers["X-Skillsync-CSRF"] = sess.csrf;
    return headers;
  }
  // What the page does after a refused write: ask the server again for what it knows (the session, the status, the tabs).
  function afterRefusal(code, tab, reason) {
    if (code === "login_required" || code === "session_expired") loadSession({ lost: true });
    if (code === "forbidden_role" || code === "password_change_required" || code === "consent_refused") loadSession();
    if (code === "tabGone" && tab) tabMissing(tab, reason);
    if (code === "delivery_changed" || code === "tabChanged") refresh();
    if (code === "tabChanged") loadTabs();
  }
  async function postConsent(route, payload, word) {
    const tab = tabId();   // the tab of THIS request: the user may switch while it is in flight
    if (tab && st.gone[tab]) return { r: { ok: false, status: 410 }, body: { code: "tabGone", error: board.t("ui.wt.goneBody") } };   // a tab that is gone takes no consent: nothing is sent
    const r = await fetch(route, { method: "POST", cache: "no-store", credentials: "same-origin", headers: writeHeaders(),
      body: JSON.stringify({ ...payload, ...(tab ? { tab } : {}) }) });
    const body = (await r.json().catch(() => ({}))) || {};
    if (!r.ok) afterRefusal(body.code, tab, body.reason);
    reportOther(tab, word, r.ok, body.error || "HTTP " + r.status);
    return { r, body };
  }
  async function postApprove({ kind, path, sha, word, planState, branch, target, mode, base }) {
    try {
      const { r, body } = await postConsent("/api/approve", { kind, path, sha, plan: st.plan || null, ...(planState ? { planState } : {}),
        branch: branch ?? null, target: target ?? null, mode: mode ?? null, base: base ?? null }, word);   // what the page showed: the server refuses another branch, target, mode or base
      return r.ok ? { ok: true, word: body.word, text: body.next }
        : { ok: false, word, code: body.code, text: body.error || board.t("ui.httpError", { status: r.status }) };
    } catch {
      return { ok: false, word, text: board.t("ui.noConnection") };   // the page text of the current language (the renderer owns the catalog)
    }
  }
  // The consent for a feedback draft (FB3): the same headers and session as postApprove; the answer is `{ok, already, sha12}` or `{ok: false, text}`.
  async function postFeedbackApprove({ draft, sha }) {
    try {
      const { r, body } = await postConsent("/api/feedback-approve", { draft, sha }, "feedback");
      return r.ok ? { ok: true, already: Boolean(body.already), sha12: body.sha12 }
        : { ok: false, code: body.code, text: body.error || board.t("ui.httpError", { status: r.status }) };
    } catch (err) {
      return { ok: false, text: board.t("ui.noConnection") || String((err && err.message) || err) };
    }
  }
  // Prototypes: what a signed-in person is shown (hashes and versions) and the actions, both on this origin; a write needs the session headers.
  async function loadPrototype({ slug }) {
    const asked = tabId();
    try {
      const r = await fetch("/api/prototypes" + (slug ? "/" + encodeURIComponent(slug) : "") + tabQuery(true), { cache: "no-store", credentials: "same-origin" });
      const body = (await r.json().catch(() => ({}))) || {};
      if (asked !== tabId()) return { ok: false, code: "tabChanged" };
      if (!r.ok) { afterRefusal(body.code, asked); return { ok: false, code: body.code, text: body.error || board.t("ui.httpError", { status: r.status }) }; }
      return { ok: true, data: body };
    } catch {
      return { ok: false, text: board.t("ui.noConnection") };
    }
  }
  async function prototypeAction({ slug, action, body: payload }) {
    const route = action === "project/accept" ? "/api/project/accept" : "/api/prototypes/" + encodeURIComponent(slug) + "/" + encodeURIComponent(action);
    try {
      const { r, body } = await postConsent(route, payload, action);
      return r.ok ? { ok: true } : { ok: false, code: body.code, text: body.error || board.t("ui.httpError", { status: r.status }) };
    } catch {
      return { ok: false, text: board.t("ui.noConnection") };
    }
  }
  // Signing in happens on the sign-in page of this origin (the only place where the password of an account is typed first) and comes back here.
  function goToLogin() {
    location.assign("/_login?next=" + encodeURIComponent(location.pathname + location.search + location.hash));
  }
  async function postSession(route, payload) {
    const r = await fetch(route, { method: "POST", cache: "no-store", credentials: "same-origin", headers: writeHeaders(), body: JSON.stringify(payload) });
    const body = r.status === 204 ? {} : (await r.json().catch(() => ({}))) || {};
    return { r, code: typeof body.error === "string" ? body.error : typeof body.code === "string" ? body.code : "" };
  }
  async function logout() {
    try {
      const { r } = await postSession("/_api/v1/logout", {});
      // a logout that failed never leads to a new automatic sign-in of the owner on this page
      if (!r.ok && r.status !== 401) { sess.identityTried = true; loadSession(); return { ok: false }; }   // 401: the session had ended already, which is what was asked for
      if (certMode()) st.certOut = true;   // signed out of the certificate session: the page does not sign in again by itself
      sess.state = "anonymous"; sess.user = null; sess.csrf = null; sess.alerts = []; sess.expired = false;   // asked for: no word of an expired session
      if (sessionChanged()) { refresh(); if (inArchive()) loadArchive({ silent: true }); }
      loadSession();
      return { ok: true };
    } catch { return { ok: false }; }
  }
  async function changePassword({ current, next }) {
    try {
      const { r, code } = await postSession("/_api/v1/password", { current, new: next });
      if (r.ok) { await loadSession(); return { ok: true }; }   // a new cookie and a new CSRF token
      if (r.status === 401 || code === "invalid_csrf") loadSession({ lost: r.status === 401 });
      return { ok: false, code };
    } catch { return { ok: false }; }
  }
  async function fetchDoc(path) {
    const asked = tabId();
    const r = await fetch("/api/doc?path=" + encodeURIComponent(path) + tabQuery(false), { cache: "no-store" });
    const data = await r.json();
    if (asked !== tabId()) throw new Error("tab changed");   // the answer of a tab the user has left is never drawn
    if (!r.ok) throw new Error(data.error || "HTTP " + r.status);
    return data;
  }

  async function fetchTests(q) {
    const params = new URLSearchParams({ run: q.run || "", step: q.step || "", attempt: String(q.attempt || 0), group: q.group || "", limit: "500", offset: String(q.offset || 0) });
    const asked = tabId();
    const r = await fetch("/api/tests?" + params.toString() + tabQuery(false), { cache: "no-store" });
    const data = await r.json();
    if (asked !== tabId()) throw new Error("tab changed");
    if (!r.ok) throw new Error(data.error || "HTTP " + r.status);
    return data;
  }

  // <to-top> przycisk „na górę” (170-B): haczyk dla renderera. Metryki okna przez requestAnimationFrame (jeden odczyt na klatkę, nasłuch
  // pasywny), przewijanie płynne, a przy prefers-reduced-motion natychmiastowe.
  function createToTop(win) {
    const metrics = () => ({ y: win.scrollY, viewport: win.innerHeight });
    return {
      subscribe(cb) {
        let frame = 0;
        const run = () => { frame = 0; cb(metrics()); };
        const on = () => { if (!frame) frame = win.requestAnimationFrame(run); };
        win.addEventListener("scroll", on, { passive: true });
        win.addEventListener("resize", on, { passive: true });
        cb(metrics());
        return () => {
          win.removeEventListener("scroll", on); win.removeEventListener("resize", on);
          if (frame) { win.cancelAnimationFrame(frame); frame = 0; }
        };
      },
      go() {
        const calm = typeof win.matchMedia === "function" && win.matchMedia("(prefers-reduced-motion: reduce)").matches;
        win.scrollTo({ top: 0, left: 0, behavior: calm ? "auto" : "smooth" });
      },
    };
  }
  // </to-top>

  // The only place where HTML reaches the page: the Markdown preview rendered and escaped by the server (/api/doc), for the page of a tab and for the history.
  const markdown = { mountHtml: (el, html) => { el.innerHTML = html; } };

  // One renderer per tab: switching destroys it and creates a new one, so nothing of the tab that was left (an armed CP/READY/GO, the caches of documents and
  // tests, an open dialog) can reach the next one. The page keeps what is not a state of a tab (descriptions, theme, live state, visibility).
  let board = makeBoard();
  function makeBoard() {
    return window.DashboardRenderer.create(document.getElementById("app"), {
    ...(st.pack ? { initial: st.pack } : {}),   // the language of the page, until the status of this tab says it
    actions: {
      approve: postApprove,
      feedbackApprove: postFeedbackApprove,
      loadDoc: fetchDoc,
      loadTests: fetchTests,
      loadPrototype,
      prototypeAction,
      refresh: () => refresh(),
      selectPlan: (path) => { st.plan = path || null; st.p = null; refresh(); },
      openMilestone: (ref) => { const m = /^(M[1-9][0-9]{0,8})\/(P[1-9][0-9]{0,8})$/.exec(String(ref || "")); if (m) selectProject({ focus: { milestone: m[1], package: m[2] } }); },
      login: goToLogin,
      logout,
      changePassword,
      resumeOwner,
      certSignIn,
    },
    storage: { get: (k) => store.get(k === "plan" ? planKey() : k), set: (k, v) => store.set(k === "plan" ? planKey() : k, v) },   // the plan is remembered per tab
    session: sessionModel,
    theme,
    now: () => Date.now(),
    skipUnchanged: true,   // the poll of an unchanged status keeps the nodes and the focus
    prototypeFrame: true,   // the CSP of the page lets frames load only the origin of the prototypes; no message from it is ever listened to
    // Safari opens no `*.localhost` name (no owner identity there): only Safari gets the note that it signs in with the password
    safari: ((ua) => /\bSafari\//.test(ua) && !/(?:Chrome|Chromium|Edg|OPR|Android)\//.test(ua))(
      typeof navigator === "undefined" ? "" : String(navigator.userAgent || "")),
    prototypeOrigin: (port) => `${location.protocol}//${location.hostname}:${port}`,
    prototypeUrl: (port, slug) => `${location.protocol}//${location.hostname}:${port}/${encodeURIComponent(slug)}/`,
    // Podgląd Markdown: HTML renderuje i escapuje serwer (/api/doc); strona działa pod CSP script-src 'self'.
    mountHtml: markdown.mountHtml,
    onTitle: (title) => { st.baseTitle = title; syncTitle(); },
    onNavigate: (hash) => { location.hash = hash; if (st.multi && st.tab) store.set("view:" + st.tab, hash); },   // the view is remembered per tab
    scroll: {
      save: () => window.scrollY,
      restore: (y) => window.scrollTo(0, y),
      reveal: (view, inDocs) => {
        if (matchMedia("(max-width: 1100px)").matches && inDocs) view.scrollIntoView({ block: "start" }); // lista jest nad podglądem
        else window.scrollTo(0, 0);
      },
      toTop: createToTop(window),
    },
    });
  }

  // ------------------------------------------------------------------ zakładki projektu (pasek, stan per zakładka)
  const barRoot = document.getElementById("wtabs");
  const appRoot = document.getElementById("app");
  const histRoot = document.getElementById("whistory");
  const msRoot = document.getElementById("wmilestones");
  const arch = typeof window.DashboardRenderer.createArchiveView === "function" && histRoot && histRoot.ownerDocument
    ? window.DashboardRenderer.createArchiveView(histRoot, { t: (key, params) => board.t(key, params), ...markdown, panelId: "whistory",
      onSelect: (key) => archiveSelect(key), onAction: (key) => archiveAsk(key), onConfirm: () => archiveConfirm(),
      onCancel: () => { if (!st.hist.confirm || !st.hist.confirm.busy) { st.hist.confirm = null; renderArchive(); } },
      onRetryPreview: () => archiveRetryPreview(),
      onMore: () => { st.hist.limit += ARCHIVE_PAGE; renderArchive(); }, onReload: () => loadArchive(), onDismiss: () => { st.hist.notice = null; renderArchive(); }, onLogin: () => (certMode() ? certSignIn() : goToLogin()), onLogout: () => logout() })
    : null;
  const bar = typeof window.DashboardRenderer.createTabBar === "function" && barRoot && barRoot.ownerDocument
    ? window.DashboardRenderer.createTabBar(barRoot, { t: (key, params) => board.t(key, params), panelId: "app", panel: appRoot, archivePanelId: "whistory", archivePanel: histRoot,
      projectPanelId: "wmilestones", projectPanel: msRoot,
      onSelect: (id) => (id === HIST ? selectArchive() : id === MS ? selectProject() : selectTab(id)),
      onToggleAll: () => { st.showAll = !st.showAll; renderBar(); }, onDismiss: dismiss })
    : null;
  // The view of the milestones: a pure view of the fields of the status (no transport of its own); a document opens in the tab of the main directory.
  const msView = typeof window.DashboardRenderer.createMilestoneView === "function" && msRoot && msRoot.ownerDocument
    ? window.DashboardRenderer.createMilestoneView(msRoot, { t: (key, params, n) => board.t(key, params, n), panelId: "wmilestones",
      onOpenTab: (id) => { if (st.tabs.some((tab) => tab.id === id)) selectTab(id); }, onOpenDoc: (path) => openProjectDoc(path), onOpened: () => { st.msFocus = null; }, onLogout: () => logout() })
    : null;
  // The list of plans (the left panel) and the line that says where the plan is realised: pure views of the renderer, fed by `listModel()` and `bindModel()` below.
  const plansRoot = document.getElementById("wplans");
  const bindRoot = document.getElementById("wbind");
  const plansView = typeof window.DashboardRenderer.createPlanList === "function" && plansRoot && plansRoot.ownerDocument
    ? window.DashboardRenderer.createPlanList(plansRoot, { t: (key, params) => board.t(key, params),
      onSelect: (id) => (inArchive() ? chooseFinished(id) : choosePlan(id)), onPin: (name) => pinChosen(name),
      onFilter: (name) => { if (FILTERS.includes(name)) { st.filter = name; store.set("filter", name); renderBar(); } },
      onQuery: (text) => { st.query = String(text || "").slice(0, 200); renderBar(); },
      onToggleAll: () => { st.showAll = !st.showAll; renderBar(); }, onDismiss: (key) => dismiss(key), onAction: (id) => finishedAction(id) })
    : null;
  const bindView = typeof window.DashboardRenderer.createPlanBind === "function" && bindRoot && bindRoot.ownerDocument
    ? window.DashboardRenderer.createPlanBind(bindRoot, { t: (key, params) => board.t(key, params), ...markdown })
    : null;
  const openWaiting = (data) => Array.isArray(data && data.waiting) && data.waiting.some((w) => {   // as the page does: an item whose consent is already given is not waiting
    const act = w && w.approve && ((data.approvals && data.approvals.actions) || []).find((x) => x.kind === w.approve);
    return !(act && act.state === "after");
  });
  // The consent that waits in the tab on the page (its worktree and the short sha it will be written for): the bar says the consent is not meant for any other tab.
  function consentScope() {
    const data = st.data;
    if (!st.multi || !st.tab || inArchive() || inProject() || !openWaiting(data)) return null;
    const ap = data.approvals || {};
    if (ap.enabled === false || ap.here === false || !(canConsent() || sess.state === "none")) return null;   // the sentence belongs to a consent the page can give
    const shas = [];
    for (const w of data.waiting) {   // every consent button that is active now (state `waiting`), with the sha it will be written for
      const act = w && w.approve && (ap.actions || []).find((x) => x.kind === w.approve);
      if (act && act.state === "waiting" && typeof act.sha === "string" && act.sha && !shas.includes(act.sha.slice(0, 8))) shas.push(act.sha.slice(0, 8));
    }
    return shas.length ? { name: st.names[st.tab] ? st.names[st.tab].name : st.tab, sha: shas.join(", ") } : null;
  }
  function syncTitle() {
    const shown = plansMode() ? planOf(selectedPlanId()) : null;
    const name = inArchive() ? board.t(plansMode() ? "ui.plans.done" : "ui.wt.history") : inProject() ? board.t(plansMode() ? "ui.plans.milestones" : "ui.wt.milestones")
      : shown ? shown.title : tabId() && st.names[st.tab] ? st.names[st.tab].name : "";
    document.title = name && st.baseTitle ? st.baseTitle + " \u00b7 " + name : st.baseTitle;
  }
  // The counter of the History tab is the number of rows of /api/history (`count`), read in the background (no token, no `tab` in the address) only while the page is
  // visible and at most once per HCOUNT_EVERY ms (after a refresh of the list of tabs or when the page becomes visible); opening the History and a finished change of a
  // plan status read the list at once (loadArchive, which also sets the counter). A late answer is dropped. Until it comes (or when it fails, or the page is hidden)
  // the bar shows the largest hint `tabs[].history` (never the sum: one plan lives in many tabs), and nothing when no tab has the hint.
  const HCOUNT_EVERY = 60000;
  function historyCount() {
    if (st.hcount.value !== null) return st.hcount.value;
    const hints = st.tabs.filter((tab) => Number.isInteger(tab.history)).map((tab) => tab.history);
    return hints.length ? Math.max(...hints) : null;
  }
  async function refreshHistoryCount() {
    const hc = st.hcount, now = Date.now();
    if (!(st.multi || plansMode()) || hc.inflight || document.visibilityState === "hidden" || now - hc.at < HCOUNT_EVERY) return;
    hc.at = now; hc.inflight = true;
    const mine = ++hc.seq;
    try {
      const r = await fetch("/api/history", { cache: "no-store", priority: "low" });
      const body = r.ok ? await r.json().catch(() => null) : null;
      if (mine !== hc.seq) return;
      if (body && Number.isFinite(body.count) && body.count >= 0) { hc.value = body.count; if (plansMode()) st.histLite = cleanArchive(body); renderBar(); }
    } catch { /* the hint stays */ } finally { if (mine === hc.seq) hc.inflight = false; }
  }
  const tabEntry = (tab, active, waiting) => ({ id: tab.id, name: tab.name, sub: tab.branch && tab.branch !== tab.name ? tab.branch : "", active, waiting, readOnly: false, gone: false });
  // The tab that is gone and still on the page: a marked entry after the listed ones, and the alert that says why nothing can be approved there.
  const isGhost = () => held() && !st.tabs.some((tab) => tab.id === st.tab);
  const ghostTab = () => ({ id: st.tab, name: st.gone[st.tab].name, sub: "", active: !inArchive() && !inProject(), waiting: false, readOnly: true, gone: true, goneSuffix: goneSuffix(st.tab) });
  const goneAlert = () => ({ kind: "error", title: ["ui.wt.goneTitle" + goneSuffix(st.tab), { name: st.gone[st.tab].name }], body: ["ui.wt.goneBody", {}], dismiss: null });
  const outcomeAlert = () => (st.outcome.ok ? { kind: "info", title: ["ui.wt.otherDone", { word: st.outcome.word, name: st.outcome.name }], body: null, dismiss: "outcome" }
    : { kind: "warn", title: ["ui.wt.otherRefused", { word: st.outcome.word, name: st.outcome.name }], body: ["ui.wt.otherReason", { reason: st.outcome.reason }], dismiss: "outcome" });
  const unknownAlert = () => ({ kind: "warn", title: ["ui.wt.unknownTab", { id: st.unknownId }], body: null, dismiss: "unknown" });
  function barModel() {
    const tabs = st.tabs.map((tab) => tabEntry(tab, tab.id === st.tab && !inArchive() && !inProject(), tab.id === st.tab ? openWaiting(st.data) : Boolean(st.light[tab.id])));
    const ghost = isGhost();
    if (ghost) tabs.push(ghostTab());
    const alerts = [];
    if (ghost) alerts.push(goneAlert());
    if (st.outcome) alerts.push(outcomeAlert());
    const scope = consentScope();
    if (scope) alerts.push({ kind: "info", title: ["ui.wt.consentScope", scope], body: null, dismiss: null });
    if (st.live === "down") alerts.push({ kind: "error", title: ["ui.wt.lostTitle", {}], body: ["ui.wt.lostBody", {}], dismiss: null });
    if (st.unknownId) alerts.push(unknownAlert());
    if (!store.get("terminalNote")) alerts.push({ kind: "info", title: ["ui.wt.noteTitle", {}], body: ["ui.wt.noteBody", {}], dismiss: "note" });
    return { tabs, project: hasMilestones() ? { active: inProject() } : null, archive: { count: historyCount(), active: inArchive() }, hidden: st.hidden, showAll: st.showAll,
      lang: board.lang(), alerts, note: null };
  }
  // A server with ONE tab has no bar, unless there is something to say: a hidden worktree (that tab and "show all"), the milestones of the project (that tab and the
  // project item), an unknown tab in the address, or a tab that is gone from under the page (the marked tab next to the one that is left, for the user to choose).
  // No History there. Next to a gone tab the project item is drawn only while its view is on the page (the view stays, and it is the selected item).
  const loneBar = () => !st.multi && (isGhost() || (st.tabs.length === 1 && Boolean(st.unknownId || st.outcome || hasMilestones() || (Array.isArray(st.hidden) && st.hidden.length > 0))));
  function loneModel() {
    const ghost = isGhost();
    const tabs = st.tabs.map((tab) => tabEntry(tab, !ghost && !inProject(), false));
    if (ghost) tabs.push(ghostTab());
    const alerts = [];
    if (ghost) alerts.push(goneAlert());
    if (st.outcome) alerts.push(outcomeAlert());
    if (st.unknownId) alerts.push(unknownAlert());
    return { tabs, project: hasMilestones() && (!ghost || inProject()) ? { active: inProject() } : null, hidden: st.hidden, showAll: st.showAll, lang: board.lang(), alerts, note: null };
  }
  function renderBar() {
    if (st.halted) return;   // the stop screen of the certificate connection: no tab names
    if (plansMode()) {
      if (bar) bar.update({ tabs: [] });   // the list of plans is the navigation: no row of worktree tabs
      if (barRoot) barRoot.hidden = true;
      renderPlans();
    } else if (!bar) return;
    else if (!st.multi && !loneBar()) { bar.update({ tabs: [] }); } else {
      bar.update(st.multi ? barModel() : loneModel());
      if (st.barLang !== board.lang()) { st.barLang = board.lang(); bar.relabel(); }
    }
    syncTitle();
    syncBarHeight();
    renderArchive();
    renderProject();
  }
  // ---- the list of plans (CORE-2120-KOKPIT-PLANY K5)
  const planOf = (id) => st.pl.items.find((item) => item.id === id) || null;
  const planTab = (item) => (item.worktree && item.worktree.state === "linked" && item.worktree.id ? item.worktree.id : item.tab || null);
  // A plan has the page of its worktree only when it is linked to a visible tab; every other plan (no worktree, hidden, ambiguous, another repository) is read as a document.
  // The worktree of the link must hold a copy of the plan: else the status of that worktree would choose another plan by itself (`noCopy`: the plan is read as a document of the tab that has it).
  const linkedVisible = (item) => !item.readOnly && Boolean(item.worktree) && item.worktree.state === "linked" && st.tabs.some((tab) => tab.id === item.worktree.id);
  const hasCopy = (item) => !Array.isArray(item.copyTabs) || item.copyTabs.includes(item.worktree.id);
  const onBoard = (item) => linkedVisible(item) && hasCopy(item);
  const histRows = () => ((st.hist.data || st.histLite || { items: [] }).items);
  const histOf = (item) => histRows().find((row) => row.path === item.path && (!item.sha || row.sha === item.sha)) || null;
  const planWaiting = (item) => { const tab = planTab(item); if (!tab) return false; return tab === st.tab || !st.multi ? openWaiting(st.data) : Boolean(st.light[tab]); };
  // The plan the board of the page shows now (the tab and the path of its status), else null.
  function boardPlan() {
    const path = st.plan || (st.data && st.data.plan && st.data.plan.path) || null;
    if (!path) return null;
    const tab = tabId() || st.tab || st.current;
    return st.pl.items.find((item) => item.path === path && !item.readOnly && (planTab(item) === tab || item.tab === tab)) || st.pl.items.find((item) => item.path === path && !item.readOnly) || null;
  }
  function selectedPlanId() {
    if (inProject()) return null;
    if (inArchive()) { const row = st.hist.sel && st.hist.data ? st.hist.data.items.find((it) => rowKey(it) === st.hist.sel) : null; const item = row ? st.pl.items.find((x) => x.path === row.path) : null; return item ? item.id : null; }
    if (st.bind && planOf(st.bind)) return st.bind;
    if (st.p && planOf(st.p)) return st.p;
    const shown = boardPlan();
    return shown ? shown.id : null;
  }
  function listItem(item) {
    const row = histOf(item);
    const out = { id: item.id, path: item.path, title: item.title, status: item.status, steps: item.steps, card: item.card, release: item.release, milestone: item.milestone,
      readOnly: item.readOnly, tab: item.tab, waiting: planWaiting(item), abandoned: Boolean(row && row.abandoned), worktree: item.worktree };
    if (item.awaits === "goImplement") out.awaits = item.awaits;
    if (inArchive() && row && row.action) out.actions = [{ action: row.abandoned && row.restoreTo ? "unarchive" : row.action, disabled: !archiveCanAct(row) }];
    return out;
  }
  function otherTabs() {
    const sel = st.legacySel;
    const rows = st.tabs.map((tab) => ({ id: tab.id, name: tab.name, branch: tab.branch && tab.branch !== tab.name ? tab.branch : "", lastActivity: st.wt[tab.id] ? st.wt[tab.id].lastActivity : null, selected: tab.id === sel }));
    if (isGhost()) rows.push({ id: st.tab, name: st.gone[st.tab].name, branch: "", lastActivity: null, gone: true, goneSuffix: goneSuffix(st.tab), selected: false });
    return rows;
  }
  function alertList() {
    const alerts = [];
    if (isGhost()) alerts.push(goneAlert());
    if (st.outcome) alerts.push(outcomeAlert());
    const scope = consentScope();
    if (scope) alerts.push({ kind: "info", title: ["ui.wt.consentScope", scope], body: null, dismiss: null });
    if (st.live === "down") alerts.push({ kind: "error", title: ["ui.wt.lostTitle", {}], body: ["ui.wt.lostBody", {}], dismiss: null });
    if (st.unknownId) alerts.push(unknownAlert());
    if (!store.get("terminalNote")) alerts.push({ kind: "info", title: ["ui.wt.noteTitle", {}], body: ["ui.wt.noteBody", {}], dismiss: "note" });
    return alerts;
  }
  function listModel() {
    const pl = st.pl;
    return { lang: board.lang(), mode: inArchive() ? "done" : inProject() ? "milestones" : "plans", state: pl.state, error: pl.error, truncated: pl.truncated, problems: pl.problems,
      items: pl.items.map(listItem), selected: selectedPlanId(), filter: st.filter, query: st.query,
      pins: { milestones: hasMilestones() ? { active: inProject() } : null, done: { count: historyCount(), active: inArchive() } },
      tabs: otherTabs(), hidden: st.hidden, showAll: st.showAll, alerts: alertList() };
  }
  function bindModel() {
    if (inArchive() || inProject()) return null;
    const item = planOf(selectedPlanId());
    if (!item) return null;
    const wt = item.worktree || {}, doc = st.pdoc && st.pdoc.id === item.id ? st.pdoc : null;
    return { lang: board.lang(), title: item.title, state: wt.state, reason: wt.reason, name: wt.name || "", branch: wt.branch || "", candidates: wt.candidates || [], newest: wt.reason === "newest",
      readOnly: Boolean(item.readOnly), external: Boolean(item.readOnly), noCopy: linkedVisible(item) && !hasCopy(item), steps: item.steps, page: onBoard(item),
      run: item.readOnly && doc && doc.run ? doc.run : null, doc: doc ? { state: doc.state, html: doc.html } : null };
  }
  function renderPlans() {
    if (!plansView || !plansMode()) return;
    plansRoot.hidden = false;
    plansView.update(listModel());
    renderBind();
  }
  function renderBind() {
    if (!bindView || !plansMode()) return;
    bindView.update(bindModel());
  }
  // The address of the page in the plan mode: `?p=<id>`, `?view=done`, `?view=milestones`; the rest of the query stays.
  function planSearch() {
    if (inArchive()) return searchOf("view=" + VIEW_DONE, location.search);
    if (inProject()) return searchOf("view=" + VIEW_MS, location.search);
    const id = selectedPlanId();
    return searchOf(id ? "p=" + id : "", location.search);
  }
  function syncAddress({ push = false } = {}) {
    if (!plansMode()) return;
    const want = location.pathname + planSearch() + location.hash;
    if (want === location.pathname + location.search + location.hash) return;
    try { history[push ? "pushState" : "replaceState"](null, "", want); } catch { /* the address stays */ }
  }
  // What choosing a plan means for the page: the tab and the path for the board of its worktree, or a page of the document.
  function cleanPlans(body) {
    if (!body || !Array.isArray(body.items)) return null;
    const num = (v) => (Number.isInteger(v) && v >= 0 ? v : 0);
    const items = body.items.filter((it) => it && typeof it.id === "string" && PLAN_RE.test(it.id) && typeof it.path === "string" && it.path).slice(0, 1000).map((it) => {
      const wt = it.worktree && typeof it.worktree === "object" ? it.worktree : {};
      const row = { id: it.id, path: text(it.path, 400), title: text(it.title, 400) || text(it.path, 400), status: typeof it.status === "string" ? it.status : "", tab: typeof it.tab === "string" && TAB_RE.test(it.tab) ? it.tab : null,
        readOnly: it.readOnly === true, copyTabs: Array.isArray(it.copyTabs) ? it.copyTabs.filter((id) => typeof id === "string" && TAB_RE.test(id)).slice(0, 64) : null, sha: text(it.sha, 64), mtime: typeof it.mtime === "string" ? it.mtime : "", copies: Math.max(1, num(it.copies)),
        worktree: { id: typeof wt.id === "string" && TAB_RE.test(wt.id) ? wt.id : null, name: text(wt.name, 200), branch: text(wt.branch, 200), state: LINK_STATES.includes(wt.state) ? wt.state : "none", reason: text(wt.reason, 40),
          candidates: Array.isArray(wt.candidates) ? wt.candidates.filter((n) => typeof n === "string").map((n) => text(n, 200)).slice(0, 16) : [] } };
      for (const key of ["card", "release", "milestone"]) if (typeof it[key] === "string" && it[key]) row[key] = text(it[key], 80);
      if (it.awaits === "goImplement") row.awaits = it.awaits;
      if (it.steps && typeof it.steps === "object" && num(it.steps.total) > 0) row.steps = { done: Math.min(num(it.steps.done), num(it.steps.total)), total: num(it.steps.total) };
      return row;
    });
    return { items, truncated: body.truncated === true, problems: Array.isArray(body.problems) ? body.problems.length : 0 };
  }
  async function loadPlans({ silent = false } = {}) {
    if (st.plansApi === false || st.halted || !plansView) return;
    const pl = st.pl;
    if (pl.inflight && silent) return;
    const mine = ++pl.seq;
    pl.inflight = true;
    try {
      const r = await fetch("/api/plans", { cache: "no-store" });
      if (r.status === 404) { st.plansApi = false; pl.state = "ready"; return; }   // an older server has no such route: the row of tabs, as before
      const body = r.ok ? await r.json().catch(() => null) : null;
      if (mine !== pl.seq) return;
      const data = cleanPlans(body);
      if (!r.ok || !data) { if (st.plansApi === null) st.plansApi = false; else { pl.state = pl.items.length ? "ready" : "error"; pl.error = "HTTP " + r.status; } return; }
      const first = st.plansApi !== true;
      st.plansApi = true;
      Object.assign(pl, data, { state: "ready", error: "" });
      reconcilePlans();
      if (first && st.started) {
        if (st.lateAddress) { st.lateAddress = false; if (st.p && !st.archive && !st.ms && planOf(st.p)) choosePlan(st.p, { push: false }); }   // the list came after the first paint (>3 s): the address `?p=` is served now, not dropped
        showPanels();
      }
      renderBar();
    } catch {
      if (mine === pl.seq && st.plansApi === true) { pl.state = pl.items.length ? "ready" : "error"; pl.error = board.t("ui.noConnection"); renderBar(); }
    } finally { if (mine === pl.seq) pl.inflight = false; }
  }
  // The new list against the page: a plan that is gone from the list closes its page of a document; one whose file changed reads the document again.
  function reconcilePlans() {
    if (st.bind && !planOf(st.bind)) { st.bind = null; st.pdoc = null; st.pdocSeq++; showPanels(); }
    if (st.p && !planOf(st.p)) st.p = null;
    const item = st.bind ? planOf(st.bind) : null;
    if (item) loadPlanDoc(item, { live: true });
  }
  // The run of a plan of another repository (`/api/plan-doc` → `run`): only the fields the page shows, cut to their sizes.
  function cleanRun(run) {
    if (!run || typeof run !== "object" || typeof run.id !== "string") return null;
    const ids = (list) => (Array.isArray(list) ? list.filter((v) => typeof v === "string").slice(0, 60).map((v) => text(v, 40)) : []);
    const tests = run.tests && typeof run.tests === "object" && Array.isArray(run.tests.sections) ? { sections: run.tests.sections.slice(0, 30).filter((x) => x && typeof x === "object").map((x) => {
      const c = x.counts && typeof x.counts === "object" ? x.counts : {}, n = (v) => (Number.isInteger(v) && v >= 0 ? v : 0);
      return { step: typeof x.step === "string" ? text(x.step, 40) : "", title: typeof x.title === "string" ? text(x.title, 200) : "", state: typeof x.state === "string" ? text(x.state, 20) : "",
        counts: { passed: n(c.passed), failed: n(c.failed), running: n(c.running), waiting: n(c.waiting) } };
    }) } : null;
    const total = Number.isInteger(run.checkpointsTotal) && run.checkpointsTotal >= 0 ? run.checkpointsTotal : 0;
    return { id: text(run.id, 120), inProgress: ids(run.inProgress), tests, total,
      checkpoints: Array.isArray(run.checkpoints) ? run.checkpoints.slice(0, 40).filter((x) => x && typeof x === "object").map((x) => ({ time: text(x.time, 8), text: text(x.text, 600) })) : [] };
  }
  // `live`: the list was read again. The file of a plan of another repository is the same, but its run (checkpoints, tests of the worktree) grows, so for such a plan that is
  // linked to a visible worktree the document is read again quietly (no `loading` state; a failure keeps what is shown; the page is drawn again only when the answer differs).
  async function loadPlanDoc(item, { live = false } = {}) {
    const key = item.id + "|" + (item.sha || "") + "|" + (item.mtime || "");
    const same = st.pdoc && st.pdoc.key === key && st.pdoc.state !== "error";
    const quiet = same && live && item.readOnly && item.worktree && item.worktree.state === "linked" && st.pdoc.state === "ready" && !st.pdoc.refreshing;
    if (same && !quiet) return;
    const mine = ++st.pdocSeq;
    if (quiet) st.pdoc.refreshing = true;
    else { st.pdoc = { key, id: item.id, state: "loading", html: "" }; renderBind(); }
    try {
      const url = item.readOnly ? "/api/plan-doc?p=" + item.id : item.tab ? "/api/doc?path=" + encodeURIComponent(item.path) + "&tab=" + item.tab : null;
      if (!url) throw new Error("no document");
      const r = await fetch(url, { cache: "no-store" });
      const body = (await r.json().catch(() => ({}))) || {};
      if (mine !== st.pdocSeq) return;
      if (!r.ok) throw new Error("HTTP " + r.status);
      const next = { key, id: item.id, state: "ready", html: typeof body.html === "string" ? body.html : "", run: item.readOnly ? cleanRun(body.run) : null };
      if (quiet && st.pdoc && JSON.stringify([st.pdoc.html, st.pdoc.run]) === JSON.stringify([next.html, next.run])) { st.pdoc.refreshing = false; return; }
      st.pdoc = next;
    } catch {
      if (mine !== st.pdocSeq) return;
      if (quiet && st.pdoc) { st.pdoc.refreshing = false; return; }
      st.pdoc = { key, id: item.id, state: "error", html: "" };
    }
    renderBind();
  }
  // Choosing a plan of the list. A plan realised in a visible worktree shows the page of that worktree (its status, its consents); any other plan is a page of its document.
  function choosePlan(id, { push = true } = {}) {
    const item = planOf(id);
    if (!item) return;
    st.p = id;
    st.archive = false; st.ms = false; st.legacySel = null;
    if (board.closeDialogs) board.closeDialogs();
    if (onBoard(item)) {
      st.bind = null; st.pdoc = null; st.pdocSeq++;
      const tab = item.worktree.id;
      st.plan = item.path;
      if (tab === st.tab || (!st.multi && !held())) { store.set(planKey(), item.path); showPanels(); syncAddress({ push }); renderBar(); refresh(); return; }
      delete st.gone[st.tab];
      st.tab = tab;
      st.unknownId = null;
      store.set("plan:" + tab, item.path);
      st.pendingView = store.get("view:" + tab) || "";
      showPanels();
      syncAddress({ push });
      resetBoard();
      renderBar();
      connect();
      refresh();
      return;
    }
    st.bind = id;
    showPanels();
    syncAddress({ push });
    renderBar();
    loadPlanDoc(item);
  }
  function pinChosen(name) {
    if (name === "done") { if (inArchive()) leaveViews(); else selectArchive(); }
    else if (name === "milestones") { if (inProject()) leaveViews(); else selectProject(); }
  }
  // Back from the finished plans or the milestones to the plans: the page of the plan that was chosen (or the one the board shows).
  function leaveViews() {
    st.archive = false; st.ms = false;
    showPanels();
    syncAddress({ push: true });
    renderBar();
  }
  // The address that follows what the page shows: `?p=<id>` of the plan of the board (the page chose none itself), the redirect of an old `?tab=<id>` (Q5): to the plan of that
  // tab, to „Inne worktree” when the tab has no plan; `?tab=history` and `?tab=milestones` to their views.
  function settleAddress() {
    if (!plansMode() || !st.started || st.pl.state !== "ready") return;
    if (st.legacy) {
      st.legacy = false;
      if (!inArchive() && !inProject() && !st.bind && !selectedPlanId()) { st.showAll = true; st.legacySel = st.tab; renderBar(); }
    }
    syncAddress();
  }
  // A row of the list while the finished plans are shown: it picks the row of the archive view (its preview, its actions with the question).
  function archiveKeyOf(id) {
    const item = planOf(id), row = item ? histOf(item) : null;
    return row ? rowKey(row) : null;
  }
  function chooseFinished(id) {
    const key = archiveKeyOf(id);
    if (key) { archiveSelect(key); renderBar(); return; }
    loadArchive({ silent: true }).then(() => { const k = archiveKeyOf(id); if (k) { archiveSelect(k); renderBar(); } });
  }
  function finishedAction(id) {
    const key = archiveKeyOf(id);
    if (!key) return;
    archiveSelect(key);
    archiveAsk(key);
    renderBar();
  }
  // The row of the tabs is sticky: the header of the page sticks below it (`--wt-h` is its height, 0 when the bar is hidden). The height changes with the fonts
  // and the width of the window, so it is read again after a resize of the row itself.
  function syncBarHeight() {
    const root = document.documentElement;
    if (!root.style || typeof root.style.setProperty !== "function") return;
    const top = (st.multi || loneBar()) && barRoot && !barRoot.hidden ? barRoot.firstElementChild : null;   // the host of the row and the list of hidden worktrees
    const row = top ? top.firstElementChild : null;
    root.style.setProperty("--wt-h", (row ? Math.ceil(row.offsetHeight || 0) : 0) + "px");
    if (typeof ResizeObserver === "function") {
      if (!st.ro) st.ro = new ResizeObserver(() => syncBarHeight());
      st.ro.disconnect();
      if (row) st.ro.observe(row);
    }
  }
  if (document.fonts && document.fonts.ready && typeof document.fonts.ready.then === "function") document.fonts.ready.then(() => syncBarHeight());
  // A consent that finished after the user had gone to another tab: the page of that tab is not touched, the bar says how it ended and the flags are fetched again.
  function reportOther(tab, word, ok, reason) {
    if (!tab || tab === st.tab) return;
    st.outcome = { ok, word: String(word || ""), name: st.names[tab] ? st.names[tab].name : tab, reason: String(reason || "").slice(0, 200) };
    refresh();
    renderBar();
  }
  function dismiss(key) {
    if (key === "outcome") st.outcome = null;
    if (key === "note") store.set("terminalNote", "1");
    if (key === "unknown") st.unknownId = null;
    renderBar();
  }
  // Why a tab left the view: `inactive` and `limit` are worktrees that still exist (hidden, to attach again); anything else reads as removed or detached.
  const goneWhy = (value) => (value === "inactive" || value === "limit" ? value : "");
  const goneSuffix = (id) => { const why = st.gone[id] ? st.gone[id].reason : ""; return why === "inactive" ? "Inactive" : why === "limit" ? "Limit" : ""; };
  function markGone(id, reason) {
    if (!id) return;
    let why = goneWhy(reason);
    if (reason === undefined && st.hidden && st.names[id]) { const item = st.hidden.find((x) => x.name === st.names[id].name); why = item ? goneWhy(item.reason) : ""; }   // the list says it too: the tab is among the hidden worktrees
    if (st.gone[id]) { if (why && !st.gone[id].reason) { st.gone[id].reason = why; renderBar(); } return; }
    st.gone[id] = { name: st.names[id] ? st.names[id].name : id, reason: why };
    if (id === st.tab) { if (st.es) { st.es.close(); st.es = null; } stopPolling(); }   // nothing to follow: no stream and no poll for a tab that is gone
    renderBar();
  }
  function tabMissing(id, reason) { markGone(id, reason); loadTabs({ resume: false }); }   // no restart of the stream from here: the list and the status may disagree for a moment
  // The list of the tabs (`/api/tabs`, no token): the server may gain or lose a tab at any moment. A server without the route (404) or with another shape is a
  // one-tab server for this page; a network error changes nothing (the next poll tries again).
  async function loadTabs({ resume = true } = {}) {
    if (!st.tabsApi || st.halted) return;
    try {
      const r = await fetch("/api/tabs", { cache: "no-store" });
      if (r.status === 404) { st.tabsApi = false; return; }   // an older server has no such route; any other failure is tried again at the next poll
      if (!r.ok) return;
      const data = await r.json();
      if (!data || !Array.isArray(data.tabs)) { st.tabsApi = false; return; }
      const list = data.tabs.filter((tab) => tab && typeof tab.id === "string" && TAB_RE.test(tab.id) && typeof tab.name === "string")
        .map((tab) => ({ id: tab.id, name: tab.name, branch: typeof tab.branch === "string" ? tab.branch : "", kind: tab.kind,
          history: Number.isInteger(tab.history) && tab.history >= 0 ? tab.history : null }));   // `history`: a hint of the counter (done + archived plans of the tab), not the number of rows of /api/history; none = an older server
      st.tabs = list;
      for (const tab of list) { st.names[tab.id] = { name: tab.name }; delete st.gone[tab.id]; }
      st.current = TAB_RE.test(data.current) ? data.current : list.length ? list[0].id : null;
      // worktrees that have no tab (not attached, without a trace, inactive, over the limit): optional, only what the server lists
      st.hidden = Array.isArray(data.hidden) ? data.hidden.filter((item) => item && typeof item.name === "string").map((item) => ({ name: item.name,
        lastActivity: typeof item.lastActivity === "string" ? item.lastActivity : null, reason: typeof item.reason === "string" ? item.reason : "" })).slice(0, 64) : null;
      const wasMulti = st.multi, wasHeld = held();
      const drawn = !wasMulti && st.listed ? st.tab : null;   // the tab on the page of a one-tab server; before the first list the page shows the default one
      st.listed = true;
      st.multi = list.length > 1;
      if (!st.tab) st.tab = st.current;
      else if (!list.some((tab) => tab.id === st.tab) && !st.gone[st.tab]) {
        if (!st.names[st.tab]) {   // the address names a tab the server never had: the default tab, and the address says so
          st.unknownId = st.tab; st.tab = st.current;
          try { history.replaceState(null, "", location.pathname + (plansMode() ? searchOf("", location.search) : searchWith(location.search, st.tab)) + location.hash); } catch { /* the address stays */ }
        } else markGone(st.tab);   // a tab the page knew has gone
      }
      if (!st.multi && wasMulti && !plansMode()) st.archive = false;   // one tab: no History (the list of plans has the finished plans for one tab too)
      if (st.multi && !wasMulti) {   // a second tab appeared: the plan is remembered per tab from now on
        st.plan = store.get("plan:" + st.tab) ?? (st.tab === st.current ? store.get("plan") : null);
        if (st.started) {   // the list came late: what is on the page is the default tab; if the address names another one, start over with its own renderer and view
          if (st.tab !== (drawn || st.current)) { resetBoard(); st.pendingView = store.get("view:" + st.tab) || ""; }
          refresh(); connect();
        }
      }
      if (!st.multi && wasMulti && !held()) { st.plan = store.get("plan"); if (st.started) { resetBoard(); refresh(); connect(); } }
      if (!st.multi && wasMulti && held() && readTab() === HIST) {   // the History went with the second tab: the page is back on its (gone) tab, and the address says so
        try { history.replaceState(null, "", location.pathname + searchWith(location.search, st.tab) + location.hash); } catch { /* the address stays */ }
      }
      if (resume && st.started && (st.multi || wasHeld) && st.tab && !st.es && !st.gone[st.tab] && "EventSource" in window) { refresh(); connect(); }   // the stream was dropped for a tab that was gone and the tab is listed again
      showPanels();
      renderBar();
      refreshHistoryCount();
      if (st.started && st.archive && st.multi && !wasMulti) loadArchive();
    } catch { /* no connection: the page shows it through the live state */ }
  }
  // The page of the tab or the history: one of the two roots is shown (the renderer of the tab stays alive behind the history, so nothing of the tab is lost).
  function showPanels() {
    const archive = inArchive(), project = inProject();
    appRoot.hidden = archive || project || (plansMode() && Boolean(st.bind));   // a plan without the page of a worktree is a page of a document (the line of the binding)
    if (histRoot) histRoot.hidden = !archive;
    if (msRoot) msRoot.hidden = !project;
    // A question of the History never stays behind a hidden panel: it is a window in the top layer, which would block the page of the tab.
    if (!archive && st.hist.confirm && arch) { if (!st.hist.confirm.busy) st.hist.confirm = null; arch.update(archiveModel()); }
  }
  function selectArchive({ push = true } = {}) {
    if (!(st.multi || plansMode()) || st.archive || !arch) return;
    st.archive = true;
    st.ms = false;
    if (board.closeDialogs) board.closeDialogs();
    if (push) { try { history.pushState(null, "", location.pathname + (plansMode() ? searchOf("view=" + VIEW_DONE, location.search) : searchWith(location.search, HIST))); } catch { /* the address stays */ } }
    showPanels();
    renderBar();
    loadArchive();
  }
  // The milestones of the project, over the page of the tab (its renderer stays alive behind them, like behind the History). `focus` = the package a plan links to.
  function selectProject({ push = true, focus = null } = {}) {
    if (!hasMilestones() || !msView) return;
    if (focus) st.msFocus = focus;
    const was = inProject();
    st.ms = true; st.archive = false;
    if (board.closeDialogs) board.closeDialogs();
    if (push && !was) { try { history.pushState(null, "", location.pathname + (plansMode() ? searchOf("view=" + VIEW_MS, location.search) : searchWith(location.search, MS))); } catch { /* the address stays */ } }
    showPanels();
    renderBar();
  }
  // `?tab=milestones` without the view (no milestones in the status, an older renderer): the address names the tab the page shows instead.
  function leaveMilestoneAddress() {
    if (readTab() !== MS && readView() !== VIEW_MS) return;
    const search = plansMode() ? searchOf("", location.search) : st.multi || held() ? searchWith(location.search, st.tab || st.current) : searchWithout(location.search);
    try { history.replaceState(null, "", location.pathname + search + location.hash); } catch { /* the address stays */ }
  }
  // Back or Forward to `?tab=milestones`: the view when there is one; otherwise the page of the tab (out of the History too) and its address.
  function popToProject() {
    if (hasMilestones() && msView) { selectProject({ push: false }); return; }
    st.ms = false;
    if (inArchive()) { st.archive = false; showPanels(); renderBar(); }
    leaveMilestoneAddress();
  }
  function renderProject() {
    if (!msView || !inProject() || !st.data) return;
    const d = st.data;
    msView.update({ ...viewAccount(), lang: board.lang(), source: d.milestoneSource && typeof d.milestoneSource === "object" ? d.milestoneSource : null, milestones: d.milestones,
      releases: Array.isArray(d.releases) ? d.releases : [], findings: Array.isArray(d.milestoneFindings) ? d.milestoneFindings : [],
      tabs: st.tabs.map((tab) => ({ id: tab.id, name: tab.name })), docs: st.tabs.some((tab) => tab.kind === "main"), focus: st.msFocus });
  }
  // A document of the milestones lives in the tab of the main directory (the source checkout): the page goes there, to the document view.
  function openProjectDoc(path) {
    const main = st.tabs.find((tab) => tab.kind === "main");
    if (!main || typeof path !== "string" || !path) return;
    const view = "docs:" + path;
    if (main.id === st.tab || (!st.multi && !held())) {   // a gone tab has no documents: the choice goes to the tab of the main directory
      selectTab(st.tab || main.id);
      board.setDoc(path); board.setView("docs", false);
      try { history.replaceState(null, "", location.pathname + location.search + "#" + encodeURIComponent(view)); } catch { /* the address stays */ }
      return;
    }
    selectTab(main.id);
    st.pendingView = view;   // applied when the status of the main tab has been drawn
    try { history.replaceState(null, "", location.pathname + location.search + "#" + encodeURIComponent(view)); } catch { /* the address stays */ }
  }
  function selectTab(id, { push = true } = {}) {
    if (!TAB_RE.test(id) || !(st.multi || plansMode() || (st.ms && id === st.tab) || (held() && st.tabs.some((tab) => tab.id === id)))) return;   // one tab left: only the choice that leaves a gone tab or the milestones
    if (id === st.tab && (st.archive || st.ms)) {   // back from the history (the milestones) to the tab the page was on: its renderer is still there
      st.archive = false;
      st.ms = false;
      const view = store.get("view:" + id) || "";
      const search = plansMode() ? searchOf("", location.search) : st.multi || held() ? searchWith(location.search, id) : searchWithout(location.search);
      if (push) { try { history.pushState(null, "", location.pathname + search + (view ? "#" + view : "")); } catch { /* the address stays */ } }
      showPanels();
      renderBar();
      return;
    }
    if (id === st.tab) return;
    st.archive = false;
    st.ms = false;
    showPanels();
    delete st.gone[st.tab];
    st.tab = id;
    st.p = null;
    st.unknownId = null;
    st.plan = st.multi ? store.get("plan:" + id) ?? (id === st.current ? store.get("plan") : null) : store.get("plan");
    const saved = push ? store.get("view:" + id) || "" : decodeHash();
    st.pendingView = saved;   // applied when the status of THIS tab has been drawn
    if (push) { try { history.pushState(null, "", location.pathname + (plansMode() ? searchOf("", location.search) : searchWith(location.search, id)) + (saved ? "#" + saved : "")); } catch { /* the address stays */ } }
    st.bind = null;
    resetBoard();
    renderBar();
    connect();
    refresh();
  }
  // A new renderer for the tab: empty until the status of the tab arrives (no button of the tab that was left is clickable meanwhile).
  function resetBoard() {
    board.destroy();
    board = makeBoard();
    board.setDescriptions(st.desc || {});
    board.syncTheme();
    board.setLive(st.live);
    board.setVisible(document.visibilityState !== "hidden");
    st.data = null;   // (st.light stays: it lists every tab, the new renderer needs it for the bar)
  }
  const decodeHash = () => { try { return decodeURIComponent(location.hash.slice(1)); } catch { return ""; } };
  // The view the address (or the remembered view of the tab) names: `docs:<path>`, `tests[:<step>]`, `questions`, `prototypes`, else the progress.
  function applyDoc(hash) { if (hash.startsWith("docs:")) board.setDoc(hash.slice(5)); if (hash.startsWith("tests")) board.setTestsStep(hash.startsWith("tests:") ? hash.slice(6) : null); }
  function applyView(hash, reset) {
    if (reset) { board.setDoc(null); board.setTestsStep(null); applyDoc(hash); }
    if (hash.startsWith("docs")) board.setView("docs", false); else if (hash === "questions" || hash === "prototypes") board.setView(hash, false);
    else if (hash.startsWith("tests")) board.setView("tests", false); else if (reset) board.setView("progress", false);
  }

  // ------------------------------------------------------------------ Historia: zakończone plany wszystkich zakładek (GET /api/history, POST /api/plan-status)
  // The list is read by everybody. A status change needs the session with the role `approver` (CSRF in the header of that one request, never in the model of
  // the view) and names the tab that OWNS the file of the row. An answer that arrives after the user left, or after a newer load, is dropped.
  const PLAN_STATES = ["done", "archived", "approved"];
  // code of a refusal -> the key `ui.history.err.<key>` of the catalog
  const PLAN_ERRORS = { login_required: "loginRequired", session_expired: "sessionExpired", forbidden_role: "forbiddenRole", consent_refused: "consentRefused",
    password_change_required: "passwordChange", consent_context: "consentContext", audit_unavailable: "auditUnavailable", approvals_disabled: "approvalsOff",
    approvalsOff: "approvalsOff", badRequest: "badRequest", planGone: "planGone", shaMismatch: "shaMismatch", statusNotAllowed: "statusNotAllowed",
    notAbandoned: "notAbandoned", tabChanged: "tabChanged", locked: "locked", tabGone: "tabGone", auditRefused: "auditRefused", serverError: "serverError" };
  const text = (v, max) => (typeof v === "string" ? v.slice(0, max || 400) : "");
  const rowKey = (item) => item.tab + "|" + item.path;
  function cleanArchive(body) {   // the shape of GET /api/history; a row of another shape is dropped, not drawn
    if (!body || !Array.isArray(body.items) || !Array.isArray(body.tabs)) return null;
    const tabs = body.tabs.filter((tab) => tab && typeof tab.id === "string" && TAB_RE.test(tab.id) && typeof tab.name === "string")
      .map((tab) => ({ id: tab.id, name: text(tab.name, 200), branch: text(tab.branch, 200), main: Boolean(tab.main) })).slice(0, 64);
    const items = body.items.filter((it) => it && typeof it.tab === "string" && TAB_RE.test(it.tab) && typeof it.path === "string" && it.path && PLAN_STATES.includes(it.status) && typeof it.sha === "string")
      .map((it) => ({ tab: it.tab, tabName: text(it.tabName, 200), path: text(it.path, 400), title: text(it.title, 400), status: it.status, sha: text(it.sha, 64),
        copyTabs: Array.isArray(it.copyTabs) ? it.copyTabs.filter((id) => typeof id === "string" && TAB_RE.test(id)).slice(0, 64) : [it.tab],
        abandoned: Boolean(it.abandoned), action: it.action === "archive" || it.action === "unarchive" || it.action === "abandon" ? it.action : null,
        restoreTo: it.restoreTo === "approved" ? "approved" : null, mtime: typeof it.mtime === "string" ? it.mtime : "" }))
      .slice(0, 1000);
    for (const it of items) it.copies = Math.max(1, it.copyTabs.length);
    return { here: Boolean(body.here), truncated: Boolean(body.truncated), count: Number.isFinite(body.count) ? body.count : items.length, tabs, items };
  }
  const archiveItem = (key) => (st.hist.data ? st.hist.data.items.find((it) => rowKey(it) === key) || null : null);
  const archiveTabName = (id, fallback) => (st.names[id] ? st.names[id].name : fallback || id);
  const archiveCanAct = (item) => Boolean(item.action && st.hist.data && st.hist.data.here && !st.gone[item.tab] && canConsent());
  const archiveWhy = () => (sess.state !== "user" ? "login" : sess.user.mustChange ? "password" : canConsent() ? null : "role");
  function archiveModel() {
    const hs = st.hist, data = hs.data;
    const itemModel = (it) => ({ key: rowKey(it), title: it.title, path: it.path, status: it.status, copies: it.copies, copyNames: it.copyTabs.map((id) => archiveTabName(id)),
      ownerName: archiveTabName(it.tab, it.tabName), abandoned: it.abandoned, action: it.action, restoreTo: it.restoreTo, canAct: archiveCanAct(it),
      why: !it.action ? null : !data.here ? "viewer" : archiveWhy(), mtime: it.mtime, selected: hs.sel === rowKey(it) });
    const model = { lang: board.lang(), state: hs.state === "idle" ? "loading" : hs.state, error: hs.error, stale: hs.stale, refreshing: hs.refreshing, groups: [], count: 0, truncated: false, more: 0,
      preview: null, confirm: null, notice: hs.notice, ...viewAccount() };
    if (!data) return model;
    const shown = data.items.slice(0, hs.limit);
    model.groups = data.tabs.map((tab) => ({ id: tab.id, name: archiveTabName(tab.id, tab.name), branch: tab.branch, main: tab.main, items: shown.filter((it) => it.tab === tab.id).map(itemModel) }));
    model.count = data.count; model.truncated = data.truncated; model.more = Math.max(0, data.items.length - shown.length);
    const sel = hs.sel ? archiveItem(hs.sel) : null;
    if (sel && hs.preview && hs.preview.key === hs.sel) {
      const pv = hs.preview;
      model.preview = { state: pv.state, item: itemModel(sel), html: pv.state === "ready" ? pv.html : "", error: pv.error, truncated: pv.truncated };
      if (hs.confirm && st.archive) model.confirm = { action: hs.confirm.action, restoreTo: sel.restoreTo, title: sel.title || sel.path, tab: archiveTabName(sel.tab, sel.tabName), sha: sel.sha, busy: hs.confirm.busy,
        copyNames: sel.copyTabs.filter((id) => id !== sel.tab).map((id) => archiveTabName(id)) };
    }
    return model;
  }
  function renderArchive() {
    if (arch && inArchive()) arch.update(archiveModel());
  }
  async function loadArchive({ silent = false } = {}) {
    const hs = st.hist;
    if (hs.inflight && silent) { hs.again = true; return; }   // one silent load at a time: a burst of `change` is one more load afterwards
    const mine = ++hs.seq;
    hs.inflight = true;
    hs.refreshing = Boolean(hs.data);
    if (!hs.data) hs.state = "loading";
    renderArchive();
    try {
      const r = await fetch("/api/history", { cache: "no-store" });
      const body = (await r.json().catch(() => ({}))) || {};
      if (mine !== hs.seq) return;   // a newer load took over
      if (!r.ok) throw new Error(text(body && body.error, 300) || "HTTP " + r.status);
      const data = cleanArchive(body);
      if (!data) throw new Error(board.t("ui.httpError", { status: r.status }));
      hs.data = data; hs.state = "ready"; hs.error = ""; hs.stale = ""; st.hcount.value = data.count; st.hcount.at = Date.now();
      reconcileArchive();
    } catch (err) {
      if (mine !== hs.seq) return;
      const message = (err && err.message) || board.t("ui.noConnection");
      if (hs.data) hs.stale = message; else { hs.state = "error"; hs.error = message; }
    } finally {
      if (mine === hs.seq) { hs.refreshing = false; hs.inflight = false; renderBar(); if (hs.again) { hs.again = false; loadArchive({ silent: true }); } }
    }
  }
  // The new list against what the page holds: a row that is gone (or changed under an open question) closes the selection or the question.
  function reconcileArchive() {
    const hs = st.hist, item = hs.sel ? archiveItem(hs.sel) : null;
    if (hs.sel && !item) { hs.sel = null; hs.preview = null; if (hs.confirm && !hs.confirm.busy) { hs.confirm = null; hs.notice = { kind: "warn", title: ["ui.history.err.planGone", {}], body: null }; } return; }
    if (item && hs.confirm && !hs.confirm.busy && (item.sha !== hs.confirm.sha || item.action !== hs.confirm.action)) {
      hs.confirm = null; hs.notice = { kind: "warn", title: ["ui.history.err.shaMismatch", {}], body: null };
    }
    if (item && hs.preview && hs.preview.sha !== item.sha) loadArchivePreview(item);
  }
  const plainTitle = (item) => (item.title || item.path).replace(/`/g, "'");
  function archiveSelect(key) {
    const item = archiveItem(key), hs = st.hist;
    if (!item || (hs.confirm && hs.confirm.busy)) return;   // while a change is in flight the page stays on its row
    if (hs.sel === key && hs.preview && hs.preview.state !== "error") return;   // the same row again retries a preview that failed
    hs.sel = key; hs.confirm = null;
    loadArchivePreview(item);
  }
  async function loadArchivePreview(item) {
    const hs = st.hist, mine = ++hs.pseq, key = rowKey(item);
    hs.preview = { key, sha: item.sha, state: "loading", html: "", error: "", truncated: false };
    renderArchive();
    try {
      const r = await fetch("/api/doc?path=" + encodeURIComponent(item.path) + "&tab=" + item.tab, { cache: "no-store" });   // the root of the OWNER of the row
      const body = (await r.json().catch(() => ({}))) || {};
      if (mine !== hs.pseq) return;   // another plan was picked meanwhile
      if (!r.ok) throw new Error(text(body && body.error, 300) || "HTTP " + r.status);
      hs.preview = { key, sha: item.sha, state: "ready", html: typeof body.html === "string" ? body.html : "", error: "", truncated: Boolean(body.truncated) };
    } catch (err) {
      if (mine !== hs.pseq) return;
      hs.preview = { key, sha: item.sha, state: "error", html: "", error: (err && err.message) || board.t("ui.noConnection"), truncated: false };
    }
    renderArchive();
  }
  function archiveRetryPreview() {
    const hs = st.hist, item = hs.sel ? archiveItem(hs.sel) : null;
    if (item && hs.preview && hs.preview.state === "error") loadArchivePreview(item);
  }
  function archiveAsk(key) {
    const item = archiveItem(key), hs = st.hist;
    if (!item || !archiveCanAct(item) || hs.flight.has(key) || (hs.confirm && hs.confirm.busy)) return;
    hs.notice = null;
    hs.confirm = { key, action: item.action, sha: item.sha, busy: false };
    renderArchive();
  }
  async function archiveConfirm() {
    const hs = st.hist, ask = hs.confirm;
    if (!ask || ask.busy) return;
    const item = archiveItem(ask.key);
    if (!item || item.sha !== ask.sha || item.action !== ask.action || !archiveCanAct(item)) {
      hs.confirm = null;
      const why = archiveWhy();   // the right was lost while the question was open: say so, nothing is sent
      if (item && why) hs.notice = { kind: "error", title: ["ui.history.failedTitle", { title: plainTitle(item) }],
        body: ["ui.history.err." + (why === "role" ? "forbiddenRole" : why === "password" ? "passwordChange" : sess.expired ? "sessionExpired" : "loginRequired"), {}] };
      renderArchive();
      return;
    }
    const owner = item.tab, title = plainTitle(item);
    if (hs.flight.has(ask.key)) return;   // one write per row at a time
    hs.flight.add(ask.key);
    ask.busy = true;
    renderArchive();
    let notice;
    try {
      const r = await fetch("/api/plan-status", { method: "POST", cache: "no-store", credentials: "same-origin", headers: writeHeaders(),
        body: JSON.stringify({ tab: owner, path: item.path, sha: item.sha, action: ask.action }) });
      const body = (await r.json().catch(() => ({}))) || {};
      if (r.ok) {
        const to = PLAN_STATES.includes(body.to) ? body.to : ask.action === "unarchive" ? "done" : "archived";
        notice = body && body.auditFailed
          ? { kind: "warn", title: ["ui.history.auditFailedTitle", { title }], body: ["ui.history.auditFailedBody", { tab: archiveTabName(owner, item.tabName) }] }
          : { kind: "info", title: ["ui.history.doneTitle", { title, to: board.t("ui.history.status." + to) }], body: null };
      } else {
        const code = typeof body.code === "string" && Object.prototype.hasOwnProperty.call(PLAN_ERRORS, body.code) ? body.code : "";
        afterRefusal(code, owner, body && body.reason);
        notice = { kind: "error", title: ["ui.history.failedTitle", { title }], bodyText: text(body && body.error, 300),
          body: code ? ["ui.history.err." + PLAN_ERRORS[code] + (code === "tabGone" ? goneSuffix(owner) : ""), { tab: archiveTabName(owner, item.tabName) }]   // a known code: the text of the catalog, not the server's
            : text(body && body.error, 300) ? null : ["ui.history.err.other", { status: r.status }] };   // an unknown code: the server's text, or the generic line without one
      }
    } catch {
      notice = { kind: "error", title: ["ui.history.networkTitle", { title }], body: ["ui.history.err.network", {}] };   // it is not known whether the change was written
    }
    hs.flight.delete(ask.key);
    if (hs.confirm === ask) hs.confirm = null;
    hs.notice = notice;
    renderBar();
    loadArchive({ silent: true });   // whatever the answer: the list is read again (the owner tab gets the usual `change` of its stream)
    loadPlans({ silent: true });
    refresh();
  }

  // ------------------------------------------------------------------ dane
  // On a server with several tabs the finished plans (done, archived) are listed in the History tab, not in the plan menu of a tab; the plan the page shows stays.
  function withoutFinishedPlans(data) {
    if (!Array.isArray(data.plans)) return data;
    const shown = data.plan && data.plan.path;
    return { ...data, plans: data.plans.filter((p) => !p || (p.status !== "done" && p.status !== "archived") || p.path === shown) };
  }
  async function refresh() {
    if (st.halted) return null;   // the stop screen of the certificate connection: nothing is asked for
    if (st.tab && st.gone[st.tab]) return null;   // the tab is gone: nothing to ask for until the list of tabs has it again
    if (st.fetching) { st.again = true; return st.fetching; }
    st.fetching = (async () => {
      const asked = tabId();
      const q = (st.plan ? "?plan=" + encodeURIComponent(st.plan) : "") + (asked ? (st.plan ? "&" : "?") + "tab=" + asked : "");
      try {
        const r = await fetch("/api/status" + q, { cache: "no-store" });
        if (r.status === 404 && asked) {
          const body = await r.json().catch(() => ({}));
          if (body && body.code === "unknownTab") {   // the worktree is gone (or excluded): the server answered, so the connection is alive
            st.lastFetchOk = Date.now();
            if (st.live === "down") setLive("polling");
            tabMissing(asked); return;
          }
        }
        if ((r.status === 401 || r.status === 403) && certMode()) {
          const body = await r.json().catch(() => ({}));
          if (body && CERT_GATE_CODES.includes(body.code)) { await certGateStop(body); return; }
        }
        if (!r.ok) throw new Error("HTTP " + r.status);
        const data = await r.json();
        if (asked !== tabId()) { st.again = true; return; }   // the answer of a tab the user has left: fetch the current one
        st.certTried = false;   // a read that was answered: the next loss of the session may be tried once again
        st.lastFetchOk = Date.now();
        // `lang` of the status (project language; absent in an older server = pl) is the language of the page for assistive technology and hyphenation
        document.documentElement.lang = typeof data.lang === "string" && /^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$/.test(data.lang) ? data.lang : "pl";
        if (st.plan && !(data.plans || []).some((p) => p.path === st.plan)) { st.plan = null; st.p = null; store.set(planKey(), null); }
        st.data = data;
        st.light = {};
        if (Array.isArray(data.worktrees)) for (const w of data.worktrees) if (w && typeof w.id === "string") { st.light[w.id] = Boolean(w.waiting); st.wt[w.id] = { lastActivity: typeof w.lastActivity === "string" ? w.lastActivity : null }; }   // the light flag of the other tabs
        st.pack = { lang: data.lang, texts: data.texts };
        board.update(st.multi ? withoutFinishedPlans(data) : data);
        st.msKnown = Array.isArray(data.milestones);
        if (st.ms && !hasMilestones()) {   // the project has no milestones (any more), or the renderer has no view of them: the page of the tab, and the address says so
          st.ms = false;
          leaveMilestoneAddress();
        }
        showPanels();
        if (st.pendingView !== null) { const view = st.pendingView; st.pendingView = null; applyView(view, true); }   // the remembered view of the tab, after ITS status
        renderBar();
        settleAddress();
        if (st.live === "down") setLive(st.es && st.es.readyState === 1 ? "live" : "polling");
      } catch (e) {
        if (st.live !== "live") setLive("down");
      } finally {
        st.fetching = null;
        if (st.again) { st.again = false; refresh(); }
      }
    })();
    return st.fetching;
  }

  // ------------------------------------------------------------------ na żywo
  function setLive(mode) {
    st.live = mode;
    board.setLive(mode);
    renderBar();
  }
  function startPolling() {
    if (st.pollTimer) return;
    st.pollTimer = setInterval(refresh, POLL_MS);
  }
  function stopPolling() { clearInterval(st.pollTimer); st.pollTimer = null; }
  function connect() {   // one stream, for the tab on the page
    if (st.tab && st.gone[st.tab]) { if (st.es) { st.es.close(); st.es = null; } stopPolling(); return; }   // a tab that is gone has no stream
    if (certMode() || !("EventSource" in window)) { setLive("polling"); startPolling(); return; }   // no stream on the certificate listener (it is off there): the poll asks, and the session is checked at every request
    if (st.es) st.es.close();
    const es = new EventSource("/events" + tabQuery(true));
    st.es = es;
    const seen = () => { st.lastEvent = Date.now(); };
    es.addEventListener("hello", () => { seen(); setLive("live"); stopPolling(); loadSession(); refresh(); });   // a restarted server has forgotten every session
    es.addEventListener("change", () => { seen(); refresh(); loadPlans({ silent: true }); if (inArchive()) loadArchive({ silent: true }); });
    es.addEventListener("ping", seen);
    es.onerror = () => {
      if (st.es !== es) return;   // a stream that was closed on purpose (the tab is gone, or another tab was chosen) says nothing about the connection
      setLive(st.lastFetchOk && Date.now() - st.lastFetchOk < 30000 ? "polling" : "down");
      startPolling();
      if (es.readyState === 2) setTimeout(connect, POLL_MS);
    };
  }
  setInterval(() => { // tunel potrafi „zawisnąć” bez błędu: brak pingów = połącz ponownie
    if (st.es && st.live === "live" && Date.now() - st.lastEvent > WATCHDOG_MS) { setLive("polling"); startPolling(); connect(); }
  }, 5000);
  // The list of the tabs follows the server (a worktree added or removed); the flags of the other tabs come with the status, so it is fetched now and then.
  setInterval(() => { loadTabs(); loadPlans({ silent: true }); if (st.multi && st.live === "live" && ++st.beat % 3 === 0) refresh(); }, POLL_MS);
  // The History tab has no stream of its own: it follows `change` of the tab on the page (above) and this poll, only while it is shown and the page is visible.
  setInterval(() => { if (inArchive() && document.visibilityState !== "hidden") loadArchive({ silent: true }); }, ARCHIVE_POLL_MS);

  // The session ends by itself (idle, maximum) or from another tab: asked now and then, only while the page is visible.
  setInterval(() => { if (document.visibilityState !== "hidden" && !st.halted) loadSession(); }, SESSION_POLL_MS);
  // The session of the owner identity is renewed while the page is open (a refused renewal: the page asks for the session again).
  setInterval(() => { if (certActive()) certSession().then((res) => { if (!res.ok) loadSession({ lost: true }); }).catch(() => {}); }, OWNER_RENEW_MS);   // the same idle limit as the owner session
  setInterval(() => { if (ownerActive()) identitySession(false).then((ok) => { if (!ok) loadSession({ lost: true }); }).catch(() => {}); }, OWNER_RENEW_MS);

  // ------------------------------------------------------------------ opisy elementów, zdarzenia dokumentu, zegar
  fetch("/api/descriptions", { cache: "no-store" }).then((r) => r.json()).then((x) => { st.desc = x; board.setDescriptions(x); }).catch(() => { board.setDescriptions({}); });
  document.addEventListener("keydown", (e) => {
    if (!inArchive() && !inProject()) { board.handleKey(e); return; }
    // The page of the tab is hidden behind the History (the milestones): its keys (views, Escape) do nothing there; the theme key stays.
    const t = e.target;
    if ((t && typeof t.closest === "function" && t.closest("input, textarea, select, [contenteditable]")) || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "t" || e.key === "T") theme.toggle();
  });
  document.addEventListener("click", () => board.closeMenu());
  document.addEventListener("visibilitychange", () => { board.setVisible(document.visibilityState !== "hidden"); if (document.visibilityState !== "hidden") refreshHistoryCount(); if (document.visibilityState !== "hidden") loadSession(); if (inArchive() && document.visibilityState !== "hidden") loadArchive({ silent: true }); }); // odliczanie toastu stoi w tle
  board.setVisible(document.visibilityState !== "hidden");
  window.addEventListener("scroll", () => board.hideTip(), { passive: true });
  window.addEventListener("resize", syncBarHeight);
  if (darkQuery && darkQuery.addEventListener) darkQuery.addEventListener("change", () => board.syncTheme());
  setInterval(() => board.tick(), 1000);

  // Stary adres z tokenem wklejony do tej samej karty zmienia tylko fragment: bez przeładowania, więc usuwamy go tu.
  window.addEventListener("hashchange", () => { if (dropTokenFromHash()) { sess.legacy = true; if (board.sessionChanged) board.sessionChanged(); } });
  // Back from the sign-in page out of the browser's cache: the session is asked for again.
  window.addEventListener("pageshow", (e) => { if (e && e.persisted) loadSession(); });
  // Back and forward move between the tabs the page has shown (the address `?tab=<id>` is the state).
  window.addEventListener("popstate", () => {
    if (plansMode()) { popToAddress(); return; }
    const id = readTab();
    if (!st.multi) {   // one tab: Back and Forward never change the content by themselves; they can only choose the tab that is left instead of a gone one
      if (held()) {   // also back to the milestones, and from them to the page of the gone tab that lies under them
        const to = id || st.current;
        if (id === MS) popToProject();
        else if ((st.ms && to === st.tab) || st.tabs.some((tab) => tab.id === to)) selectTab(to, { push: false });
      }
      else if (id === MS) popToProject();
      else if (st.ms) selectTab(st.tab, { push: false });
      else if (st.tab && id && id !== st.tab) { try { history.replaceState(null, "", location.pathname + searchWith(location.search, st.tab) + location.hash); } catch { /* the address stays */ } }
      return;
    }
    if (id === HIST) { selectArchive({ push: false }); return; }
    if (id === MS) { popToProject(); return; }
    selectTab(id && st.tabs.some((tab) => tab.id === id) ? id : st.current, { push: false });
  });

  // The first address of the plan mode (before the first status): `?p=<id>` chooses the plan, so the board starts on the worktree of that plan.
  function startPlanAddress() {
    const item = st.p && !st.archive && !st.ms ? planOf(st.p) : null;
    if (!item) { st.p = null; return; }
    if (onBoard(item)) {
      st.tab = item.worktree.id; st.plan = item.path;
      st.pendingView = store.get("view:" + st.tab) || "";
    } else { st.bind = item.id; showPanels(); loadPlanDoc(item); }
  }
  // Back or Forward in the plan mode: the address names a view (`?view=`), a plan (`?p=`), an old tab (`?tab=`) or nothing (the page of the board as it is).
  function popToAddress() {
    const view = readView(), old = readTab(), id = readPlanId();
    if (view === VIEW_DONE || old === HIST) { if (inArchive()) return; st.archive = true; st.ms = false; if (board.closeDialogs) board.closeDialogs(); showPanels(); renderBar(); loadArchive(); return; }
    if (view === VIEW_MS || old === MS) { popToProject(); return; }
    if (st.archive || st.ms) { st.archive = false; st.ms = false; showPanels(); renderBar(); }
    if (id && planOf(id)) { choosePlan(id, { push: false }); return; }
    syncAddress();
  }

  // ------------------------------------------------------------------ start
  (async () => {
    // never rejects; a server that does not answer the list in time is a one-tab server for now (the poll corrects it): which tabs the server has decides what every request carries
    // The server decides what the page is (`identity.cert` of the session), not the protocol: a plain server behind a proxy that speaks https starts as any other.
    await loadSession();
    if (sess.state === "none") await loadSession();   // the first answer did not come (a reset, a timeout): once more before the page decides
    if (certMode() && !(await certStart())) return;   // the listener of the team certificate: the session before any data
    let patience = null;
    await Promise.race([Promise.all([loadTabs(), loadPlans()]), new Promise((resolve) => { patience = setTimeout(resolve, 3000); })]);
    if (typeof clearTimeout === "function") clearTimeout(patience);
    if (plansMode()) startPlanAddress(); else if (st.p) st.lateAddress = true;
    st.started = true;
    if (inArchive()) { showPanels(); renderBar(); loadArchive(); }
    let hash = decodeHash();
    if (!hash && st.multi && st.tab) hash = store.get("view:" + st.tab) || "";
    applyDoc(hash);
    setLive("connecting");
    // refresh() is null for a tab that is gone: there is no status to apply the view to
    Promise.resolve(refresh()).then(() => applyView(hash, false));
    connect();
  })();
})();
