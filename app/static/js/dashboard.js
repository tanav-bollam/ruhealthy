// Dashboard trend charts (Chart.js, vendored). Data comes from <script type="application/json" id="chart-data">.
// Form: daily totals are discrete days -> columns; one measure per chart (no dual axis); the user's goal, if set,
// is a dashed neutral reference line, and then a legend names both series. Colors are read from CSS roles so
// light/dark each use their own validated steps.
(function () {
  "use strict";
  var el = document.getElementById("chart-data");
  if (!el || typeof Chart === "undefined") return;
  var data = JSON.parse(el.textContent);
  var css = getComputedStyle(document.documentElement);
  var role = function (name) { return css.getPropertyValue(name).trim(); };
  var charts = [];

  function label(iso, range) {
    var d = new Date(iso + "T12:00:00");
    return range === "week"
      ? d.toLocaleDateString(undefined, { weekday: "short" })
      : d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
  }

  function build(canvasId, field, goal, unit, range) {
    var rows = data[range];
    var datasets = [{
      type: "bar",
      label: unit === "kcal" ? "Calories" : "Protein",
      data: rows.map(function (r) { return r[field]; }),
      backgroundColor: role("--series-1"),
      hoverBackgroundColor: role("--series-1"),
      borderRadius: { topLeft: 4, topRight: 4 },
      borderSkipped: "start",
      maxBarThickness: 28,
      categoryPercentage: 0.8,
      barPercentage: 0.9,
      order: 2
    }];
    if (goal) {
      datasets.push({
        type: "line",
        label: "Your goal",
        data: rows.map(function () { return goal; }),
        borderColor: role("--goal-line"),
        borderWidth: 2,
        borderDash: [6, 4],
        pointRadius: 0,
        pointHitRadius: 0,
        order: 1
      });
    }
    var ctx = document.getElementById(canvasId);
    return new Chart(ctx, {
      data: { labels: rows.map(function (r) { return label(r.date, range); }), datasets: datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false,
        interaction: { mode: "index", intersect: false },
        plugins: {
          legend: {
            display: datasets.length > 1,
            position: "top",
            align: "end",
            labels: { color: role("--text-primary"), boxWidth: 12, boxHeight: 12, usePointStyle: false }
          },
          tooltip: {
            callbacks: {
              title: function (items) { return rows[items[0].dataIndex].date; },
              label: function (item) {
                var v = item.parsed.y;
                return item.dataset.label + ": " + Math.round(v).toLocaleString() + " " + unit;
              }
            }
          }
        },
        scales: {
          x: {
            grid: { display: false },
            ticks: { color: role("--text-secondary"), maxRotation: 0, autoSkip: true, maxTicksLimit: range === "week" ? 7 : 8 },
            border: { color: role("--grid-line") }
          },
          y: {
            beginAtZero: true,
            grid: { color: role("--grid-line") },
            border: { display: false },
            ticks: { color: role("--text-secondary"), maxTicksLimit: 5 }
          }
        }
      }
    });
  }

  function render(range) {
    charts.forEach(function (c) { c.destroy(); });
    charts = [
      build("chart-kcal", "calories", data.goals.calories, "kcal", range),
      build("chart-protein", "protein_g", data.goals.protein_g, "g", range)
    ];
    document.querySelectorAll("#trend-table tbody tr").forEach(function (tr) {
      tr.classList.toggle("hidden-row", range === "week" && tr.dataset.inWeek !== "yes");
    });
    document.querySelectorAll(".range-toggle button").forEach(function (b) {
      var on = b.dataset.range === range;
      b.setAttribute("aria-pressed", on ? "true" : "false");
      b.classList.toggle("outline", !on);
    });
  }

  document.querySelectorAll(".range-toggle button").forEach(function (b) {
    b.addEventListener("click", function () { render(b.dataset.range); });
  });
  render("week");
})();
