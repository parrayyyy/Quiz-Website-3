/* Result screen: score, topic-wise analysis (table + Chart.js), focus list, filterable review.
 * All text from the server/AI is written with textContent. If Chart.js can't load, the table still works. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const id = Number($("attempt-root").dataset.attemptId);
  const LETTERS = ["A", "B", "C", "D"];
  const LEVEL = { strong: "Strong", average: "Average", weak: "Weak", none: "No data" };
  const COLOR = { strong: "#344945", average: "#b5b36a", weak: "#b5473a", none: "#b9b4a6" };
  const PREF = "unanswered-wrong";
  let chart = null, data = null, filter = "all";

  function el(tag, opts = {}, ...kids) {
    const n = document.createElement(tag);
    if (opts.cls) n.className = opts.cls;
    if (opts.text !== undefined) n.textContent = opts.text;
    if (opts.attrs) Object.entries(opts.attrs).forEach(([k, v]) => n.setAttribute(k, v));
    kids.forEach((k) => k && n.appendChild(k));
    return n;
  }
  const dur = (s) => (s === null || s === undefined) ? "" : Math.floor(s / 60) + " min " + (s % 60) + " s";
  const pct = (v) => (v === null || v === undefined) ? "n/a" : (Number.isInteger(v) ? v : v.toFixed(1)) + "%";
  const stateOf = (q) => q.selected_index === null ? "skipped" : q.is_correct ? "right" : "wrong";
  const getPref = () => { try { return localStorage.getItem(PREF) === "1"; } catch (_) { return false; } };
  const setPref = (v) => { try { localStorage.setItem(PREF, v ? "1" : "0"); } catch (_) {} };

  // ---------------- topic analysis
  const thresholdLines = {
    id: "thresholdLines",
    afterDatasetsDraw(c, _a, opts) {
      const { ctx, chartArea: area, scales } = c;
      ctx.save();
      ctx.setLineDash([5, 4]); ctx.lineWidth = 1; ctx.strokeStyle = "#58675f"; ctx.fillStyle = "#58675f"; ctx.font = "11px system-ui, sans-serif";
      [[opts.average, "Average"], [opts.strong, "Strong"]].forEach(([v, label]) => {
        const x = scales.x.getPixelForValue(v);
        ctx.beginPath(); ctx.moveTo(x, area.top); ctx.lineTo(x, area.bottom); ctx.stroke();
        ctx.fillText(label + " " + v + "%", x + 4, area.top + 10);
      });
      ctx.restore();
    },
  };

  function renderChart(topics, th) {
    const canvas = $("topic-chart");
    if (chart) { chart.destroy(); chart = null; }
    const summary = topics.map((t) => t.name + " " + pct(t.accuracy) + " " + LEVEL[t.status]).join("; ");
    canvas.setAttribute("aria-label", "Accuracy per topic. " + summary);
    if (typeof window.Chart === "undefined") return;  // table below still shows everything
    canvas.parentElement.style.height = Math.max(160, 44 * topics.length + 60) + "px";
    chart = new window.Chart(canvas, {
      type: "bar",
      data: {
        labels: topics.map((t) => t.name),
        datasets: [{ label: "Accuracy (%)", data: topics.map((t) => t.accuracy === null ? 0 : t.accuracy),
                     backgroundColor: topics.map((t) => COLOR[t.status]), borderRadius: 4, maxBarThickness: 28 }],
      },
      options: {
        indexAxis: "y", responsive: true, maintainAspectRatio: false, animation: { duration: 250 },
        scales: { x: { min: 0, max: 100, ticks: { callback: (v) => v + "%" }, grid: { color: "#e0dcd1" } }, y: { grid: { display: false } } },
        plugins: {
          legend: { display: false },
          thresholdLines: { average: th.average, strong: th.strong },
          tooltip: { callbacks: { label: (ctx) => { const t = topics[ctx.dataIndex];
            return pct(t.accuracy) + " (" + t.correct + " of " + t.counted + " counted) · " + LEVEL[t.status]; } } },
        },
      },
      plugins: [thresholdLines],
    });
  }

  function renderTopics() {
    const th = data.thresholds;
    $("legend").textContent = "Strong: " + th.strong + "% or more. Average: " + th.average + "% to " + (th.strong - 1) +
      "%. Weak: below " + th.average + "%." + (data.count_unanswered_as_wrong ? " Unanswered questions count as wrong." : " Unanswered questions are left out.");
    const body = $("topic-rows");
    body.textContent = "";
    data.topics.forEach((t) => {
      const tr = el("tr");
      const name = el("th", { attrs: { scope: "row" } }, el("span", { text: t.name }));
      if (t.unit) name.appendChild(el("span", { cls: "muted small block", text: t.unit }));
      tr.appendChild(name);
      tr.appendChild(el("td", { text: String(t.correct + t.wrong) }));
      tr.appendChild(el("td", { text: String(t.correct) }));
      tr.appendChild(el("td", { text: String(t.wrong) }));
      tr.appendChild(el("td", { text: String(t.unanswered) }));
      tr.appendChild(el("td", { cls: "num", text: pct(t.accuracy) }));
      tr.appendChild(el("td", {}, el("span", { cls: "level level-" + t.status, text: LEVEL[t.status] })));
      body.appendChild(tr);
    });
    renderChart(data.topics, th);
    $("topics-card").hidden = false;

    const list = $("focus-list");
    list.textContent = "";
    data.focus.forEach((f) => {
      const li = el("li", {}, el("strong", { text: f.name }), el("span", { cls: "level level-" + f.status, text: LEVEL[f.status] }),
        el("span", { cls: "muted", text: " " + pct(f.accuracy) + " (" + f.correct + " of " + f.counted + ")" }));
      const hints = f.concepts.length ? f.concepts : f.subtopics;
      if (hints.length) li.appendChild(el("div", { cls: "small muted", text: "Revise: " + hints.join(", ") }));
      list.appendChild(li);
    });
    const anyData = data.topics.some((t) => t.status !== "none");
    $("focus-none").hidden = data.focus.length > 0 || !anyData;
    $("focus-list").hidden = data.focus.length === 0;
    $("focus-card").hidden = false;
  }

  // ---------------- review
  function reviewItem(q, i) {
    const state = stateOf(q);
    const card = el("article", { cls: "card review-item " + state });
    const label = { skipped: "Not answered", right: "Correct", wrong: "Wrong" }[state];
    card.appendChild(el("p", { cls: "small muted", text: "Question " + (i + 1) + " · " + [q.topic, q.difficulty].filter(Boolean).join(" · ") + " · " + label }));
    card.appendChild(el("p", { cls: "q-text strong", text: q.text }));
    const ul = el("ul", { cls: "review-options" });
    q.options.forEach((opt, k) => {
      const cls = k === q.correct_index ? "is-correct" : (k === q.selected_index ? "is-wrong" : "");
      const tag = k === q.correct_index ? " ✓ correct answer" : (k === q.selected_index ? " ✗ your answer" : "");
      ul.appendChild(el("li", { cls }, el("span", { cls: "opt-letter", text: LETTERS[k] }), el("span", { text: opt }), el("span", { cls: "small", text: tag })));
    });
    card.appendChild(ul);
    card.appendChild(el("p", { cls: "small explanation", text: "Why: " + q.explanation }));
    return card;
  }

  function renderReview() {
    const counts = { all: data.questions.length, wrong: 0, skipped: 0, right: 0 };
    data.questions.forEach((q) => { counts[stateOf(q)] += 1; });
    document.querySelectorAll(".chip").forEach((c) => {
      c.querySelector(".chip-n").textContent = "(" + counts[c.dataset.filter] + ")";
      c.classList.toggle("active", c.dataset.filter === filter);
      c.setAttribute("aria-pressed", c.dataset.filter === filter ? "true" : "false");
    });
    const list = $("review-list");
    list.textContent = "";
    let shown = 0;
    data.questions.forEach((q, i) => { if (filter === "all" || stateOf(q) === filter) { list.appendChild(reviewItem(q, i)); shown += 1; } });
    $("review-empty").hidden = shown > 0;
    $("review").hidden = false;
  }

  function render() {
    $("att-loading").hidden = true;
    $("att-title").textContent = data.quiz_title;
    $("att-score").textContent = data.score + " / " + data.total;
    $("att-pct").textContent = data.total ? "(" + Math.round(100 * data.score / data.total) + "%)" : "";
    const skipped = data.overall.unanswered;
    $("att-meta").textContent = [skipped ? skipped + " not answered" : "", dur(data.time_taken)].filter(Boolean).join(" · ");
    $("retake").href = "/quiz/" + data.quiz_id;
    const note = $("revisit-note");
    note.textContent = "";
    if (data.revisit_active) {
      note.appendChild(document.createTextNode("Wrong answers are saved to your Revisit list (" + data.revisit_active + " active). "));
      note.appendChild(el("a", { text: "Practise them", attrs: { href: "/revisit" } }));
      note.hidden = false;
    }
    $("unanswered-wrong").checked = data.count_unanswered_as_wrong;
    $("score-card").hidden = false;
    renderTopics();
    renderReview();
  }

  async function load() {
    try {
      data = await api("/api/attempts/" + id + "?count_unanswered_as_wrong=" + (getPref() ? "1" : "0"));
      render();
    } catch (err) {
      $("att-loading").hidden = true; $("att-error").textContent = err.message; $("att-error").hidden = false;
    }
  }

  $("unanswered-wrong").addEventListener("change", (e) => { setPref(e.target.checked); load(); });
  document.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => { filter = c.dataset.filter; renderReview(); }));
  load();
})();
