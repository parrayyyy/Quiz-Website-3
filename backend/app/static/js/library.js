/* Quiz library: search + topic filter, grouped by unit, attempt history, delete. Text via textContent only. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  let timer = null, seq = 0, pendingDelete = null;

  function el(tag, opts = {}, ...kids) {
    const n = document.createElement(tag);
    if (opts.cls) n.className = opts.cls;
    if (opts.text !== undefined) n.textContent = opts.text;
    if (opts.attrs) Object.entries(opts.attrs).forEach(([k, v]) => n.setAttribute(k, v));
    kids.forEach((k) => k && n.appendChild(k));
    return n;
  }
  const when = (iso) => new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");
  const dur = (s) => (s === null || s === undefined) ? "–" : Math.floor(s / 60) + "m " + (s % 60) + "s";

  async function toggleHistory(q, box, btn) {
    if (!box.hidden) { box.hidden = true; btn.setAttribute("aria-expanded", "false"); return; }
    btn.setAttribute("aria-expanded", "true");
    box.hidden = false; box.textContent = "Loading…";
    try {
      const d = await api("/api/quizzes/" + q.id + "/attempts");
      box.textContent = "";
      if (!d.attempts.length) { box.appendChild(el("p", { cls: "muted small", text: "No attempts yet." })); return; }
      const table = el("table", { cls: "topic-table" });
      table.appendChild(el("thead", {}, el("tr", {}, ...["Date", "Score", "Time", "Result"].map((h) => el("th", { text: h, attrs: { scope: "col" } })))));
      const body = el("tbody");
      d.attempts.forEach((a) => {
        const link = el("a", { text: "Open result", attrs: { href: "/attempts/" + a.id } });
        body.appendChild(el("tr", {}, el("td", { text: when(a.created_at) }), el("td", { cls: "num", text: a.score + " / " + a.total + " (" + a.percent + "%)" }),
          el("td", { text: dur(a.time_taken) }), el("td", {}, link)));
      });
      table.appendChild(body);
      box.appendChild(el("div", { cls: "table-wrap", attrs: { tabindex: "0", role: "region", "aria-label": "Attempt history" } }, table));
    } catch (err) { box.textContent = err.message; }
  }

  function card(q) {
    const c = el("article", { cls: "card lib-card" });
    c.appendChild(el("h3", { cls: "lib-title", text: q.title }));
    const meta = el("p", { cls: "small muted" });
    meta.appendChild(el("span", { cls: "badge", text: q.difficulty }));
    meta.appendChild(document.createTextNode(" " + plural(q.num_questions, "question") + " · created " + when(q.created_at)));
    c.appendChild(meta);
    if (q.topics.length) {
      const chips = el("p", { cls: "topic-chips" });
      q.topics.forEach((t) => chips.appendChild(el("span", { cls: "tchip", text: t.name })));
      c.appendChild(chips);
    }
    const best = q.attempts ? plural(q.attempts, "attempt") + " · best " + q.best_score + " / " + q.best_total : "Not attempted yet";
    c.appendChild(el("p", { cls: "small", text: best }));
    const hist = el("div", { cls: "history", attrs: { hidden: "" } });
    const take = el("a", { cls: "btn btn-primary btn-small", text: q.attempts ? "Retake" : "Take quiz", attrs: { href: "/quiz/" + q.id } });
    take.prepend(icon("play"));
    const hb = el("button", { cls: "btn btn-secondary btn-small", text: "History", attrs: { type: "button", "aria-expanded": "false" } });
    hb.prepend(icon("clock"));
    hb.addEventListener("click", () => toggleHistory(q, hist, hb));
    const del = el("button", { cls: "btn btn-secondary btn-small danger-text", text: "Delete", attrs: { type: "button" } });
    del.prepend(icon("trash"));
    del.addEventListener("click", () => askDelete(q));
    c.appendChild(el("div", { cls: "actions tight" }, take, hb, del));
    c.appendChild(hist);
    return c;
  }

  function render(quizzes, filtered) {
    const host = $("lib-groups");
    host.textContent = "";
    $("lib-empty").hidden = quizzes.length > 0;
    if (!quizzes.length) {
      const e = $("lib-empty");
      e.textContent = "";
      if (filtered) e.textContent = "No quizzes match. Try fewer words or another topic.";
      else { e.appendChild(document.createTextNode("You haven't generated a quiz yet. ")); e.appendChild(el("a", { text: "Create one", attrs: { href: "/quiz/new" } })); e.appendChild(document.createTextNode(".")); }
    }
    const groups = new Map();
    quizzes.forEach((q) => { if (!groups.has(q.unit_name)) groups.set(q.unit_name, []); groups.get(q.unit_name).push(q); });
    groups.forEach((list, unit) => {
      const h = el("h2", { cls: "lib-unit", text: unit + " " }, el("span", { cls: "muted small", text: "(" + plural(list.length, "quiz").replace("quizs", "quizzes") + ")" }));
      h.prepend(icon("folder"));
      const grid = el("div", { cls: "lib-grid" });
      list.forEach((q) => grid.appendChild(card(q)));
      const sec = el("section", { cls: "lib-group" }, h, grid);
      host.appendChild(sec);
    });
    $("lib-count").textContent = filtered ? quizzes.length + " match" + (quizzes.length === 1 ? "" : "es") : plural(quizzes.length, "quiz").replace("quizs", "quizzes") + " saved";
  }

  async function load() {
    const my = ++seq;
    const q = $("lib-q").value.trim(), topic = $("lib-topic").value;
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (topic) params.set("topic", topic);
    try {
      const d = await api("/api/quizzes" + (params.toString() ? "?" + params : ""));
      if (my !== seq) return;  // a newer search is already running
      $("lib-loading").hidden = true; $("lib-error").hidden = true;
      render(d.quizzes, Boolean(q || topic));
    } catch (err) {
      if (my !== seq) return;
      $("lib-loading").hidden = true; $("lib-error").textContent = err.message; $("lib-error").hidden = false;
    }
  }

  function askDelete(q) {
    pendingDelete = q;
    $("del-text").textContent = "“" + q.title + "” will be removed together with its " + plural(q.num_questions, "question") +
      ", its " + plural(q.attempts, "attempt") + " and any of its questions on your Revisit list. This cannot be undone.";
    $("del-err").textContent = "";
    $("del-ok").disabled = false;
    $("del-dialog").showModal();
  }

  async function confirmDelete() {
    if (!pendingDelete) return;
    $("del-ok").disabled = true;
    try {
      await api("/api/quizzes/" + pendingDelete.id, { method: "DELETE" });
      $("del-dialog").close(); pendingDelete = null; load();
    } catch (err) { $("del-err").textContent = err.message; $("del-ok").disabled = false; }
  }

  async function loadTopics() {
    try {
      const d = await api("/api/topics");
      const sel = $("lib-topic");
      d.topics.forEach((t) => sel.appendChild(el("option", { text: t.unit + " › " + t.name, attrs: { value: String(t.id) } })));
    } catch (_) { /* the filter is optional */ }
  }

  $("lib-q").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 250); });
  $("lib-topic").addEventListener("change", load);
  $("del-cancel").addEventListener("click", () => $("del-dialog").close());
  $("del-ok").addEventListener("click", confirmDelete);
  loadTopics();
  load();
})();
