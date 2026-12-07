/* Warn only when critical market-wide feeds are genuinely stale or malformed. */
(function () {
  "use strict";
  var API = "https://india-market-radar.hanshulrao789.workers.dev/feeds";
  var CRITICAL = /^(NSE|BSE)\b/i;
  var CRITICAL_MIN = 30;
  var banner = document.createElement("div");
  banner.id = "feedBanner";
  banner.setAttribute("role", "status");
  banner.hidden = true;
  banner.style.cssText = "position:fixed;top:118px;left:50%;transform:translateX(-50%);max-width:92vw;z-index:9998;padding:8px 16px;border-radius:14px;background:#7a4b00;color:#fff;font:13px/1.4 system-ui,sans-serif;text-align:center;box-shadow:0 6px 20px rgba(0,0,0,.5)";
  function mount() { if (document.body && !banner.parentNode) document.body.appendChild(banner); }
  function istTime(iso) {
    try { return new Date(iso).toLocaleTimeString("en-IN", {hour:"2-digit",minute:"2-digit",timeZone:"Asia/Kolkata"}) + " IST"; }
    catch (e) { return "earlier"; }
  }
  function shortName(n) { return String(n).split(/\s[—-]\s/)[0]; }
  function problems(feeds) {
    return (feeds || []).filter(function (f) {
      if (f.status === "ok" && f.diagnosis !== "not_a_feed" && f.diagnosis !== "all_items_rejected") return false;
      var since = f.minutes_since_success;
      return since === null || since === undefined || since >= CRITICAL_MIN;
    });
  }
  function render(data) {
    mount();
    var bad = data && data.ok ? problems(data.feeds) : [];
    var critical = bad.filter(function (f) { return CRITICAL.test(f.source); });
    if (!critical.length) { banner.hidden = true; return; }
    banner.textContent = "⚠ Company announcements are delayed: " + critical.map(function(f) {
      return shortName(f.source) + (f.last_success_at ? " (last updated " + istTime(f.last_success_at) + ")" : "");
    }).join(", ") + ". News on this site may be incomplete.";
    banner.hidden = false;
  }
  function poll() {
    mount();
    fetch(API, {cache:"no-store"}).then(function(r){return r.ok?r.json():null;})
      .then(function(d){if(d)render(d);else banner.hidden=true;})
      .catch(function(){banner.hidden=true;});
  }
  window.__feedHealth = {problems:problems,render:render};
  if(document.readyState==="loading")document.addEventListener("DOMContentLoaded",poll);else poll();
  setInterval(poll,5*60*1000);
  document.addEventListener("visibilitychange",function(){if(!document.hidden)poll();});
})();
