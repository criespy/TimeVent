/* Lightweight table header filters (no library, no CDN).
 *
 * Markup convention:
 *   <table data-table-filters id="my-table"
 *          data-no-results="No matching rows.">
 *     <thead>
 *       <tr><th>Task</th><th>Status</th>...</tr>
 *       <tr class="table-filter-row">
 *         <th><input data-filter-col="0" type="search"></th>
 *         <th><select data-filter-col="1" data-filter-match="token">
 *               <option value="">All</option>
 *               <option value="ON_PROGRESS">On Progress</option>
 *             </select></th>
 *       </tr>
 *     </thead>
 *     <tbody><tr><td>...</td>
 *       <td data-filter-value="ON_PROGRESS OVERRUN">badges...</td>
 *     </tr></tbody>
 *   </table>
 *   <span data-filter-count-for="my-table"></span>
 *
 * A control filters its column: substring match (case-insensitive)
 * against the cell's data-filter-value if present, else its text.
 * With data-filter-match="token" the control value must equal one
 * whitespace-separated token of the cell value (status/schedule
 * badges). Empty control value = no filtering. Rows carrying
 * data-filter-skip (e.g. a server-rendered "nothing yet" row) are
 * left alone and not counted.
 */
(function () {
  "use strict";

  function normalize(text) {
    return (text || "").replace(/\s+/g, " ").trim().toLowerCase();
  }

  function cellValue(row, col) {
    var cell = row.cells[col];
    if (!cell) return "";
    return cell.getAttribute("data-filter-value") || cell.textContent;
  }

  function matches(row, controls) {
    for (var i = 0; i < controls.length; i++) {
      var control = controls[i];
      var wanted = normalize(control.value);
      if (!wanted) continue;
      var value = normalize(cellValue(row, Number(control.dataset.filterCol)));
      if (control.dataset.filterMatch === "token") {
        if (value.split(" ").indexOf(wanted) === -1) return false;
      } else if (value.indexOf(wanted) === -1) {
        return false;
      }
    }
    return true;
  }

  function initTable(table) {
    var controls = Array.prototype.slice.call(
      table.querySelectorAll("[data-filter-col]")
    );
    if (!controls.length || !table.tBodies.length) return;
    var tbody = table.tBodies[0];
    var rows = Array.prototype.slice.call(tbody.rows).filter(function (row) {
      return !row.hasAttribute("data-filter-skip");
    });
    var countEl = table.id
      ? document.querySelector(
          '[data-filter-count-for="' + table.id + '"]'
        )
      : null;

    var emptyRow = document.createElement("tr");
    emptyRow.className = "table-filter-empty";
    emptyRow.style.display = "none";
    var emptyCell = document.createElement("td");
    emptyCell.className = "text-muted";
    emptyCell.colSpan =
      (table.tHead && table.tHead.rows[0]
        ? table.tHead.rows[0].cells.length
        : 1) || 1;
    emptyCell.textContent =
      table.getAttribute("data-no-results") || "No matching rows.";
    emptyRow.appendChild(emptyCell);
    tbody.appendChild(emptyRow);

    function apply() {
      var visible = 0;
      rows.forEach(function (row) {
        var show = matches(row, controls);
        row.style.display = show ? "" : "none";
        if (show) visible++;
      });
      emptyRow.style.display = visible === 0 && rows.length ? "" : "none";
      if (countEl) countEl.textContent = visible + " / " + rows.length;
    }

    controls.forEach(function (control) {
      control.addEventListener("input", apply);
      control.addEventListener("change", apply);
    });
    apply();
  }

  /* Accordion search (Projects page): one search input filters
   * [data-accordion-item] blocks by their data-search text. */
  function initAccordionSearch() {
    var input = document.querySelector("[data-accordion-search]");
    var items = Array.prototype.slice.call(
      document.querySelectorAll("[data-accordion-item]")
    );
    if (!items.length) return;
    var countEl = document.querySelector("[data-accordion-count]");
    var emptyEl = document.querySelector("[data-accordion-empty]");

    function apply() {
      var wanted = input ? normalize(input.value) : "";
      var visible = 0;
      items.forEach(function (item) {
        var show =
          !wanted ||
          normalize(item.getAttribute("data-search")).indexOf(wanted) !== -1;
        item.style.display = show ? "" : "none";
        if (show) visible++;
      });
      if (countEl) countEl.textContent = visible + " / " + items.length;
      if (emptyEl) emptyEl.style.display = visible === 0 ? "" : "none";
    }

    if (input) input.addEventListener("input", apply);
    apply();
  }

  document.addEventListener("DOMContentLoaded", function () {
    document
      .querySelectorAll("table[data-table-filters]")
      .forEach(initTable);
    initAccordionSearch();
  });
})();
