// SPDX-FileCopyrightText: Nucleus <nucleus-ffm@posteo.de>
// SPDX-License-Identifier: AGPL-3.0-or-later

(() => {
  "use strict";

  const FILTERS = {
    missingGeo: {
      field: "missing-geo",
      cookie: "filterMissingGeoOn",
      buttonId: "filterMissingGeoButtonId",
    },
    fetchStatus: {
      field: "fetch-status",
      cookie: "filterFetchStatusOn",
      buttonId: "filterFetchStatusButtonId",
    },
  };

  const table = document.getElementById("source_feed_status_table");
  if (!table || !table.tBodies.length) {
    return;
  }

  const rows = Array.from(table.tBodies[0].rows);
  const emptyState = document.getElementById("filter-empty-state");
  const visibleCount = document.getElementById("visible-source-count");
  const state = { missingGeo: false, fetchStatus: false };
  const buttons = {};

  Object.entries(FILTERS).forEach(([key, config]) => {
    buttons[key] = document.getElementById(config.buttonId);
  });

  function getCookie(name) {
    const entry = document.cookie
      .split("; ")
      .find((cookie) => cookie.startsWith(`${name}=`));
    return entry ? decodeURIComponent(entry.slice(name.length + 1)) : null;
  }

  function setCookie(name, value) {
    const secure = window.location.protocol === "https:" ? "; Secure" : "";
    document.cookie = `${name}=${encodeURIComponent(value)}; Path=/; SameSite=Lax${secure}`;
  }

  function persistState() {
    Object.entries(FILTERS).forEach(([key, config]) => {
      setCookie(config.cookie, String(state[key]));
    });
  }

  function isFailure(row, field) {
    const cell = row.querySelector(`td[data-field="${field}"]`);
    return Boolean(cell && cell.classList.contains("status-failure"));
  }

  function applyFilters() {
    const activeFilters = Object.keys(state).filter((key) => state[key]);
    let visibleRows = 0;

    rows.forEach((row) => {
      const visible = activeFilters.every((key) => isFailure(row, FILTERS[key].field));
      row.hidden = !visible;
      if (visible) {
        visibleRows += 1;
      }
    });

    Object.entries(FILTERS).forEach(([key, config]) => {
      const button = buttons[key];
      if (!button) {
        return;
      }
      const active = state[key];
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });

    if (visibleCount) {
      visibleCount.textContent = String(visibleRows);
    }

    if (emptyState) {
      emptyState.hidden = activeFilters.length === 0 || visibleRows > 0;
    }
  }

  function toggleFilter(key) {
    const nextValue = !state[key];

    Object.keys(state).forEach((otherKey) => {
      state[otherKey] = false;
    });
    state[key] = nextValue;

    persistState();
    applyFilters();
  }

  Object.entries(FILTERS).forEach(([key, config]) => {
    const button = buttons[key];
    if (!button) {
      return;
    }

    // Restore the filter state from the previous visit.
    state[key] = getCookie(config.cookie) === "true";
    button.addEventListener("click", () => toggleFilter(key));
  });

  // Only one filter can be active at a time.
  if (state.missingGeo && state.fetchStatus) {
    state.fetchStatus = false;
  }

  applyFilters();
})();
