// The roast page's charts for a roast imported from Artisan: the full temperature curve with
// the marked moments, and the control settings under it on the same time axis.
//
// Everything drawn arrives in the page's JSON data island (#roast-curve-config), with every
// time in seconds from the moment the beans went in.
(function () {
  const config = JSON.parse(document.getElementById("roast-curve-config").textContent);
  const phone = window.matchMedia("(max-width: 640px)").matches;
  const symbol = config.symbol;

  const mmss = (seconds) =>
    `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`;
  const points = (values) => config.curve.times.map((x, i) => ({ x, y: values[i] }));

  // Both charts share this axis, so a control change lines up with the curve above it.
  const timeAxis = (title) => ({
    type: "linear",
    min: 0,
    max: config.totalSeconds,
    title: { display: title, text: "Time (minutes)" },
    // Whole minutes, whatever length the roast is; Chart.js would divide it evenly instead.
    afterBuildTicks: (axis) => {
      axis.ticks = [];
      const step = config.totalSeconds > (phone ? 360 : 900) ? 120 : 60;
      for (let at = 0; at <= config.totalSeconds; at += step) axis.ticks.push({ value: at });
    },
    ticks: { callback: mmss, maxRotation: 0 },
  });
  // A fixed axis width keeps the two plots' left edges in line whatever the labels are.
  const sameWidth = (axis) => {
    axis.width = 62;
  };
  const plugins = {
    tooltip: {
      callbacks: {
        title: (items) => (items.length ? mmss(items[0].parsed.x) : ""),
      },
    },
    // A short line for each name in the legend, not a filled box.
    legend: { labels: { usePointStyle: true, pointStyle: "line", pointStyleWidth: 32 } },
  };

  // A dashed line at each marked moment, named at the top; Chart.js has no built-in for this.
  const marks = {
    id: "marks",
    afterDatasetsDraw(chart) {
      const { ctx, chartArea, scales } = chart;
      ctx.save();
      ctx.font = "12px sans-serif";
      ctx.fillStyle = "#6b5d50";
      ctx.strokeStyle = "#a89a8c";
      ctx.setLineDash([5, 4]);
      config.marks.forEach((mark, i) => {
        const x = scales.x.getPixelForValue(mark.at);
        ctx.beginPath();
        ctx.moveTo(x, chartArea.top);
        ctx.lineTo(x, chartArea.bottom);
        ctx.stroke();
        if (chart.canvas.id === "curve-chart") {
          ctx.textAlign = "right";
          // Each name sits a line above the last, so two close together stay readable.
          ctx.fillText(`${mark.name} ${mmss(mark.at)}`, x - 4, chartArea.bottom - 8 - i * 15);
        }
      });
      ctx.restore();
    },
  };

  const line = (label, color, data, extra) => ({
    label,
    data,
    borderColor: color,
    backgroundColor: color,
    borderWidth: 2,
    pointRadius: 0,
    spanGaps: false,
    ...extra,
  });

  const temperatures = [
    line(`Beans (${symbol})`, "#d95f02", points(config.curve.bean)),
  ];
  if (config.curve.air.some((value) => value !== null)) {
    temperatures.push(
      line(`Air (${symbol})`, "#4a7fb5", points(config.curve.air), { borderDash: [10, 3] }),
    );
  }
  if (config.targetTemps.some((value) => value !== null)) {
    temperatures.push(
      line(
        `Target (${symbol})`,
        "#7570b3",
        config.targetTemps.map((y, i) => ({ x: (i + 1) * 60, y })),
        { borderDash: [3, 4], borderWidth: 3 },
      ),
    );
  }

  new Chart(document.getElementById("curve-chart"), {
    type: "line",
    data: { datasets: temperatures },
    options: {
      aspectRatio: phone ? 4 / 3 : 2,
      animation: false,
      interaction: { mode: "nearest", axis: "x", intersect: false },
      plugins,
      scales: {
        x: timeAxis(!config.controls.length),
        y: {
          title: { display: true, text: `Temperature (${symbol})` },
          afterFit: sameWidth,
        },
      },
    },
    plugins: [marks],
  });

  if (!config.controls.length) return;

  const colors = ["#1b9e77", "#7570b3", "#a6761d", "#e7298a"];
  const dashes = [[], [8, 4], [3, 3], [12, 3, 3, 3]];
  new Chart(document.getElementById("controls-chart"), {
    type: "line",
    data: {
      datasets: config.controls.map((control, i) => {
        // A setting holds until the next change, and the last one until the drop.
        const steps = control.changes.map(([x, y]) => ({ x, y }));
        steps.push({ x: config.totalSeconds, y: steps[steps.length - 1].y });
        const unit = control.unit ? ` (${control.unit})` : "";
        return line(control.name + unit, colors[i], steps, {
          borderDash: dashes[i],
          stepped: "before",
        });
      }),
    },
    options: {
      aspectRatio: phone ? 2 : 4,
      animation: false,
      interaction: { mode: "nearest", axis: "x", intersect: false },
      plugins,
      scales: {
        x: timeAxis(true),
        y: {
          beginAtZero: true,
          grace: "5%",
          title: { display: true, text: "Setting" },
          afterFit: sameWidth,
        },
      },
    },
    plugins: [marks],
  });
})();
