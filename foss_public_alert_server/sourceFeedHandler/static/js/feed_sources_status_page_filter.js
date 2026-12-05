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
  const SEARCH_STORAGE_KEY = "sourceStatusSearch";

  const table = document.getElementById("source_feed_status_table");
  if (!table || !table.tBodies.length) {
    return;
  }

  const rows = Array.from(table.tBodies[0].rows);
  const emptyState = document.getElementById("filter-empty-state");
  const visibleCount = document.getElementById("visible-source-count");
  const searchInput = document.getElementById("source-search");
  const state = { missingGeo: false, fetchStatus: false };
  const buttons = {};
  let searchTerms = [];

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

  function getStoredSearch() {
    try {
      return window.sessionStorage.getItem(SEARCH_STORAGE_KEY) || "";
    } catch (error) {
      return "";
    }
  }

  function storeSearch(value) {
    try {
      window.sessionStorage.setItem(SEARCH_STORAGE_KEY, value);
    } catch (error) {
      // Storage can be unavailable in private or restricted browsing modes.
    }
  }

  function updateSearchQuery(value) {
    searchTerms = value
      .trim()
      .toLowerCase()
      .split(/\s+/)
      .filter(Boolean);
  }

  function isFailure(row, field) {
    const cell = row.querySelector(`td[data-field="${field}"]`);
    return Boolean(cell && cell.classList.contains("status-failure"));
  }

  function matchesSearch(row) {
    if (searchTerms.length === 0) {
      return true;
    }

    const searchableText = (row.dataset.search || "").toLowerCase();
    return searchTerms.every((term) => searchableText.includes(term));
  }

  function applyFilters() {
    const activeFilters = Object.keys(state).filter((key) => state[key]);
    let visibleRows = 0;

    rows.forEach((row) => {
      const matchesFilter = activeFilters.every((key) =>
        isFailure(row, FILTERS[key].field),
      );
      const visible = matchesFilter && matchesSearch(row);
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
      const hasCriteria = activeFilters.length > 0 || searchTerms.length > 0;
      emptyState.hidden = !hasCriteria || visibleRows > 0;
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

  if (searchInput) {
    // Keep the search across the automatic page refreshes.
    searchInput.value = getStoredSearch();
    updateSearchQuery(searchInput.value);
    searchInput.addEventListener("input", () => {
      updateSearchQuery(searchInput.value);
      storeSearch(searchInput.value);
      applyFilters();
    });
  }

  applyFilters();
})();
