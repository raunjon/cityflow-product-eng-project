// Keeps the queue current for every agent: re-fetches the rows every N seconds while the tab is visible.
(function () {
  const body = document.getElementById("queue-body");
  if (!body) return;
  const url = body.dataset.refresh, seconds = Number(body.dataset.seconds) || 15;
  const stamp = document.getElementById("refreshed");
  async function refresh() {
    if (document.hidden) return;
    try {
      const res = await fetch(url, { headers: { Accept: "text/html" }, cache: "no-store" });
      if (!res.ok) throw new Error(res.status);
      body.innerHTML = await res.text(); // server-rendered, escaped by the template engine
      stamp.textContent = "Updated " + new Date().toLocaleTimeString();
    } catch (e) {
      stamp.textContent = "Could not refresh; retrying";
    }
  }
  setInterval(refresh, seconds * 1000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
})();
