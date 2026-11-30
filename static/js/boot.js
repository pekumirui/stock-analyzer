fillEventToggles();
selectDate(todayISO()).then(calPrefetch);
restoreRoute();

(() => {
  const sign = () => fetch(location.pathname, {cache: "no-store", priority: "low"}).then(async r => {
    if(!r.ok) return null;
    const urls = (await r.text()).match(/\/static\/[^"?#]+\?v=[0-9a-f]+/g) || [];
    return [r.headers.get("etag") || "", ...urls].join("|");
  }).catch(() => null);
  let base = null, hiddenAt = 0;
  sign().then(s => { base = s; });
  addEventListener("pageshow", e => { if(e.persisted) location.reload(); });
  document.addEventListener("visibilitychange", () => {
    if(document.hidden){ hiddenAt = Date.now(); return; }
    if(!base || Date.now() - hiddenAt < 60e3) return;
    sign().then(s => { if(s && s !== base) location.reload(); });
  });
})();
