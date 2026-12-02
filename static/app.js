// Kickfeed – Filter, relative Zeiten, Teilen, Admin-Modus. Funktioniert auch ohne JS (dann ohne Filter).
(function () {
  "use strict";

  // --- Relative Zeiten aktuell halten -------------------------------------
  function rel(iso) {
    var mins = Math.floor((Date.now() - new Date(iso).getTime()) / 60000);
    if (mins < 1) return "gerade eben";
    if (mins < 60) return "vor " + mins + " Min.";
    if (mins < 1440) return "vor " + Math.floor(mins / 60) + " Std.";
    var d = Math.floor(mins / 1440);
    return d === 1 ? "vor 1 Tag" : "vor " + d + " Tagen";
  }
  function refreshTimes() {
    document.querySelectorAll("time.rel").forEach(function (t) {
      t.textContent = rel(t.getAttribute("datetime"));
    });
    var up = document.querySelector(".updated");
    if (up) up.textContent = "Aktualisiert " + rel(up.dataset.generated);
  }
  refreshTimes();
  setInterval(refreshTimes, 60000);

  // --- Filter (Verein, Kategorie), gemerkt im Browser ---------------------
  var state = { club: "", category: "" };
  try {
    var saved = JSON.parse(localStorage.getItem("kickfeed-filter") || "{}");
    state.club = saved.club || "";
    state.category = saved.category || "";
  } catch (e) { /* Speicher nicht verfügbar */ }

  function apply() {
    document.querySelectorAll(".chip").forEach(function (b) {
      b.classList.toggle("active", state[b.dataset.filter] === b.dataset.value);
    });
    document.querySelectorAll(".card").forEach(function (c) {
      var ok = (!state.club || c.dataset.club === state.club) &&
               (!state.category || c.dataset.category === state.category);
      c.hidden = !ok;
    });
    try { localStorage.setItem("kickfeed-filter", JSON.stringify(state)); } catch (e) {}
  }
  document.querySelectorAll(".chip").forEach(function (b) {
    b.addEventListener("click", function () {
      state[b.dataset.filter] = b.dataset.value;
      apply();
    });
  });
  // Gespeicherten Filter verwerfen, wenn es den Verein/die Kategorie nicht mehr gibt
  // (nur auf der News-Seite; der Spielplan-Check hat keine Filter und darf den gemerkten Filter nicht löschen)
  if (document.querySelector(".filters")) {
    ["club", "category"].forEach(function (k) {
      if (state[k] && !document.querySelector('.chip[data-filter="' + k + '"][data-value="' + state[k] + '"]')) state[k] = "";
    });
    apply();
  }

  // --- Hinweis-Toast -------------------------------------------------------
  function toast(msg) {
    var t = document.createElement("div");
    t.className = "toast";
    t.textContent = msg;
    document.body.appendChild(t);
    setTimeout(function () { t.remove(); }, 1800);
  }
  function copy(text, msg) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(function () { toast(msg); }, function () { prompt("Kopieren:", text); });
    } else {
      prompt("Kopieren:", text);
    }
  }

  // --- Teilen --------------------------------------------------------------
  document.querySelectorAll(".share").forEach(function (b) {
    b.addEventListener("click", function () {
      var url = location.origin + location.pathname + "#" + b.dataset.id;
      if (navigator.share) {
        navigator.share({ title: "Kickfeed", text: b.dataset.text, url: url }).catch(function () {});
      } else {
        copy(url, "Link kopiert");
      }
    });
  });

  // --- Admin-Modus (?admin=1 an, ?admin=0 aus) -----------------------------
  try {
    var p = new URLSearchParams(location.search);
    if (p.get("admin") === "1") localStorage.setItem("kickfeed-admin", "1");
    if (p.get("admin") === "0") localStorage.removeItem("kickfeed-admin");
    if (localStorage.getItem("kickfeed-admin") === "1") document.body.classList.add("admin");
  } catch (e) {}
  document.querySelectorAll(".copy-id").forEach(function (b) {
    b.addEventListener("click", function () { copy(b.dataset.id, "Story-ID kopiert"); });
  });
})();
