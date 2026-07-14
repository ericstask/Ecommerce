(function () {
  const configElement = document.getElementById("batch-enrich-config");
  if (!configElement) {
    return;
  }

  const config = JSON.parse(configElement.textContent);
  const selectAllCheckbox = document.getElementById("select-all-items");
  const itemCheckboxes = () => Array.from(document.querySelectorAll(".item-select"));
  const selectedCountLabel = document.getElementById("selected-count-label");
  const enrichSelectedBtn = document.getElementById("enrich-selected-btn");
  const enrichAllBtn = document.getElementById("enrich-all-pending-btn");
  const enrichSelectedSpinner = document.getElementById("enrich-selected-spinner");
  const enrichAllSpinner = document.getElementById("enrich-all-spinner");
  const successAlert = document.getElementById("enrich-success-alert");
  const errorAlert = document.getElementById("enrich-error-alert");
  const detailModalElement = document.getElementById("detail-modal");
  const detailModal = detailModalElement
    ? bootstrap.Modal.getOrCreateInstance(detailModalElement)
    : null;

  function csrfToken() {
    return document.querySelector('meta[name="csrf-token"]')?.content || "";
  }

  function selectedIds() {
    return itemCheckboxes()
      .filter((checkbox) => checkbox.checked)
      .map((checkbox) => Number(checkbox.value));
  }

  function updateSelectionUi() {
    const count = selectedIds().length;
    const total = itemCheckboxes().length;

    if (selectedCountLabel) {
      selectedCountLabel.textContent = String(count);
    }
    if (enrichSelectedBtn) {
      enrichSelectedBtn.disabled = count === 0;
    }
    if (selectAllCheckbox) {
      selectAllCheckbox.checked = total > 0 && count === total;
      selectAllCheckbox.indeterminate = count > 0 && count < total;
    }
  }

  function showAlert(element, message) {
    if (!element) {
      return;
    }
    element.textContent = message;
    element.classList.remove("d-none");
  }

  function hideAlerts() {
    successAlert?.classList.add("d-none");
    errorAlert?.classList.add("d-none");
  }

  function setLoading(isLoading, mode) {
    const spinner = mode === "all" ? enrichAllSpinner : enrichSelectedSpinner;
    spinner?.classList.toggle("d-none", !isLoading);
    if (enrichAllBtn) {
      enrichAllBtn.disabled = isLoading || enrichAllBtn.dataset.empty === "true";
    }
    if (enrichSelectedBtn) {
      enrichSelectedBtn.disabled = isLoading || selectedIds().length === 0;
    }
  }

  function rawDataUrl(itemId) {
    return config.rawDataUrlTemplate.replace("/0/", `/${itemId}/`);
  }

  function openDetailModal({ heading, title, body, isError = false }) {
    document.getElementById("detail-modal-heading").textContent = heading;
    document.getElementById("detail-modal-title").textContent = title;
    document.getElementById("detail-modal-loading").classList.add("d-none");
    document.getElementById("detail-modal-error").classList.add("d-none");

    const bodyElement = document.getElementById("detail-modal-body");
    const codeElement = bodyElement.querySelector("code");
    codeElement.textContent = body;
    bodyElement.classList.remove("d-none");
    bodyElement.classList.toggle("text-danger", isError);
    detailModal?.show();
  }

  async function postEnrich(body, mode) {
    hideAlerts();
    setLoading(true, mode);

    try {
      const response = await fetch(config.enrichUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrfToken(),
        },
        body: JSON.stringify(body),
      });

      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.error || response.statusText || "Enrichment request failed");
      }

      let message = `Matched ${data.matched}, not found ${data.not_found}, errors ${data.error}.`;
      if (data.skipped) {
        message += ` Skipped ${data.skipped} already matched.`;
      }
      showAlert(successAlert, message);
      window.setTimeout(() => window.location.reload(), 800);
    } catch (error) {
      showAlert(errorAlert, error.message || "Enrichment failed");
      setLoading(false, mode);
      updateSelectionUi();
    }
  }

  selectAllCheckbox?.addEventListener("change", () => {
    const checked = selectAllCheckbox.checked;
    itemCheckboxes().forEach((checkbox) => {
      checkbox.checked = checked;
    });
    updateSelectionUi();
  });

  itemCheckboxes().forEach((checkbox) => {
    checkbox.addEventListener("change", updateSelectionUi);
  });

  enrichSelectedBtn?.addEventListener("click", () => {
    const ids = selectedIds();
    if (!ids.length) {
      return;
    }
    postEnrich({ item_ids: ids }, "selected");
  });

  enrichAllBtn?.addEventListener("click", () => {
    postEnrich({}, "all");
  });

  document.querySelectorAll(".view-raw-data-btn").forEach((button) => {
    button.addEventListener("click", async () => {
      const itemId = button.dataset.itemId;
      const itemTitle = button.dataset.itemTitle;

      document.getElementById("detail-modal-heading").textContent = "Raw manifest JSON";
      document.getElementById("detail-modal-title").textContent = itemTitle;
      document.getElementById("detail-modal-loading").classList.remove("d-none");
      document.getElementById("detail-modal-error").classList.add("d-none");
      document.getElementById("detail-modal-body").classList.add("d-none");
      detailModal?.show();

      try {
        const response = await fetch(rawDataUrl(itemId));
        const data = await response.json();
        if (!response.ok) {
          throw new Error("Could not load raw data");
        }
        if (data.raw_data == null) {
          document.getElementById("detail-modal-loading").classList.add("d-none");
          document.getElementById("detail-modal-error").textContent =
            "No raw JSON stored for this item.";
          document.getElementById("detail-modal-error").classList.remove("d-none");
          return;
        }

        openDetailModal({
          heading: "Raw manifest JSON",
          title: itemTitle,
          body: JSON.stringify(data.raw_data, null, 2),
        });
      } catch (error) {
        document.getElementById("detail-modal-loading").classList.add("d-none");
        document.getElementById("detail-modal-error").textContent =
          error.message || "Could not load raw data";
        document.getElementById("detail-modal-error").classList.remove("d-none");
      }
    });
  });

  document.querySelectorAll(".view-enrichment-error-btn").forEach((button) => {
    button.addEventListener("click", () => {
      openDetailModal({
        heading: "Enrichment error",
        title: button.dataset.itemTitle,
        body: button.dataset.enrichmentError,
        isError: true,
      });
    });
  });

  updateSelectionUi();

  document.getElementById("batch-items-table")?.addEventListener("click", (event) => {
    if (event.target.closest("button, input, label, a, .select-column")) {
      return;
    }

    const row = event.target.closest("tr[data-item-url]");
    if (row?.dataset.itemUrl) {
      window.location.href = row.dataset.itemUrl;
    }
  });

  const scoreLotBtn = document.getElementById("score-lot-btn");
  const scoreLotLabel = document.getElementById("score-lot-label");
  const scoreLotSpinner = document.getElementById("score-lot-spinner");
  const scoreStatusSummary = document.getElementById("lot-score-status-summary");
  const toggleLotScoreDetailsBtn = document.getElementById("toggle-lot-score-details");
  const toggleLotScoreDetailsLabel = document.getElementById("toggle-lot-score-details-label");

  function setLotScoreDetailsExpanded(expanded) {
    if (toggleLotScoreDetailsLabel) {
      toggleLotScoreDetailsLabel.textContent = expanded ? "Hide metrics" : "Show all metrics";
    }
    if (toggleLotScoreDetailsBtn) {
      toggleLotScoreDetailsBtn.setAttribute("aria-expanded", expanded ? "true" : "false");
    }
  }

  function bindLotScoreDetailsCollapse() {
    const details = document.getElementById("lot-score-details");
    if (!details || details.dataset.collapseBound === "true") {
      return;
    }

    details.dataset.collapseBound = "true";
    details.addEventListener("show.bs.collapse", () => {
      setLotScoreDetailsExpanded(true);
    });
    details.addEventListener("hide.bs.collapse", () => {
      setLotScoreDetailsExpanded(false);
    });
  }

  function updateLotScoreDetailsToggle() {
    if (!toggleLotScoreDetailsBtn) {
      return;
    }

    const hasDetails = Boolean(document.getElementById("lot-score-details"));
    toggleLotScoreDetailsBtn.classList.toggle("d-none", !hasDetails);
    bindLotScoreDetailsCollapse();
    if (hasDetails) {
      setLotScoreDetailsExpanded(false);
    }
  }

  updateLotScoreDetailsToggle();
  const scoreSuccessAlert = document.getElementById("score-success-alert");
  const scoreErrorAlert = document.getElementById("score-error-alert");
  const lotScoreResults = document.getElementById("lot-score-results");
  const fetchSnapshotsBtn = document.getElementById("fetch-snapshots-btn");
  const fetchSnapshotsSpinner = document.getElementById("fetch-snapshots-spinner");
  const fetchSnapshotsLabel = document.getElementById("fetch-snapshots-label");
  const snapshotSuccessAlert = document.getElementById("snapshot-success-alert");
  const snapshotWarningAlert = document.getElementById("snapshot-warning-alert");
  const snapshotErrorAlert = document.getElementById("snapshot-error-alert");
  const snapshotStatusSummary = document.getElementById("snapshot-status-summary");
  const snapshottedProductsCount = document.getElementById("snapshotted-products-count");
  const matchedProductsCount = document.getElementById("matched-products-count");
  const metricHelpModalElement = document.getElementById("metric-help-modal");
  const metricHelpModal = metricHelpModalElement
    ? bootstrap.Modal.getOrCreateInstance(metricHelpModalElement)
    : null;

  function openMetricHelpModal(help) {
    if (!help || !metricHelpModal) {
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

  lotScoreResults?.addEventListener("click", (event) => {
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

  function hideScoreAlerts() {
    scoreSuccessAlert?.classList.add("d-none");
    scoreErrorAlert?.classList.add("d-none");
  }

  function hideSnapshotAlerts() {
    snapshotSuccessAlert?.classList.add("d-none");
    snapshotWarningAlert?.classList.add("d-none");
    snapshotErrorAlert?.classList.add("d-none");
  }

  function showSnapshotWarning(warning) {
    if (!snapshotWarningAlert || !warning?.message) {
      return;
    }
    snapshotWarningAlert.textContent = warning.message;
    snapshotWarningAlert.classList.remove("d-none");
  }

  function updateSnapshotStatus(status) {
    if (!status) {
      return;
    }

    if (snapshotStatusSummary) {
      snapshotStatusSummary.textContent = status.summary || "";
    }
    if (fetchSnapshotsLabel) {
      fetchSnapshotsLabel.textContent = status.button_label || "Fetch eBay snapshots";
    }
    if (fetchSnapshotsBtn) {
      fetchSnapshotsBtn.dataset.refresh = status.refresh ? "true" : "false";
      fetchSnapshotsBtn.disabled = !status.enabled;
    }
    if (snapshottedProductsCount) {
      snapshottedProductsCount.textContent = String(status.snapshotted_products ?? 0);
    }
    if (matchedProductsCount) {
      matchedProductsCount.textContent = String(status.matched_products ?? 0);
    }
    if (status.warning) {
      showSnapshotWarning(status.warning);
    } else {
      snapshotWarningAlert?.classList.add("d-none");
    }
  }

  function setScoreLoading(isLoading) {
    scoreLotSpinner?.classList.toggle("d-none", !isLoading);
    if (scoreLotBtn) {
      scoreLotBtn.disabled = isLoading || scoreLotBtn.dataset.empty === "true";
    }
  }

  function setSnapshotLoading(isLoading) {
    fetchSnapshotsSpinner?.classList.toggle("d-none", !isLoading);
    if (fetchSnapshotsBtn) {
      fetchSnapshotsBtn.disabled = isLoading || fetchSnapshotsBtn.dataset.empty === "true";
    }
  }

  fetchSnapshotsBtn?.addEventListener("click", async () => {
    if (!config.fetchSnapshotsUrl) {
      return;
    }

    hideSnapshotAlerts();
    setSnapshotLoading(true);

    try {
      const response = await fetch(config.fetchSnapshotsUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrfToken(),
        },
        body: JSON.stringify({
          refresh: fetchSnapshotsBtn.dataset.refresh === "true",
        }),
      });

      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.error || response.statusText || "Snapshot request failed");
      }

      updateSnapshotStatus(data.snapshot_status);
      const message = `Fetched ${data.fetched}, skipped ${data.skipped}, failed ${data.failed}.`;
      if (snapshotSuccessAlert) {
        snapshotSuccessAlert.textContent = message;
        snapshotSuccessAlert.classList.remove("d-none");
      }
      const warning = data.warnings?.[0] || data.snapshot_status?.warning;
      if (warning) {
        showSnapshotWarning(warning);
      }
    } catch (error) {
      if (snapshotErrorAlert) {
        snapshotErrorAlert.textContent = error.message || "Snapshot fetch failed";
        snapshotErrorAlert.classList.remove("d-none");
      }
    } finally {
      setSnapshotLoading(false);
    }
  });

  scoreLotBtn?.addEventListener("click", async () => {
    if (!config.scoreUrl) {
      return;
    }

    hideScoreAlerts();
    setScoreLoading(true);

    try {
      const response = await fetch(config.scoreUrl, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRFToken": csrfToken(),
        },
        body: JSON.stringify({}),
      });

      const data = await response.json();
      if (!response.ok) {
        throw new Error(data.error || response.statusText || "Scoring request failed");
      }

      if (lotScoreResults && data.results_html) {
        lotScoreResults.innerHTML = data.results_html;
        updateLotScoreDetailsToggle();
      }

      const summary = data.lot_score_summary || {};
      let message = `Scored ${summary.scorable_items || 0} of ${summary.total_items || 0} items.`;
      if (data.skipped_items) {
        message += ` Skipped ${data.skipped_items} without snapshots.`;
      }
      if (scoreSuccessAlert) {
        scoreSuccessAlert.textContent = message;
        scoreSuccessAlert.classList.remove("d-none");
      }
      if (scoreLotLabel) {
        scoreLotLabel.textContent = "Rescore lot";
      }
      if (scoreStatusSummary && summary.scored_at_display) {
        scoreStatusSummary.textContent =
          `Last scored ${summary.scored_at_display}. Uses cached eBay snapshots.`;
      }
    } catch (error) {
      if (scoreErrorAlert) {
        scoreErrorAlert.textContent = error.message || "Scoring failed";
        scoreErrorAlert.classList.remove("d-none");
      }
    } finally {
      setScoreLoading(false);
    }
  });
})();
