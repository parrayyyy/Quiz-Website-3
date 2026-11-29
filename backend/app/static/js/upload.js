/* Upload page: two drag-and-drop zones. Uses window.api from api.js.
 * Filenames from users are only ever written with textContent / setAttribute (never innerHTML). */
(function () {
  "use strict";

  const ZONES = ["syllabus", "questions"];
  let limits = { max_files: 10, max_file_mb: 8, allowed: ["jpg", "jpeg", "png", "webp"] };
  const state = { syllabus: [], questions: [] };
  const busy = { syllabus: false, questions: false };

  const $ = (zone, part) => document.getElementById(zone + "-" + part);

  // A file dropped outside a zone must not make the browser navigate to the image.
  ["dragover", "drop"].forEach((evt) =>
    window.addEventListener(evt, (e) => e.preventDefault())
  );

  /* ---------------------------------------------------------- messages */
  function setMessage(zone, text, kind, details) {
    const box = $(zone, "msg");
    box.textContent = "";
    box.className = "zone-msg" + (kind ? " " + kind : "");
    if (!text) return;
    const p = document.createElement("p");
    p.textContent = text;
    box.appendChild(p);
    if (details && details.length) {
      const ul = document.createElement("ul");
      details.forEach((d) => {
        const li = document.createElement("li");
        const strong = document.createElement("strong");
        strong.textContent = d.name + ": ";
        li.appendChild(strong);
        li.appendChild(document.createTextNode(d.reason));
        ul.appendChild(li);
      });
      box.appendChild(ul);
    }
  }

  /* ---------------------------------------------------------- rendering */
  function formatSize(bytes) {
    return bytes >= 1048576 ? (bytes / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(bytes / 1024)) + " KB";
  }

  /* ---------------------------------------------------------- analyze */
  let analyzing = false;

  function updateAnalyzeButton() {
    const btn = document.getElementById("analyze-btn");
    if (!btn) return;
    const total = state.syllabus.length + state.questions.length;
    btn.disabled = analyzing || total === 0;
  }

  async function analyze() {
    if (analyzing) return;
    const btn = document.getElementById("analyze-btn");
    const msg = document.getElementById("analyze-msg");
    analyzing = true;
    btn.textContent = "Analyzing…";
    btn.classList.add("loading");
    updateAnalyzeButton();
    msg.className = "zone-msg info";
    msg.textContent = "Reading your images with AI. This can take up to a minute. Keep this tab open.";
    try {
      const res = await api("/api/analyze", { method: "POST", json: {} });
      window.location.href = res.redirect;
      return; // leave the button in its busy state while the browser navigates
    } catch (err) {
      msg.textContent = "";
      msg.className = "zone-msg error";
      msg.appendChild(Object.assign(document.createElement("p"), { textContent: err.message }));
      const bad = (err.data && err.data.error && err.data.error.images) || [];
      if (bad.length) {
        const ul = document.createElement("ul");
        bad.forEach((im) => {
          const li = document.createElement("li");
          const strong = document.createElement("strong");
          strong.textContent = im.name + ": ";
          li.appendChild(strong);
          li.appendChild(document.createTextNode(im.status === "ok" ? "read, but nothing usable found" : im.reason));
          ul.appendChild(li);
        });
        msg.appendChild(ul);
      }
    }
    analyzing = false;
    btn.textContent = "Analyze my material";
    btn.classList.remove("loading");
    updateAnalyzeButton();
  }

  function render(zone) {
    updateAnalyzeButton();
    const items = state[zone];
    $(zone, "count").textContent = items.length + " / " + limits.max_files + " images";
    $(zone, "rules").textContent =
      "JPG, PNG or WebP · up to " + limits.max_file_mb + " MB each · max " + limits.max_files + " images";
    $(zone, "clear").hidden = items.length === 0;

    const list = $(zone, "thumbs");
    list.textContent = "";
    items.forEach((u) => {
      const li = document.createElement("li");
      li.className = "thumb";

      const img = document.createElement("img");
      img.src = u.url;
      img.alt = "Uploaded image: " + u.name;
      img.loading = "lazy";
      li.appendChild(img);

      const caption = document.createElement("span");
      caption.className = "thumb-name";
      caption.textContent = u.name;
      caption.title = u.name + " (" + formatSize(u.size_bytes) + ")";
      li.appendChild(caption);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "thumb-remove";
      btn.setAttribute("aria-label", "Remove " + u.name);
      btn.textContent = "×";
      btn.addEventListener("click", () => removeOne(zone, u));
      li.appendChild(btn);

      list.appendChild(li);
    });
  }

  function setBusy(zone, on) {
    busy[zone] = on;
    const drop = $(zone, "drop");
    drop.classList.toggle("busy", on);
    drop.setAttribute("aria-busy", on ? "true" : "false");
  }

  /* ---------------------------------------------------------- actions */
  function checkClient(zone, files) {
    const ok = [];
    const rejected = [];
    const maxBytes = limits.max_file_mb * 1024 * 1024;
    let room = limits.max_files - state[zone].length;

    files.forEach((f) => {
      const ext = (f.name.split(".").pop() || "").toLowerCase();
      if (!limits.allowed.includes(ext)) {
        rejected.push({ name: f.name, reason: "Unsupported file type. Use JPG, PNG or WebP." });
      } else if (f.size > maxBytes) {
        rejected.push({ name: f.name, reason: "Larger than " + limits.max_file_mb + " MB (" + formatSize(f.size) + ")." });
      } else if (f.size === 0) {
        rejected.push({ name: f.name, reason: "File is empty." });
      } else if (room <= 0) {
        rejected.push({ name: f.name, reason: "Limit reached: at most " + limits.max_files + " images per zone." });
      } else {
        ok.push(f);
        room -= 1;
      }
    });
    return { ok, rejected };
  }

  async function upload(zone, fileList) {
    if (busy[zone]) return;
    const files = Array.from(fileList);
    if (!files.length) return;

    const { ok, rejected } = checkClient(zone, files);
    if (!ok.length) {
      setMessage(zone, "Nothing was uploaded.", "error", rejected);
      return;
    }

    const fd = new FormData();
    fd.append("zone", zone);
    ok.forEach((f) => fd.append("files", f));

    setBusy(zone, true);
    setMessage(zone, "Uploading " + ok.length + " image" + (ok.length > 1 ? "s" : "") + "…", "info");
    try {
      const data = await api("/api/uploads", { method: "POST", body: fd });
      state[zone] = state[zone].concat(data.uploaded);
      const problems = rejected.concat(data.failed || []);
      const msg = data.uploaded.length + " image" + (data.uploaded.length > 1 ? "s" : "") + " uploaded.";
      setMessage(zone, problems.length ? msg + " Some files were skipped:" : msg, problems.length ? "warn" : "ok", problems);
    } catch (err) {
      const failed = (err.data && err.data.error && err.data.error.failed) || [];
      setMessage(zone, failed.length ? "Nothing was uploaded." : err.message, "error", failed.concat(rejected));
    } finally {
      setBusy(zone, false);
      render(zone);
    }
  }

  async function removeOne(zone, u) {
    try {
      await api("/api/uploads/" + u.id, { method: "DELETE" });
      state[zone] = state[zone].filter((x) => x.id !== u.id);
      setMessage(zone, "Removed " + u.name + ".", "ok");
      render(zone);
    } catch (err) {
      setMessage(zone, err.message, "error");
    }
  }

  async function clearAll(zone) {
    if (!state[zone].length) return;
    if (!window.confirm("Remove all " + state[zone].length + " images from this box?")) return;
    try {
      await api("/api/uploads?zone=" + encodeURIComponent(zone), { method: "DELETE" });
      state[zone] = [];
      setMessage(zone, "All images removed.", "ok");
      render(zone);
    } catch (err) {
      setMessage(zone, err.message, "error");
    }
  }

  /* ---------------------------------------------------------- wiring */
  function wire(zone) {
    const drop = $(zone, "drop");
    const input = $(zone, "input");

    drop.addEventListener("click", () => { if (!busy[zone]) input.click(); });
    drop.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); if (!busy[zone]) input.click(); }
    });
    input.addEventListener("change", () => {
      upload(zone, input.files);
      input.value = ""; // lets the same file be chosen again
    });

    ["dragenter", "dragover"].forEach((evt) =>
      drop.addEventListener(evt, (e) => { e.preventDefault(); drop.classList.add("dragover"); })
    );
    ["dragleave", "drop"].forEach((evt) =>
      drop.addEventListener(evt, (e) => { e.preventDefault(); drop.classList.remove("dragover"); })
    );
    drop.addEventListener("drop", (e) => upload(zone, e.dataTransfer.files));

    $(zone, "clear").addEventListener("click", () => clearAll(zone));
  }

  async function init() {
    ZONES.forEach(wire);
    document.getElementById("analyze-btn").addEventListener("click", analyze);
    try {
      const data = await api("/api/uploads");
      limits = data.limits || limits;
      data.uploads.forEach((u) => state[u.zone] && state[u.zone].push(u));
    } catch (err) {
      ZONES.forEach((z) => setMessage(z, "Could not load your images: " + err.message, "error"));
    }
    ZONES.forEach(render);
  }

  init();
})();
