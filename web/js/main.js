/* Douyin Dub — Điều hướng giữa các trang (#/…) và khởi động. Nạp CUỐI CÙNG: cần mọi trang đã định nghĩa. */
"use strict";

// ------------------------------------------------------------------ điều hướng
const routes = [
  [/^#?\/?$/, viewProjects, "projects"],
  [/^#\/p\/([^\/?#]+)$/, viewProject, "projects"],
  [/^#\/prompts(?:\/([\w\-]+))?$/, viewPrompts, "prompts"],
  [/^#\/addons$/, viewAddons, "addons"],
  [/^#\/settings$/, viewSettings, "settings"],
];
async function router() {
  runCleanups();
  closeSheet();
  const hash = location.hash || "#/";
  for (const [re, fn, nav] of routes) {
    const m = hash.match(re);
    if (m) {
      $$(".nav").forEach((a) => a.removeAttribute("aria-current"));
      $$(".nav").forEach((a) => { if (a.dataset.route === nav) a.setAttribute("aria-current", "page"); });
      const main = $("#main");
      main.innerHTML = "";
      await fn(main, ...m.slice(1).map((x) => { try { return x && decodeURIComponent(x); } catch { return x; } }));
      return;
    }
  }
  location.hash = "#/";
}
window.addEventListener("hashchange", router);

// ------------------------------------------------------------------ khởi động
loadStatus();
setInterval(loadStatus, 15000);
router();
