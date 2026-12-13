/**
 * Peek (Jay, 2026-12-13). Hovering anywhere in a table column, header included, turns every percentage
 * in that column into the number behind it; the column goes back to percentages as soon as the pointer
 * leaves it. A tap does the same for a few seconds (a finger has no "moving off"). Tables stay in
 * percentages; the numbers behind them are in the Excel download.
 *
 * One delegated listener serves every table in every app. A table opts in by writing data-peek on the
 * cells whose number it can show; cells without it (a total row, a trend line) are left alone.
 */
(function (root) {
  'use strict';
  var doc = root.document;
  if (!doc || !doc.addEventListener) return;
  var TOUCH_MS = 4000;
  var current = null, timer = null;          // { table, index, cells, head }

  /** The table and column index under a pointer, or null. */
  function columnOf(target) {
    var c = target && target.closest ? target.closest('td, th') : null;
    var table = c && c.closest ? c.closest('table') : null;
    return table && typeof c.cellIndex === 'number' ? { table: table, index: c.cellIndex } : null;
  }

  function peekCells(col) {
    var out = [];
    Array.prototype.forEach.call(col.table.querySelectorAll('tbody tr'), function (tr) {
      var cell = tr.cells && tr.cells[col.index];
      if (cell && cell.getAttribute('data-peek')) out.push(cell);
    });
    return out;
  }

  function hide() {
    if (!current) return;
    clearTimeout(timer);
    current.cells.forEach(function (cell) {
      cell.textContent = cell.getAttribute('data-peek-was');
      cell.removeAttribute('data-peek-was');
      cell.classList.remove('is-peek');
    });
    if (current.head) current.head.classList.remove('is-peek-col');
    current = null;
  }

  function show(col) {
    if (current && current.table === col.table && current.index === col.index) return;
    hide();
    var cells = peekCells(col);
    if (!cells.length) return;
    cells.forEach(function (cell) {
      cell.setAttribute('data-peek-was', cell.textContent);
      cell.textContent = cell.getAttribute('data-peek');
      cell.classList.add('is-peek');
    });
    var rows = col.table.tHead && col.table.tHead.rows;
    var head = rows && rows.length ? rows[rows.length - 1].cells[col.index] : null;
    if (head) head.classList.add('is-peek-col');
    current = { table: col.table, index: col.index, cells: cells, head: head };
    timer = setTimeout(hide, TOUCH_MS);
  }

  function handle(e) {
    var col = columnOf(e.target);
    if (col) show(col); else hide();
  }

  doc.addEventListener('pointerover', handle);
  doc.addEventListener('pointerdown', handle);
  doc.addEventListener('scroll', hide, true);
  if (doc.documentElement) doc.documentElement.addEventListener('mouseleave', hide);
})(typeof window !== 'undefined' ? window : globalThis);
