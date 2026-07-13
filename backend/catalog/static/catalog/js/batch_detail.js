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
})();
