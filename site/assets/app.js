/* Les parcours du Tour — carte des étapes de toutes les éditions. */
(() => {
  "use strict";

  const TYPE_LABELS = { road: "En ligne", itt: "Contre-la-montre individuel", ttt: "Contre-la-montre par équipes", prologue: "Prologue" };
  const PREC_CLASS = ["p0", "p1", "p2", "p3"];
  const STOPS = ["#24519d", "#6a3d9a", "#b8336a", "#e2582b", "#c99700"];

  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function hex(c) { return [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16)); }
  function ramp(t) {
    t = Math.max(0, Math.min(1, t));
    const x = t * (STOPS.length - 1), i = Math.min(Math.floor(x), STOPS.length - 2), f = x - i;
    const a = hex(STOPS[i]), b = hex(STOPS[i + 1]);
    return "#" + a.map((v, k) => Math.round(v + (b[k] - v) * f).toString(16).padStart(2, "0")).join("");
  }
  function fmtDate(d) {
    if (!d) return "";
    return new Date(d + "T12:00:00").toLocaleDateString("fr-FR", { day: "numeric", month: "long" });
  }
  function stageLabel(p) {
    if (p.type === "prologue" || p.id === "0" || p.id === "p") return "Prologue";
    return "Étape " + p.id.replace(/^(\d+)([a-z])$/, "$1 $2").replace(/ ([a-z])$/, (m, l) => " (" + l + ")");
  }

  // --- Carte -------------------------------------------------------------
  const ign = (layer, fmt, minZ, maxZ, attr) => L.tileLayer(
    "https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=" + layer +
    "&STYLE=normal&TILEMATRIXSET=PM&FORMAT=" + fmt + "&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}",
    { minNativeZoom: minZ, maxNativeZoom: maxZ, maxZoom: 18, attribution: attr || "© IGN" });

  const bases = {
    "Clair": L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",
      { maxZoom: 19, className: "tiles-light", attribution: "© OpenStreetMap" }),
    "OpenStreetMap": L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png",
      { maxZoom: 19, attribution: "© OpenStreetMap" }),
    "Plan IGN": ign("GEOGRAPHICALGRIDSYSTEMS.PLANIGNV2", "image/png", 0, 19),
  };
  const historic = {
    "Carte d'état-major (1820-1866)": ign("GEOGRAPHICALGRIDSYSTEMS.ETATMAJOR40", "image/jpeg", 6, 15, "© IGN — carte d'état-major"),
    "Carte IGN 1950": ign("GEOGRAPHICALGRIDSYSTEMS.MAPS.SCAN50.1950", "image/jpeg", 3, 15, "© IGN — SCAN 50 historique"),
    "Photos aériennes 1950-1965": ign("ORTHOIMAGERY.ORTHOPHOTOS.1950-1965", "image/png", 0, 18, "© IGN — photographies historiques"),
  };

  const map = L.map("map", { zoomControl: true, preferCanvas: false }).setView([46.6, 2.5], 6);
  bases["Clair"].addTo(map);
  L.control.layers(bases, historic, { collapsed: true }).addTo(map);
  L.control.scale({ imperial: false }).addTo(map);

  const routeLayer = L.featureGroup().addTo(map);
  const pointLayer = L.layerGroup().addTo(map);

  // --- État ------------------------------------------------------------
  let INDEX = null, current = null, stageLayers = new Map(), selected = null, overviewMode = false, overviewCache = null;
  const cache = new Map();

  async function getJSON(url) {
    if (cache.has(url)) return cache.get(url);
    const r = await fetch(url);
    if (!r.ok) throw new Error(url + " : " + r.status);
    const j = await r.json();
    cache.set(url, j);
    return j;
  }

  function setHash(year, stage) {
    const h = "#" + year + (stage ? "/" + stage : "");
    if (location.hash !== h) history.replaceState(null, "", h);
  }

  // --- Édition ---------------------------------------------------------
  async function showEdition(year, stageId, fit = true) {
    overviewMode = false;
    $("#all").classList.remove("on");
    const data = await getJSON("data/" + year + ".json");
    current = data;
    $("#year").value = year;
    $("#timeline").value = INDEX.editions.findIndex((e) => e.year === year);
    routeLayer.clearLayers(); pointLayer.clearLayers(); stageLayers.clear(); selected = null;

    const feats = data.features;
    const n = feats.length;
    let prevFinish = null;
    feats.forEach((f, i) => {
      const p = f.properties, color = ramp(n > 1 ? i / (n - 1) : 0);
      p._color = color; p._index = i;
      // Liaison (transfert) entre l'arrivée précédente et le départ
      if (prevFinish && p.startPt && (prevFinish[0] !== p.startPt[0] || prevFinish[1] !== p.startPt[1])) {
        L.polyline([[prevFinish[1], prevFinish[0]], [p.startPt[1], p.startPt[0]]],
          { color: "#888", weight: 1.5, dashArray: "2 6", interactive: false }).addTo(routeLayer);
      }
      if (p.finishPt) prevFinish = p.finishPt;
      if (!f.geometry) return;
      let layer;
      if (f.geometry.type === "Point") {
        const [lon, lat] = f.geometry.coordinates;
        layer = L.circleMarker([lat, lon], { radius: 9, color, weight: 3, fill: false });
      } else {
        layer = L.polyline(f.geometry.coordinates.map(([lon, lat]) => [lat, lon]), styleFor(p, false));
      }
      layer.on("click", () => selectStage(p.id, false));
      layer.on("mouseover", () => { if (selected !== p.id) layer.setStyle(styleFor(p, true)); });
      layer.on("mouseout", () => { if (selected !== p.id) layer.setStyle(styleFor(p, false)); });
      layer.bindTooltip(esc(stageLabel(p)) + " · " + esc(p.start) + (p.finish && p.finish !== p.start ? " → " + esc(p.finish) : ""), { sticky: true });
      layer.addTo(routeLayer);
      stageLayers.set(p.id, layer);
    });

    // Villes-étapes
    const towns = new Map();
    feats.forEach((f) => {
      const p = f.properties;
      [[p.startPt, p.start], [p.finishPt, p.finish]].forEach(([c, name]) => {
        if (!c) return;
        const k = c.join(",");
        if (!towns.has(k)) towns.set(k, { c, name, stages: [] });
        if (!towns.get(k).stages.includes(p.id)) towns.get(k).stages.push(stageLabel(p));
      });
    });
    towns.forEach((t) => {
      L.circleMarker([t.c[1], t.c[0]], { radius: 4, color: "#222", weight: 1.5, fillColor: "#fff", fillOpacity: 1 })
        .bindTooltip("<b>" + esc(t.name) + "</b><br>" + esc([...new Set(t.stages)].join(", ")))
        .addTo(pointLayer);
    });

    renderInfo(data);
    renderStages(feats);
    if (stageId && stageLayers.has(stageId)) selectStage(stageId, true);
    else {
      setHash(year);
      if (fit && routeLayer.getLayers().length) map.fitBounds(routeLayer.getBounds(), { padding: [30, 30] });
    }
  }

  function styleFor(p, hover) {
    const s = { color: p._color, weight: hover ? 6 : 3.5, opacity: 0.95, lineJoin: "round" };
    if (p.precision === 0) { s.dashArray = "8 7"; s.weight = hover ? 5 : 2.5; }
    return s;
  }

  function renderInfo(data) {
    const e = INDEX.editions.find((x) => x.year === data.year);
    const srcs = (data.sources || []).map((s) => s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a>` : esc(s.title)).join(" · ");
    const prec = Object.entries(e.precision).map(([k, v]) => `<span class="badge ${PREC_CLASS[k]}" title="${esc(INDEX.precision_labels[k])}">${v}</span>`).join("");
    $("#edition-info").innerHTML = `
      <h2>Tour de France ${data.year}</h2>
      <p class="meta">${fmtDate(data.start_date)}${data.end_date ? " – " + fmtDate(data.end_date) : ""} · ${e.stages} étapes · ${e.km.toLocaleString("fr-FR")} km</p>
      <p class="meta">Précision des tracés : ${prec}</p>
      ${data.note ? `<p class="note">${esc(data.note)}</p>` : ""}
      <p class="sources">Sources : ${srcs}</p>`;
  }

  function renderStages(feats) {
    const ol = $("#stages");
    ol.innerHTML = "";
    feats.forEach((f) => {
      const p = f.properties;
      const li = document.createElement("li");
      li.dataset.id = p.id;
      li.innerHTML = `
        <span class="swatch ${p.precision === 0 ? "dashed" : ""}" style="--c:${p._color}"></span>
        <span class="num">${esc(stageLabel(p))}</span>
        <span class="date">${fmtDate(p.date)}</span>
        <span class="route">${esc(p.start)}${p.finish && p.finish !== p.start ? " → " + esc(p.finish) : ""}</span>
        <span class="km">${p.km ? p.km.toLocaleString("fr-FR") + " km" : ""}${p.type !== "road" ? " · " + esc(TYPE_LABELS[p.type] || p.type) : ""}</span>
        <span class="badge ${PREC_CLASS[p.precision]}" title="${esc(INDEX.precision_labels[p.precision])}">${p.precision}</span>`;
      li.addEventListener("click", () => selectStage(p.id, true));
      ol.appendChild(li);
    });
  }

  function selectStage(id, zoom) {
    if (!current) return;
    const f = current.features.find((x) => x.properties.id === id);
    if (!f) return;
    const p = f.properties;
    if (selected && stageLayers.has(selected)) {
      const prev = current.features.find((x) => x.properties.id === selected).properties;
      stageLayers.get(selected).setStyle(styleFor(prev, false));
    }
    selected = id;
    const layer = stageLayers.get(id);
    pointLayer.eachLayer((l) => { if (l.options.className === "via") pointLayer.removeLayer(l); });
    document.querySelectorAll("#stages li").forEach((li) => li.classList.toggle("sel", li.dataset.id === id));
    document.querySelector(`#stages li[data-id="${CSS.escape(id)}"]`)?.scrollIntoView({ block: "nearest" });
    setHash(current.year, id);
    if (!layer) return;
    layer.setStyle({ ...styleFor(p, true), weight: 7 });
    layer.bringToFront?.();
    p.via.forEach((v) => {
      if (!v.c) return;
      const m = v.k === "col"
        ? L.marker([v.c[1], v.c[0]], { icon: L.divIcon({ className: "via col", html: "▲", iconSize: [14, 14] }), className: "via" })
        : L.circleMarker([v.c[1], v.c[0]], { radius: 3, color: p._color, weight: 1, fillColor: "#fff", fillOpacity: 1, className: "via" });
      m.options.className = "via";
      m.bindTooltip(esc(v.n)).addTo(pointLayer);
    });
    if (zoom) {
      if (layer.getBounds) map.fitBounds(layer.getBounds(), { padding: [40, 40], maxZoom: 12 });
      else map.setView(layer.getLatLng(), 12);
    }
    const srcs = p.sources.map((s) => s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a>` : esc(s.title));
    if (p.track_source) srcs.push(esc(p.track_source));
    const html = `
      <div class="popup">
        <h3>${esc(stageLabel(p))} · ${fmtDate(p.date)} ${current.year}</h3>
        <p><b>${esc(p.start)}</b>${p.finish && p.finish !== p.start ? " → <b>" + esc(p.finish) + "</b>" : ""}</p>
        <p>${esc(TYPE_LABELS[p.type] || p.type)}${p.km ? " · " + p.km.toLocaleString("fr-FR") + " km (officiel)" : ""}${p.drawn_km ? " · " + p.drawn_km.toLocaleString("fr-FR") + " km tracés" : ""}</p>
        <p class="badge-line"><span class="badge ${PREC_CLASS[p.precision]}">${p.precision}</span> ${esc(INDEX.precision_labels[p.precision])}</p>
        ${p.via.length ? `<p class="via-list">Par ${p.via.map((v) => (v.k === "col" ? "▲ " : "") + esc(v.n)).join(", ")}</p>` : ""}
        ${p.note ? `<p class="note">${esc(p.note)}</p>` : ""}
        ${srcs.length ? `<p class="sources">Sources : ${srcs.join(" · ")}</p>` : ""}
        ${p.wikidata ? `<p class="sources"><a href="https://www.wikidata.org/wiki/${esc(p.wikidata)}" target="_blank" rel="noopener">Wikidata ${esc(p.wikidata)}</a></p>` : ""}
      </div>`;
    const ll = layer.getLatLngs ? layer.getLatLngs() : null;
    const anchor = ll && ll.length ? ll[Math.floor(ll.length / 2)] : layer.getLatLng();
    L.popup({ maxWidth: 340, autoPan: !zoom }).setLatLng(anchor).setContent(html).openOn(map);
  }

  // --- Vue d'ensemble ---------------------------------------------------
  async function showOverview() {
    overviewMode = true;
    $("#all").classList.add("on");
    if (!overviewCache) overviewCache = await getJSON("data/overview.json");
    routeLayer.clearLayers(); pointLayer.clearLayers(); stageLayers.clear(); current = null; selected = null;
    map.closePopup();
    const years = INDEX.editions.map((e) => e.year), y0 = years[0], y1 = years[years.length - 1];
    overviewCache.forEach(([year, id, coords]) => {
      L.polyline(coords.map(([lon, lat]) => [lat, lon]),
        { color: ramp((year - y0) / (y1 - y0)), weight: 1.5, opacity: 0.45 })
        .bindTooltip(year + " · " + stageLabel({ id, type: "" }), { sticky: true })
        .on("click", () => showEdition(year, id))
        .addTo(routeLayer);
    });
    $("#edition-info").innerHTML = `<h2>Toutes les éditions</h2>
      <p class="meta">${INDEX.editions.length} éditions · ${INDEX.editions.reduce((a, e) => a + e.stages, 0).toLocaleString("fr-FR")} étapes</p>
      <p class="meta"><span class="grad"></span> ${y0} → ${y1}</p>
      <p>Cliquez sur un tracé pour ouvrir l'édition correspondante.</p>`;
    $("#stages").innerHTML = "";
    history.replaceState(null, "", "#toutes");
    map.fitBounds(routeLayer.getBounds(), { padding: [20, 20] });
  }

  // --- Démarrage ---------------------------------------------------------
  async function init() {
    INDEX = await getJSON("data/index.json");
    const sel = $("#year");
    INDEX.editions.forEach((e) => sel.add(new Option(e.year, e.year)));
    const tl = $("#timeline");
    tl.min = 0; tl.max = INDEX.editions.length - 1;
    $("#generated").textContent = INDEX.generated;
    $("#legend").innerHTML = Object.entries(INDEX.precision_labels).map(([k, v]) => `<li><span class="badge ${PREC_CLASS[k]}">${k}</span> ${esc(v)}</li>`).join("");

    // Bande de couverture : une barre par édition, empilée par niveau de précision
    const cov = $("#coverage");
    INDEX.editions.forEach((e) => {
      const bar = document.createElement("span");
      bar.title = e.year + " — " + Object.entries(e.precision).map(([k, v]) => v + " étape(s) en précision " + k).join(", ");
      [3, 2, 1, 0].forEach((k) => {
        const v = e.precision[k] || 0;
        if (!v) return;
        const seg = document.createElement("i");
        seg.className = PREC_CLASS[k];
        seg.style.flex = v;
        bar.appendChild(seg);
      });
      bar.addEventListener("click", () => showEdition(e.year));
      cov.appendChild(bar);
    });

    const step = (d) => {
      const i = INDEX.editions.findIndex((e) => e.year === (current ? current.year : +sel.value));
      const j = Math.max(0, Math.min(INDEX.editions.length - 1, i + d));
      showEdition(INDEX.editions[j].year);
    };
    sel.addEventListener("change", () => showEdition(+sel.value));
    tl.addEventListener("input", () => showEdition(INDEX.editions[+tl.value].year));
    $("#prev").addEventListener("click", () => step(-1));
    $("#next").addEventListener("click", () => step(1));
    $("#all").addEventListener("click", () => (overviewMode ? showEdition(+sel.value) : showOverview()));
    document.addEventListener("keydown", (e) => {
      if (e.target.matches("input, select, textarea")) return;
      if (e.key === "ArrowLeft") step(-1);
      if (e.key === "ArrowRight") step(1);
    });
    window.addEventListener("hashchange", fromHash);
    fromHash();
  }

  function fromHash() {
    const h = location.hash.slice(1);
    if (h === "toutes") return showOverview();
    const [y, s] = h.split("/");
    const year = INDEX.editions.some((e) => e.year === +y) ? +y : defaultYear();
    if (current && current.year === year && s) return selectStage(decodeURIComponent(s), true);
    showEdition(year, s ? decodeURIComponent(s) : null);
  }

  function defaultYear() {
    const thisYear = new Date().getFullYear();
    const past = INDEX.editions.filter((e) => e.year <= thisYear);
    return (past.length ? past[past.length - 1] : INDEX.editions[0]).year;
  }

  init().catch((e) => { $("#edition-info").textContent = "Erreur de chargement : " + e.message; console.error(e); });
})();
