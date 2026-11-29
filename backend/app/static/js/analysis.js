/* Review-topics screen. All text coming from the AI or from filenames is written with textContent. */
(function () {
  "use strict";

  const root = document.getElementById("analysis-root");
  const analysisId = Number(root.dataset.analysisId);
  const $ = (id) => document.getElementById(id);
  let data = null;

  function el(tag, opts = {}, ...kids) {
    const node = document.createElement(tag);
    if (opts.cls) node.className = opts.cls;
    if (opts.text !== undefined) node.textContent = opts.text;
    if (opts.attrs) Object.entries(opts.attrs).forEach(([k, v]) => node.setAttribute(k, v));
    kids.forEach((k) => k && node.appendChild(k));
    return node;
  }

  function showError(message, images) {
    const box = $("analysis-error");
    box.textContent = "";
    box.appendChild(el("p", { text: message }));
    if (images && images.length) box.appendChild(imageList(images));
    box.hidden = false;
  }

  function imageList(images) {
    const ul = el("ul", { cls: "image-list" });
    images.forEach((im) => {
      const ok = im.status === "ok";
      const li = el("li", { cls: ok ? "img-ok" : "img-bad" });
      li.appendChild(el("span", { cls: "img-flag", text: ok ? "✓" : "⚠" }));
      li.appendChild(el("strong", { text: im.name }));
      li.appendChild(el("span", { cls: "muted", text: " (" + (im.zone === "syllabus" ? "syllabus" : "questions") + ") " }));
      li.appendChild(document.createTextNode(ok ? "read successfully" : "could not be read: " + im.reason));
      ul.appendChild(li);
    });
    return ul;
  }

  function sourceLabel(t) {
    return t.source === "syllabus" ? "From syllabus" : "From questions";
  }

  function topicRow(t) {
    const row = el("div", { cls: "topic-row" + (t.selected ? "" : " off"), attrs: { "data-key": t.key } });

    const cb = el("input", { attrs: { type: "checkbox", "aria-label": "Include topic " + t.name } });
    cb.checked = t.selected;
    cb.addEventListener("change", () => { row.classList.toggle("off", !cb.checked); updateCount(); });

    const name = el("input", { cls: "topic-name", attrs: { type: "text", maxlength: "200", "aria-label": "Topic name" } });
    name.value = t.name;

    const meta = el("div", { cls: "topic-meta" }, el("span", { cls: "badge", text: sourceLabel(t) }));
    if (t.question_count) {
      meta.appendChild(el("span", { text: t.question_count + " sample question" + (t.question_count > 1 ? "s" : "") }));
    }

    const main = el("div", { cls: "topic-main" }, name, meta);
    if ((t.subtopics && t.subtopics.length) || (t.concepts && t.concepts.length)) {
      const details = el("details", {}, el("summary", { text: "Subtopics and key concepts" }));
      [["Subtopics", t.subtopics], ["Key concepts", t.concepts]].forEach(([label, items]) => {
        if (!items || !items.length) return;
        details.appendChild(el("p", { cls: "small topic-list-label", text: label }));
        const ul = el("ul", { cls: "small" });
        items.forEach((x) => ul.appendChild(el("li", { text: x })));
        details.appendChild(ul);
      });
      main.appendChild(details);
    }
    row.appendChild(cb);
    row.appendChild(main);
    return row;
  }

  function updateCount() {
    const boxes = document.querySelectorAll("#topic-groups .topic-row input[type=checkbox]");
    const n = Array.from(boxes).filter((b) => b.checked).length;
    $("topic-count").textContent = "(" + n + " of " + boxes.length + " selected)";
  }

  function render() {
    $("analysis-loading").hidden = true;

    $("image-list").replaceWith(Object.assign(imageList(data.images), { id: "image-list" }));
    $("images-card").hidden = false;

    const groups = new Map();
    data.topics.forEach((t) => {
      if (!groups.has(t.unit)) groups.set(t.unit, []);
      groups.get(t.unit).push(t);
    });
    const host = $("topic-groups");
    host.textContent = "";
    groups.forEach((topics, unit) => {
      const section = el("section", { cls: "unit-group" }, el("h3", { text: unit }));
      topics.forEach((t) => section.appendChild(topicRow(t)));
      host.appendChild(section);
    });
    $("topics-card").hidden = false;
    updateCount();

    if (data.questions.length) {
      const byKey = Object.fromEntries(data.topics.map((t) => [t.key, t.name]));
      $("q-summary").textContent = data.questions.length + " question" + (data.questions.length > 1 ? "s" : "") + " found in your question images";
      const list = $("q-list");
      list.textContent = "";
      data.questions.forEach((q) => {
        const li = el("li", {}, el("div", { cls: "q-text", text: q.text }),
          el("div", { cls: "small muted", text: (byKey[q.topic_key] || "") + " · " + q.difficulty }));
        list.appendChild(li);
      });
      $("questions-card").hidden = false;
    }
    if (data.warnings && data.warnings.length) {
      $("save-msg").className = "zone-msg warn";
      $("save-msg").textContent = data.warnings.join(" ");
    }
    if (data.confirmed) {
      const note = $("save-msg");
      note.className = "zone-msg info";
      note.textContent = "You already saved these topics. You can change them and save again.";
      showNext();
    }
  }

  function showNext() {
    $("configure-link").hidden = false;
    $("next-hint").textContent = "Your topics are saved. Next: choose difficulty and the number of questions.";
  }

  function setAll(value) {
    document.querySelectorAll("#topic-groups .topic-row").forEach((row) => {
      row.querySelector("input[type=checkbox]").checked = value;
      row.classList.toggle("off", !value);
    });
    updateCount();
  }

  async function save() {
    const msg = $("save-msg");
    const payload = [];
    let firstEmpty = null;
    document.querySelectorAll("#topic-groups .topic-row").forEach((row) => {
      const selected = row.querySelector("input[type=checkbox]").checked;
      const nameInput = row.querySelector(".topic-name");
      if (selected && !nameInput.value.trim() && !firstEmpty) firstEmpty = nameInput;
      payload.push({ key: row.dataset.key, selected, name: nameInput.value });
    });
    if (firstEmpty) {
      msg.className = "zone-msg error";
      msg.textContent = "A selected topic has an empty name. Fill it in or untick the topic.";
      firstEmpty.focus();
      return;
    }
    const btn = $("save-topics");
    btn.disabled = true;
    msg.className = "zone-msg info";
    msg.textContent = "Saving…";
    try {
      const res = await api("/api/topics", { method: "PUT", json: { analysis_id: analysisId, topics: payload } });
      msg.className = "zone-msg ok";
      showNext();
      msg.textContent = "Saved " + res.topics.length + " topic" + (res.topics.length > 1 ? "s" : "") + ". You can still change them and save again.";
    } catch (err) {
      msg.className = "zone-msg error";
      msg.textContent = err.message;
    } finally {
      btn.disabled = false;
    }
  }

  async function init() {
    $("select-all").addEventListener("click", () => setAll(true));
    $("select-none").addEventListener("click", () => setAll(false));
    $("save-topics").addEventListener("click", save);
    try {
      data = await api("/api/analyses/" + analysisId);
      render();
    } catch (err) {
      $("analysis-loading").hidden = true;
      showError(err.message);
    }
  }
  init();
})();
