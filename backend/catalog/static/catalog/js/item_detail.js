(function () {
  const metricHelpModalElement = document.getElementById("metric-help-modal");
  if (!metricHelpModalElement) {
    return;
  }

  const metricHelpModal = bootstrap.Modal.getOrCreateInstance(metricHelpModalElement);

  function openMetricHelpModal(help) {
    if (!help) {
      return;
    }

    document.getElementById("metric-help-modal-title").textContent = help.title || "Metric";
    document.getElementById("metric-help-summary").textContent = help.summary || "";

    const detailsElement = document.getElementById("metric-help-details");
    detailsElement.innerHTML = "";
    (help.details || "")
      .split("\n\n")
      .filter((paragraph) => paragraph.trim())
      .forEach((paragraph) => {
        const paragraphElement = document.createElement("p");
        paragraphElement.className = "mb-3";
        paragraphElement.textContent = paragraph.trim();
        detailsElement.appendChild(paragraphElement);
      });

    document.getElementById("metric-help-interpretation").textContent =
      help.interpretation || "";
    metricHelpModal.show();
  }

  document.addEventListener("click", (event) => {
    const trigger = event.target.closest(".lot-metric-help-trigger");
    if (!trigger?.dataset.help) {
      return;
    }

    try {
      openMetricHelpModal(JSON.parse(trigger.dataset.help));
    } catch (error) {
      console.error("Could not parse metric help payload", error);
    }
  });
})();
