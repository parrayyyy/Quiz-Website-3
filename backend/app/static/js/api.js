/* Tiny fetch wrapper used by every page from Stage 2 on.
 * - sends the CSRF token on every unsafe request (POST/PUT/PATCH/DELETE)
 * - accepts a JSON object or a FormData body
 * - always resolves/rejects with a consistent shape:
 *     success -> parsed JSON body
 *     failure -> throws ApiError {status, message}
 */
(function () {
  class ApiError extends Error {
    constructor(status, message, data) {
      super(message);
      this.name = "ApiError";
      this.status = status;
      this.data = data || null; // full parsed error body (e.g. per-file failures)
    }
  }

  function csrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }

  async function api(url, options = {}) {
    const method = (options.method || "GET").toUpperCase();
    const headers = Object.assign({ Accept: "application/json" }, options.headers || {});
    const init = { method, headers, credentials: "same-origin" };

    if (method !== "GET" && method !== "HEAD") {
      headers["X-CSRFToken"] = csrfToken();
    }
    if (options.body instanceof FormData) {
      init.body = options.body; // browser sets the multipart boundary itself
    } else if (options.json !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(options.json);
    }

    let resp;
    try {
      resp = await fetch(url, init);
    } catch (networkErr) {
      throw new ApiError(0, "Network error. Check your connection and try again.");
    }

    let data = null;
    try {
      data = await resp.json();
    } catch (_) { /* non-JSON body */ }

    if (!resp.ok) {
      const msg = (data && data.error && data.error.message) || "Request failed (" + resp.status + ").";
      throw new ApiError(resp.status, msg, data);
    }
    return data;
  }

  // Icon from the sprite in base.html: icon("trash") -> <svg class="icon"><use href="#i-trash"/></svg>
  function icon(name) {
    const NS = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(NS, "svg");
    svg.setAttribute("class", "icon");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    const use = document.createElementNS(NS, "use");
    use.setAttribute("href", "#i-" + name);
    svg.appendChild(use);
    return svg;
  }

  window.icon = icon;
  window.api = api;
  window.ApiError = ApiError;
})();
