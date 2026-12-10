// Polls the alert band's JSON every N seconds and redraws it. Every value is set with
// textContent; no markup is ever parsed from the response. If a poll fails the band says so and keeps the last known
// alerts, marked stale: it is never left empty.
(function () {
  const band = document.querySelector("[data-alerts]");
  if (!band) return;
  const url = band.dataset.alerts, seconds = Number(band.dataset.seconds) || 15;
  let fetchedAt = Date.now();

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }
  function link(href, text) { const a = el("a", null, text); a.href = href; return a; }
  function minutes(s) { return Math.floor(s / 60) + " min"; }

  function render(d) {
    const list = el("ul", "alert-list"); list.id = "alert-list";
    for (const a of d.p1) {
      const li = el("li", "alert alert-p1 alert-" + a.state.toLowerCase());
      li.append(el("span", "prio", "P1"), " ", link(a.url, a.ticket_id),
                " " + a.label + " · raised " + a.raised_local + " · ");
      const age = el("span", "age", minutes(a.age_seconds)); age.dataset.age = a.age_seconds;
      li.append(age, " unacknowledged" + (a.claimed_by ? " · claimed by " + a.claimed_by : ""));
      list.append(li);
    }
    if (d.unassessed) {
      const u = d.unassessed, li = el("li", "alert alert-unassessed");
      li.append(el("span", "prio", "UNASSESSED"), " ",
                link(u.url, u.count + " ticket" + (u.count === 1 ? "" : "s") + " unassessed"),
                ", oldest from " + u.oldest_local + ". Handle as possible P1; never answered automatically.");
      list.append(li);
    }
    if (d.capacity) {
      const c = d.capacity, li = el("li", "alert alert-capacity");
      li.append(link(c.url, "Capacity alert"), ": false escalations to confirmed P1s are " + c.ratio +
                ":1 today, above " + c.threshold + ":1. Nothing is loosened automatically.");
      list.append(li);
    }
    if (!list.children.length) list.append(el("li", "alert alert-none", "No unacknowledged P1 alerts."));
    band.querySelector("#alert-list").replaceWith(list);
    band.querySelector(".alert-error")?.remove();
    band.classList.remove("stale");
  }

  function failed() {
    if (!band.querySelector(".alert-error")) {
      const p = el("p", "alert-error", "Alerts unavailable — retrying. The alerts below may be out of date; " +
                   "check the queue for P1 tickets.");
      p.setAttribute("role", "alert");
      band.prepend(p);
    }
    band.classList.add("stale");
  }

  async function poll() {
    try {
      const res = await fetch(url, { headers: { Accept: "application/json" }, cache: "no-store" });
      if (!res.ok) throw new Error(res.status);
      const d = await res.json();
      if (!Array.isArray(d.p1)) throw new Error("bad alert data");
      fetchedAt = Date.now();
      render(d);
    } catch (e) {
      failed();
    }
  }
  // Ages count up between polls, from the server's age at the last successful poll.
  setInterval(() => {
    const extra = (Date.now() - fetchedAt) / 1000;
    for (const a of band.querySelectorAll(".age")) a.textContent = minutes(Number(a.dataset.age) + extra);
  }, 10000);
  setInterval(() => { if (!document.hidden) poll(); }, seconds * 1000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
})();
