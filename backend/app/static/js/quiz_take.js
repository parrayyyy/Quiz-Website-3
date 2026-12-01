/* Quiz attempt screen. The server never sends correct answers here; it grades on submit.
 * Progress (answers, position, timer end) is kept in sessionStorage so a refresh doesn't lose it. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const quizId = Number($("take-root").dataset.quizId);
  const KEY = "quiz-progress-" + quizId;
  const LETTERS = ["A", "B", "C", "D"];
  let quiz = null, answers = {}, cur = 0, endsAt = null, startedAt = null, tick = null, submitting = false, started = false;

  const store = {
    load() { try { return JSON.parse(sessionStorage.getItem(KEY)) || null; } catch (_) { return null; } },
    save() { try { sessionStorage.setItem(KEY, JSON.stringify({ answers, cur, endsAt, startedAt })); } catch (_) {} },
    clear() { try { sessionStorage.removeItem(KEY); } catch (_) {} },
  };

  function el(tag, opts = {}, ...kids) {
    const n = document.createElement(tag);
    if (opts.cls) n.className = opts.cls;
    if (opts.text !== undefined) n.textContent = opts.text;
    if (opts.attrs) Object.entries(opts.attrs).forEach(([k, v]) => n.setAttribute(k, v));
    kids.forEach((k) => k && n.appendChild(k));
    return n;
  }
  const answeredCount = () => quiz.questions.filter((q) => answers[q.id] !== undefined && answers[q.id] !== null).length;

  function renderQuestion() {
    const q = quiz.questions[cur];
    $("q-pos").textContent = "Question " + (cur + 1) + " of " + quiz.questions.length;
    $("q-tags").textContent = [q.topic, q.difficulty].filter(Boolean).join(" · ");
    $("q-text").textContent = q.text;
    const host = $("q-options");
    host.textContent = "";
    q.options.forEach((opt, i) => {
      const input = el("input", { attrs: { type: "radio", name: "opt", value: String(i) } });
      input.checked = answers[q.id] === i;
      input.addEventListener("change", () => { answers[q.id] = i; store.save(); renderNav(); });
      host.appendChild(el("label", { cls: "option" + (answers[q.id] === i ? " picked" : "") }, input,
        el("span", { cls: "opt-letter", text: LETTERS[i] }), el("span", { text: opt })));
    });
    host.querySelectorAll("input").forEach((inp) => inp.addEventListener("change", () => {
      host.querySelectorAll(".option").forEach((o) => o.classList.remove("picked"));
      inp.closest(".option").classList.add("picked");
    }));
    $("prev").disabled = cur === 0;
    $("next").disabled = cur === quiz.questions.length - 1;
    $("clear").disabled = answers[q.id] === undefined || answers[q.id] === null;
    renderNav();
  }

  function renderNav() {
    const grid = $("nav-grid");
    grid.textContent = "";
    quiz.questions.forEach((q, i) => {
      const done = answers[q.id] !== undefined && answers[q.id] !== null;
      const b = el("button", { cls: "nav-btn" + (done ? " answered" : "") + (i === cur ? " current" : ""), text: String(i + 1),
        attrs: { type: "button", "aria-label": "Go to question " + (i + 1) + (done ? " (answered)" : " (not answered)"),
                 "aria-current": i === cur ? "true" : "false" } });
      b.addEventListener("click", () => go(i));
      grid.appendChild(b);
    });
    $("answered-count").textContent = answeredCount() + " of " + quiz.questions.length + " answered";
    $("clear").disabled = answers[quiz.questions[cur].id] === undefined || answers[quiz.questions[cur].id] === null;
  }

  function go(i) { cur = Math.max(0, Math.min(quiz.questions.length - 1, i)); store.save(); renderQuestion(); }

  // ---------------- timer
  function fmt(s) { const m = Math.floor(s / 60); return String(m).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0"); }
  function startTimer() {
    if (!endsAt) return;
    const t = $("timer");
    t.hidden = false;
    const update = () => {
      const left = Math.max(0, Math.round((endsAt - Date.now()) / 1000));
      t.textContent = fmt(left);
      t.classList.toggle("low", left <= 60);
      if (left <= 0) { clearInterval(tick); submit(true); }
    };
    update();
    tick = setInterval(update, 1000);
  }

  // ---------------- submit
  function askSubmit() {
    const n = quiz.questions.length, a = answeredCount();
    $("confirm-text").textContent = a === n ? "You answered all " + n + " questions. Submit now?"
      : "You answered " + a + " of " + n + " questions. " + (n - a) + " unanswered question" + (n - a > 1 ? "s" : "") + " will not score. Submit anyway?";
    $("submit-error").textContent = "";
    try { $("confirm-unanswered").checked = localStorage.getItem("unanswered-wrong") === "1"; } catch (_) {}
    $("confirm-unanswered").closest("label").hidden = a === n;  // irrelevant when everything is answered
    $("confirm-dialog").showModal();
  }

  async function submit(auto) {
    if (submitting) return;
    submitting = true;
    const dlg = $("confirm-dialog");
    $("confirm-ok").disabled = true;
    if (auto && !dlg.open) { $("confirm-title").textContent = "Time is up"; $("confirm-text").textContent = "Submitting your answers…"; dlg.showModal(); }
    const payload = {};
    const flag = $("confirm-unanswered").checked;
    try { localStorage.setItem("unanswered-wrong", flag ? "1" : "0"); } catch (_) {}
    quiz.questions.forEach((q) => { payload[q.id] = answers[q.id] === undefined ? null : answers[q.id]; });
    try {
      const res = await api("/api/quizzes/" + quizId + "/attempts", { method: "POST", json: {
        answers: payload, count_unanswered_as_wrong: flag, time_taken: Math.round((Date.now() - startedAt) / 1000) } });
      started = false; store.clear(); clearInterval(tick);
      location.href = res.redirect;
    } catch (err) {
      submitting = false; $("confirm-ok").disabled = false;
      $("submit-error").textContent = err.message + " Your answers are still here: try again.";
      if (!dlg.open) dlg.showModal();
    }
  }

  function begin(saved) {
    started = true;
    if (saved) { answers = saved.answers || {}; cur = saved.cur || 0; endsAt = saved.endsAt; startedAt = saved.startedAt || Date.now(); }
    else {
      startedAt = Date.now();
      if ($("use-timer").checked) {
        const m = Math.min(300, Math.max(1, Math.round(Number($("timer-min").value) || 10)));
        endsAt = Date.now() + m * 60000;
      }
    }
    store.save();
    $("start-card").hidden = true; $("quiz-ui").hidden = false;
    renderQuestion(); startTimer();
    window.scrollTo(0, 0);
  }

  async function init() {
    try {
      quiz = await api("/api/quizzes/" + quizId);
    } catch (err) {
      $("take-loading").hidden = true; $("take-error").textContent = err.message; $("take-error").hidden = false; return;
    }
    $("take-loading").hidden = true;
    $("quiz-title").textContent = quiz.title;
    $("quiz-title-sr").textContent = quiz.title;
    $("quiz-meta").textContent = quiz.num_questions + " questions · " + quiz.difficulty + " · " + quiz.unit_name;
    const saved = store.load();
    if (saved && saved.startedAt) { begin(saved); return; }  // resume after refresh
    $("start-card").hidden = false;
  }

  $("use-timer").addEventListener("change", (e) => { $("timer-row").hidden = !e.target.checked; });
  $("start-btn").addEventListener("click", () => begin(null));
  $("prev").addEventListener("click", () => go(cur - 1));
  $("next").addEventListener("click", () => go(cur + 1));
  $("clear").addEventListener("click", () => { delete answers[quiz.questions[cur].id]; store.save(); renderQuestion(); });
  $("submit-btn").addEventListener("click", askSubmit);
  $("confirm-cancel").addEventListener("click", () => { if (!submitting) $("confirm-dialog").close(); });
  $("confirm-ok").addEventListener("click", () => submit(false));
  $("confirm-dialog").addEventListener("cancel", (e) => { if (submitting) e.preventDefault(); });
  window.addEventListener("beforeunload", (e) => { if (started && !submitting) { e.preventDefault(); e.returnValue = ""; } });
  init();
})();
