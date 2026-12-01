/* Revisit list + practice rounds. The practice questions arrive WITHOUT answers; the server grades. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const MAX = Number($("revisit-root").dataset.max);
  const LETTERS = ["A", "B", "C", "D"];
  const PREF = "unanswered-wrong";
  let status = "active", topicFilter = "", diffFilter = "", session = [], answers = {}, graded = false;

  function el(tag, opts = {}, ...kids) {
    const n = document.createElement(tag);
    if (opts.cls) n.className = opts.cls;
    if (opts.text !== undefined) n.textContent = opts.text;
    if (opts.attrs) Object.entries(opts.attrs).forEach(([k, v]) => n.setAttribute(k, v));
    kids.forEach((k) => k && n.appendChild(k));
    return n;
  }
  const when = (iso) => new Date(iso).toLocaleDateString(undefined, { dateStyle: "medium" });
  const plural = (n, w) => n + " " + w + (n === 1 ? "" : "s");
  const getPref = () => { try { return localStorage.getItem(PREF) === "1"; } catch (_) { return false; } };
  const setPref = (v) => { try { localStorage.setItem(PREF, v ? "1" : "0"); } catch (_) {} };
  const msg = (id, cls, text) => { $(id).className = "zone-msg " + cls; $(id).textContent = text; };

  // ---------------- list
  function itemRow(it) {
    const row = el("li", { cls: "rv-item" + (it.status === "resolved" ? " resolved" : "") });
    row.appendChild(el("p", { cls: "q-text strong", text: it.text }));
    const meta = el("p", { cls: "small muted" });
    meta.appendChild(document.createTextNode("Wrong " + plural(it.times_wrong, "time") + " · last " + when(it.last_attempted) + " · from "));
    meta.appendChild(el("a", { text: it.quiz_title, attrs: { href: "/quiz/" + it.quiz_id } }));
    row.appendChild(meta);
    if (it.history.length) {
      const h = el("p", { cls: "small hist", attrs: { "aria-label": "Recent results, newest first" } }, el("span", { cls: "muted", text: "History: " }));
      it.history.forEach((x) => h.appendChild(el("a", { cls: "hdot hdot-" + x.outcome, text: x.outcome === "right" ? "✓" : x.outcome === "wrong" ? "✗" : "–",
        attrs: { href: "/attempts/" + x.attempt_id, title: x.outcome + " on " + when(x.at), "aria-label": x.outcome + " on " + when(x.at) } })));
      row.appendChild(h);
    }
    const btn = el("button", { cls: "btn btn-secondary btn-small", text: it.status === "active" ? "Mark resolved" : "Move back to active", attrs: { type: "button" } });
    btn.addEventListener("click", async () => {
      btn.disabled = true;
      try { await api("/api/revisit/" + it.id + "/status", { method: "POST", json: { status: it.status === "active" ? "resolved" : "active" } }); load(); }
      catch (err) { btn.disabled = false; msg("pr-msg", "error", err.message); }
    });
    const acts = el("div", { cls: "actions tight" });
    if (it.status === "active") {
      const one = el("button", { cls: "btn btn-primary btn-small", text: "Practise this question", attrs: { type: "button" } });
      one.addEventListener("click", () => start({ questionId: it.question_id }));
      acts.appendChild(one);
    }
    acts.appendChild(btn);
    row.appendChild(acts);
    return row;
  }

  async function startFromTopic(topicId) { start({ topicId }); }

  function render(d) {
    $("rv-loading").hidden = true;
    $("list-view").hidden = false;
    document.querySelectorAll(".chip").forEach((c) => {
      c.querySelector(".chip-n").textContent = "(" + d[c.dataset.status] + ")";
      c.classList.toggle("active", c.dataset.status === status);
      c.setAttribute("aria-pressed", c.dataset.status === status ? "true" : "false");
    });
    $("rv-summary").textContent = plural(d.active, "question") + " to revisit";
    $("practice-bar").hidden = d.active === 0;
    $("filter-bar").hidden = d.active + d.resolved === 0;
    const sel = $("f-topic");
    sel.textContent = "";
    sel.appendChild(el("option", { text: "All topics", attrs: { value: "" } }));
    d.topics.forEach((t) => sel.appendChild(el("option", { text: t.unit + " > " + t.name + " (" + t.count + ")", attrs: { value: String(t.id) } })));
    sel.value = d.topics.some((t) => String(t.id) === topicFilter) ? topicFilter : "";
    topicFilter = sel.value;
    $("pr-all").textContent = "Retake all wrong (" + (status === "active" ? d.items.length : d.active) + ")";
    const host = $("rv-groups");
    host.textContent = "";
    $("rv-empty").hidden = d.items.length > 0;
    if (!d.items.length) {
      $("rv-empty").textContent = status === "active"
        ? (d.resolved ? "Nothing left to revisit. Everything is resolved." : "Nothing to revisit yet. Wrong answers from your quizzes will appear here.")
        : "No resolved questions yet.";
    }
    const groups = new Map();
    d.items.forEach((it) => {
      const key = it.unit + "\u0000" + it.topic_id;
      if (!groups.has(key)) groups.set(key, { unit: it.unit, topic: it.topic, id: it.topic_id, items: [] });
      groups.get(key).items.push(it);
    });
    groups.forEach((g) => {
      const h3 = el("h3", { text: g.topic + " " }, el("span", { cls: "muted small", text: "· " + g.unit + " · " + g.items.length }));
      h3.prepend(icon("tag"));
      const head = el("div", { cls: "rv-head" }, h3);
      if (status === "active") {
        const b = el("button", { cls: "btn btn-secondary btn-small", text: "Practise this topic", attrs: { type: "button" } });
        b.addEventListener("click", () => startFromTopic(g.id));
        head.appendChild(b);
      }
      const ul = el("ul", { cls: "rv-list" });
      g.items.forEach((it) => ul.appendChild(itemRow(it)));
      host.appendChild(el("section", { cls: "card rv-group" }, head, ul));
    });
  }

  async function load() {
    try { render(await api("/api/revisit?status=" + status + (topicFilter ? "&topic=" + topicFilter : "") + (diffFilter ? "&difficulty=" + diffFilter : ""))); }
    catch (err) { $("rv-loading").hidden = true; $("rv-error").textContent = err.message; $("rv-error").hidden = false; }
  }

  // ---------------- practice
  function questionCard(q, i) {
    const card = el("article", { cls: "card pv-q", attrs: { "data-id": String(q.id) } });
    card.appendChild(el("p", { cls: "small muted", text: "Question " + (i + 1) + " of " + session.length + " · " + q.topic }));
    card.appendChild(el("p", { cls: "q-text strong", text: q.text }));
    const opts = el("div", { attrs: { role: "radiogroup" } });
    q.options.forEach((o, k) => {
      const input = el("input", { attrs: { type: "radio", name: "q" + q.id, value: String(k) } });
      input.addEventListener("change", () => { answers[q.id] = k; opts.querySelectorAll(".option").forEach((x) => x.classList.remove("picked")); input.closest(".option").classList.add("picked"); });
      opts.appendChild(el("label", { cls: "option" }, input, el("span", { cls: "opt-letter", text: LETTERS[k] }), el("span", { text: o })));
    });
    card.appendChild(opts);
    return card;
  }

  async function start(opts = {}) {
    const all = Boolean(opts.all);
    const n = all ? MAX : Math.round(Number($("pr-count").value));
    if (!Number.isFinite(n) || n < 1 || n > MAX) { msg("pr-msg", "error", "Choose between 1 and " + MAX + " questions."); return; }
    msg("pr-msg", "info", "Loading questions…");
    const q = new URLSearchParams({ limit: String(opts.questionId ? 1 : n) });
    if (opts.questionId) q.set("question_id", String(opts.questionId));
    else {
      if (opts.topicId) q.set("topic_id", String(opts.topicId)); else if (topicFilter) q.set("topic_id", topicFilter);
      if (diffFilter) q.set("difficulty", diffFilter);
    }
    try {
      const d = await api("/api/revisit/session?" + q);
      if (!d.questions.length) { msg("pr-msg", "info", "No active questions to practise."); return; }
      session = d.questions; answers = {}; graded = false;
      msg("pr-msg", "", "");
      $("pv-title").textContent = "Practice: " + plural(session.length, "question");
      $("pv-sub").textContent = "Answer what you can. Correct answers are marked resolved; the rest stay on your list.";
      const host = $("pv-questions");
      host.textContent = "";
      session.forEach((q, i) => host.appendChild(questionCard(q, i)));
      $("pv-unanswered").checked = getPref();
      $("pv-submit-card").hidden = false; $("pv-result").hidden = true; $("pv-msg").textContent = "";
      $("pv-submit").disabled = false;
      $("list-view").hidden = true; $("practice-view").hidden = false;
      window.scrollTo(0, 0);
    } catch (err) { msg("pr-msg", "error", err.message); }
  }

  function showResults(d) {
    graded = true;
    const byId = Object.fromEntries(d.results.map((r) => [r.question_id, r]));
    document.querySelectorAll(".pv-q").forEach((card) => {
      const q = session.find((x) => x.id === Number(card.dataset.id));
      const r = byId[q.id];
      card.classList.add(r.is_correct ? "right" : (r.selected_index === null ? "skipped" : "wrong"));
      card.querySelectorAll(".option").forEach((opt, k) => {
        opt.querySelector("input").disabled = true;
        if (k === r.correct_index) { opt.classList.add("is-correct"); opt.appendChild(el("span", { cls: "small", text: " ✓ correct answer" })); }
        else if (k === r.selected_index) { opt.classList.add("is-wrong"); opt.appendChild(el("span", { cls: "small", text: " ✗ your answer" })); }
      });
      card.appendChild(el("p", { cls: "small explanation", text: "Why: " + r.explanation }));
      card.appendChild(el("p", { cls: "small", text: r.is_correct ? "Resolved: removed from your active list." : (r.selected_index === null ? "Not answered: still on your list." : "Still on your list.") }));
    });
    $("pv-submit-card").hidden = true;
    $("pv-score").textContent = d.score + " / " + d.total + " correct";
    $("pv-result-sub").textContent = d.resolved + " resolved · " + d.active + " still active in total.";
    $("pv-result").hidden = false;
  }

  async function submit() {
    const flag = $("pv-unanswered").checked;
    setPref(flag);
    const payload = {};
    session.forEach((q) => { payload[q.id] = answers[q.id] === undefined ? null : answers[q.id]; });
    $("pv-submit").disabled = true;
    try { showResults(await api("/api/revisit/attempt", { method: "POST", json: { answers: payload, count_unanswered_as_wrong: flag } })); }
    catch (err) { $("pv-submit").disabled = false; msg("pv-msg", "error", err.message); }
  }

  function back() { $("practice-view").hidden = true; $("list-view").hidden = false; session = []; load(); window.scrollTo(0, 0); }

  document.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => { status = c.dataset.status; load(); }));
  $("pr-start").addEventListener("click", () => start({}));
  $("pr-all").addEventListener("click", () => start({ all: true }));
  $("f-topic").addEventListener("change", (e) => { topicFilter = e.target.value; load(); });
  $("f-diff").addEventListener("change", (e) => { diffFilter = e.target.value; load(); });
  $("pv-submit").addEventListener("click", submit);
  $("pv-cancel").addEventListener("click", back);
  $("pv-done").addEventListener("click", back);
  window.addEventListener("beforeunload", (e) => { if (session.length && !graded && Object.keys(answers).length) { e.preventDefault(); e.returnValue = ""; } });
  load();
})();
