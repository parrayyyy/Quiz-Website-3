/* Quiz setup screen: choose topics, difficulty, count -> POST /api/quizzes/generate. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const root = $("new-root");
  const MIN = Number(root.dataset.min), MAX = Number(root.dataset.max);
  const analysisId = new URLSearchParams(location.search).get("analysis_id");

  function el(tag, opts = {}, ...kids) {
    const n = document.createElement(tag);
    if (opts.cls) n.className = opts.cls;
    if (opts.text !== undefined) n.textContent = opts.text;
    if (opts.attrs) Object.entries(opts.attrs).forEach(([k, v]) => n.setAttribute(k, v));
    kids.forEach((k) => k && n.appendChild(k));
    return n;
  }
  const boxes = () => Array.from(document.querySelectorAll("#topic-groups input[type=checkbox]"));

  function updateCount() {
    const all = boxes();
    $("topic-count").textContent = "(" + all.filter((b) => b.checked).length + " of " + all.length + " selected)";
    if ($("gen-msg").classList.contains("error") && all.some((b) => b.checked)) { $("gen-msg").textContent = ""; $("gen-msg").className = "zone-msg"; }
    hint();
  }

  function hint() {
    const n = boxes().filter((b) => b.checked).length, c = Number($("count").value) || 0;
    let t = "About " + Math.ceil(c / 10) + " AI request(s); generating can take up to a minute.";
    if (n > c && c >= MIN) t = n + " topics are selected but only " + c + " questions: some topics will be left out. " + t;
    $("count-hint").textContent = t;
  }

  function clampCount(v) {
    v = Math.round(Number(v));
    if (!Number.isFinite(v)) v = MIN;
    return Math.min(MAX, Math.max(MIN, v));
  }

  function renderTopics(topics, preselected) {
    const chosen = new Set(preselected.length ? preselected : topics.map((t) => t.id));
    const groups = new Map();
    topics.forEach((t) => { if (!groups.has(t.unit)) groups.set(t.unit, []); groups.get(t.unit).push(t); });
    const host = $("topic-groups");
    host.textContent = "";
    groups.forEach((list, unit) => {
      const sec = el("section", { cls: "unit-group" }, el("h3", { text: unit }));
      list.forEach((t) => {
        const cb = el("input", { attrs: { type: "checkbox", value: String(t.id) } });
        cb.checked = chosen.has(t.id);
        cb.addEventListener("change", updateCount);
        sec.appendChild(el("label", { cls: "choice" }, cb, el("span", { text: t.name })));
      });
      host.appendChild(sec);
    });
    updateCount();
  }

  async function generate(ev) {
    ev.preventDefault();
    const msg = $("gen-msg");
    const ids = boxes().filter((b) => b.checked).map((b) => Number(b.value));
    const count = clampCount($("count").value);
    $("count").value = count; $("count-range").value = count;
    if (!ids.length) { msg.className = "zone-msg error"; msg.textContent = "Choose at least one topic."; return; }
    const btn = $("generate");
    btn.disabled = true; btn.classList.add("loading");
    msg.className = "zone-msg info";
    msg.textContent = "Writing and checking your questions… please keep this page open.";
    try {
      const res = await api("/api/quizzes/generate", { method: "POST", json: {
        topic_ids: ids, count, difficulty: document.querySelector("input[name=difficulty]:checked").value,
        title: $("title").value.trim() || null, analysis_id: analysisId && /^\d+$/.test(analysisId) ? Number(analysisId) : null } });
      if (res.warnings && res.warnings.length) {
        // Show the warning for a moment: it explains why the quiz is shorter than requested.
        msg.className = "zone-msg warn"; msg.textContent = res.warnings.join(" ");
        setTimeout(() => { location.href = res.redirect; }, 2500);
      } else {
        location.href = res.redirect;
      }
    } catch (err) {
      msg.className = "zone-msg error"; msg.textContent = err.message;
      btn.disabled = false; btn.classList.remove("loading");
    }
  }

  async function init() {
    try {
      const q = analysisId && /^\d+$/.test(analysisId) ? "?analysis_id=" + analysisId : "";
      const res = await api("/api/topics" + q);
      $("new-loading").hidden = true;
      if (!res.topics.length) {
        const box = $("new-error");
        box.textContent = "You have no saved topics yet. Upload your material, analyze it and save the topics first.";
        box.hidden = false;
        return;
      }
      renderTopics(res.topics, res.preselected);
      $("new-form").hidden = false;
    } catch (err) {
      $("new-loading").hidden = true;
      $("new-error").textContent = err.message; $("new-error").hidden = false;
    }
  }

  $("sel-all").addEventListener("click", () => { boxes().forEach((b) => (b.checked = true)); updateCount(); });
  $("sel-none").addEventListener("click", () => { boxes().forEach((b) => (b.checked = false)); updateCount(); });
  $("count-range").addEventListener("input", (e) => { $("count").value = e.target.value; hint(); });
  $("count").addEventListener("input", (e) => { const v = Number(e.target.value); if (v >= MIN && v <= MAX) $("count-range").value = v; hint(); });
  $("count").addEventListener("change", (e) => { e.target.value = clampCount(e.target.value); $("count-range").value = e.target.value; hint(); });
  $("new-form").addEventListener("submit", generate);
  init();
})();
