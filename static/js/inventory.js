// Inventory pages: search rows, stock-in unit hint, add / remove product lines.
(function () {
  'use strict';
  var search = document.querySelector('[data-inv-search]');
  var rows = document.querySelectorAll('[data-inv-row]');
  if (search && rows.length) {
    search.addEventListener('input', function () {
      var words = search.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
      rows.forEach(function (row) {
        var text = row.dataset.name || '';
        row.hidden = !words.every(function (w) { return text.indexOf(w) !== -1; });
      });
    });
    var form = search.closest('form');
    if (form && form.classList.contains('inv-search-form')) {
      form.addEventListener('submit', function (event) { if (rows.length) event.preventDefault(); });
    }
  }

  var item = document.querySelector('[data-stock-item]');
  if (item) {
    var unit = document.querySelector('[data-stock-unit]');
    var hint = document.querySelector('[data-stock-hint]');
    var update = function () {
      var option = item.options[item.selectedIndex];
      if (!option || !option.value) { hint.textContent = 'Choose a product to see its unit and pack size.'; return; }
      var base = option.dataset.unit, pack = option.dataset.pack, packUnit = option.dataset.packUnit;
      unit.options[0].textContent = base;
      unit.options[1].textContent = packUnit + (pack ? 's' : '');
      unit.options[1].disabled = !pack;
      if (!pack) unit.value = 'base';
      hint.textContent = pack ? '1 ' + packUnit + ' = ' + pack + ' ' + base + '.' : 'Counted in ' + base + '. No pack size set.';
    };
    item.addEventListener('change', update);
    update();
  }

  var recipe = document.querySelector('[data-recipe-rows]');
  if (recipe) {
    var template = recipe.querySelector('[data-recipe-row]:last-child');
    document.querySelector('[data-recipe-add]').addEventListener('click', function () {
      var row = template.cloneNode(true);
      row.querySelector('select').value = '';
      row.querySelector('input').value = '';
      recipe.appendChild(row);
      row.querySelector('select').focus();
    });
    recipe.addEventListener('click', function (event) {
      var button = event.target.closest('[data-recipe-remove]');
      if (!button) return;
      var row = button.closest('[data-recipe-row]');
      if (recipe.querySelectorAll('[data-recipe-row]').length > 1) {
        row.remove();
      } else {
        row.querySelector('select').value = '';
        row.querySelector('input').value = '';
      }
    });
  }
})();
