/* PedalBenchmark chart grid — Cadet-style pedal [%] vs metric curves */
const DriveScopePedal = (() => {
  const COLORS = ["#f778ba", "#d4a574", "#79c0ff", "#3fce6a", "#e3b341", "#ff7b72", "#d2a8ff", "#a5d6ff"];

  async function fetchCatalog() {
    return (await fetch("/api/pedal-benchmark/catalog")).json();
  }

  async function fetchComparison(sessionId) {
    return (await fetch(`/api/benchmarks/${sessionId}/pedal-benchmark`)).json();
  }

  function el(tag, cls, html) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (html != null) e.innerHTML = html;
    return e;
  }

  function drawChart(svg, metric, series, width, height) {
    const pad = { l: 48, r: 16, t: 28, b: 36 };
    const W = width - pad.l - pad.r;
    const H = height - pad.t - pad.b;
    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.innerHTML = "";

    const allY = [];
    series.forEach((s) => {
      const c = (s.curves || {})[metric.id];
      if (c) c.values.forEach((v) => { if (v != null) allY.push(v); });
    });
    if (!allY.length) {
      svg.innerHTML = `<text x="${width/2}" y="${height/2}" fill="#7d8a99" text-anchor="middle" font-size="12">No data for this metric</text>`;
      return;
    }
    const yMin = Math.min(0, ...allY);
    const yMax = Math.max(...allY) * 1.1 || 1;
    const x = (p) => pad.l + (p / 100) * W;
    const y = (v) => pad.t + H - ((v - yMin) / (yMax - yMin || 1)) * H;

    // grid
    for (let p = 0; p <= 100; p += 20) {
      const lx = x(p);
      svg.innerHTML += `<line x1="${lx}" y1="${pad.t}" x2="${lx}" y2="${pad.t+H}" stroke="#1c2430" stroke-width="1"/>`;
      svg.innerHTML += `<text x="${lx}" y="${pad.t+H+14}" fill="#7d8a99" font-size="9" text-anchor="middle">${p}</text>`;
    }
    for (let i = 0; i <= 4; i++) {
      const v = yMin + (yMax - yMin) * i / 4;
      const ly = y(v);
      svg.innerHTML += `<line x1="${pad.l}" y1="${ly}" x2="${pad.l+W}" y2="${ly}" stroke="#1c2430" stroke-width="1"/>`;
      svg.innerHTML += `<text x="${pad.l-6}" y="${ly+3}" fill="#7d8a99" font-size="9" text-anchor="end">${v.toFixed(2)}</text>`;
    }

    // axes labels
    svg.innerHTML += `<text x="${pad.l+W/2}" y="${height-4}" fill="#9fb0c4" font-size="10" text-anchor="middle">CAN Pedal [%]</text>`;
    svg.innerHTML += `<text x="12" y="${pad.t+H/2}" fill="#9fb0c4" font-size="10" text-anchor="middle" transform="rotate(-90 12 ${pad.t+H/2})">${metric.y_label || metric.name}</text>`;
    svg.innerHTML += `<text x="${pad.l}" y="16" fill="#e6edf3" font-size="11" font-weight="600">${metric.name}</text>`;

    series.forEach((s, si) => {
      const c = (s.curves || {})[metric.id];
      if (!c || !c.pedal.length) return;
      const col = COLORS[si % COLORS.length];
      const pts = [];
      c.pedal.forEach((p, i) => {
        const v = c.values[i];
        if (v != null) pts.push(`${x(p)},${y(v)}`);
      });
      if (pts.length > 1)
        svg.innerHTML += `<polyline fill="none" stroke="${col}" stroke-width="1.8" points="${pts.join(" ")}"/>`;
      c.pedal.forEach((p, i) => {
        const v = c.values[i];
        if (v != null)
          svg.innerHTML += `<circle cx="${x(p)}" cy="${y(v)}" r="3.5" fill="${col}" stroke="#0b0f14" stroke-width="1"/>`;
      });
    });
  }

  function mount(root, sessionId) {
    root.innerHTML = `<div class="pb-wrap"><div class="pb-head"><button class="bench-back" id="pbBack">← Back</button>
      <h2 class="pb-title">Pedal Benchmark</h2></div>
      <div class="pb-tabs" id="pbTabs"></div>
      <div class="pb-legend" id="pbLegend"></div>
      <div class="pb-grid" id="pbGrid"></div></div>`;

    root.querySelector("#pbBack").onclick = () => {
      root.innerHTML = "";
      root.style.display = "none";
      document.querySelector(".bench-results-area")?.style && (document.querySelector("#benchResults").style.display = "block");
    };

    Promise.all([fetchCatalog(), fetchComparison(sessionId)]).then(([catalog, data]) => {
      const tabs = root.querySelector("#pbTabs");
      const grid = root.querySelector("#pbGrid");
      const legend = root.querySelector("#pbLegend");
      const series = data.series || [];
      const cats = catalog.categories || [];

      series.forEach((s, i) => {
        legend.innerHTML += `<span class="pb-leg"><i style="background:${COLORS[i % COLORS.length]}"></i>${s.label || s.vehicle}</span>`;
      });

      let activeCat = cats[0]?.id;
      cats.forEach((cat) => {
        const btn = el("button", "pb-tab" + (cat.id === activeCat ? " active" : ""), cat.name);
        btn.onclick = () => {
          tabs.querySelectorAll(".pb-tab").forEach((b) => b.classList.remove("active"));
          btn.classList.add("active");
          renderCategory(grid, cat, series);
        };
        tabs.appendChild(btn);
      });

      if (cats.length) renderCategory(grid, cats[0], series);
    }).catch((e) => {
      root.querySelector("#pbGrid").innerHTML = `<p class="bench-note">Could not load pedal benchmark: ${e.message}</p>`;
    });
  }

  function renderCategory(grid, cat, series) {
    grid.innerHTML = "";
    const metrics = cat.metrics || [];
    metrics.forEach((metric) => {
      const card = el("div", "pb-chart-card");
      const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      svg.classList.add("pb-chart");
      card.appendChild(svg);
      drawChart(svg, metric, series, 420, 260);
      grid.appendChild(card);
    });
  }

  return { mount, fetchCatalog, fetchComparison };
})();
