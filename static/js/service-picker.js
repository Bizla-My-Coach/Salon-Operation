// Simple visit pages: "+ Service" opens one searchable list of the catalogue.
// The chosen service becomes a chip with a hidden input inside the picker.
(function () {
  'use strict';
  var dialog = document.querySelector('[data-service-dialog]');
  var data = document.getElementById('sv-service-options');
  if (!dialog || !data) return;
  var options = JSON.parse(data.textContent);
  var search = dialog.querySelector('[data-service-search]');
  var list = dialog.querySelector('[data-service-list]');
  var count = dialog.querySelector('[data-service-count]');
  var forLabel = dialog.querySelector('[data-service-for]');
  var picker = null;

  function words(value) {
    return (value || '').toLowerCase().replace(/\s+/g, ' ').trim().split(' ').filter(Boolean);
  }
  function chosen() {
    var ids = {};
    if (picker) picker.querySelectorAll('input[type=hidden]').forEach(function (i) { ids[i.value] = true; });
    return ids;
  }
  function changed(target) { target.dispatchEvent(new Event('change', {bubbles: true})); }
  function matches() {
    var query = words(search.value);
    return options.filter(function (o) {
      var text = o.label.toLowerCase();
      return query.every(function (w) { return text.indexOf(w) !== -1; });
    });
  }
  function render() {
    var found = matches();
    var have = chosen();
    list.innerHTML = '';
    count.textContent = found.length ? found.length + ' of ' + options.length + ' services, A to Z' : 'No matching service';
    found.forEach(function (o) {
      var item = document.createElement('button');
      item.type = 'button';
      item.className = 'sv-svc-option' + (have[o.id] ? ' added' : '');
      item.setAttribute('role', 'option');
      item.setAttribute('aria-selected', have[o.id] ? 'true' : 'false');
      item.textContent = o.label;
      item.addEventListener('click', function () { add(o); });
      list.appendChild(item);
    });
  }
  function add(o) {
    if (!picker) return;
    if (!chosen()[o.id]) {
      var chip = document.createElement('span');
      chip.className = 'sv-svc-chip';
      chip.title = o.label;
      var text = document.createElement('span');
      text.textContent = o.name;
      var input = document.createElement('input');
      input.type = 'hidden'; input.name = picker.dataset.field; input.value = o.id;
      var remove = document.createElement('button');
      remove.type = 'button'; remove.setAttribute('data-service-remove', '');
      remove.setAttribute('aria-label', 'Remove ' + o.name); remove.textContent = '×';
      chip.appendChild(text); chip.appendChild(input); chip.appendChild(remove);
      picker.querySelector('[data-service-chips]').appendChild(chip);
      changed(picker);
    }
    dialog.close();
  }
  document.addEventListener('click', function (event) {
    var open = event.target.closest('[data-service-add]');
    if (open) {
      picker = open.closest('[data-service-picker]');
      forLabel.textContent = picker.dataset.for ? 'for ' + picker.dataset.for : '';
      search.value = '';
      render();
      dialog.showModal();
      search.focus();
      return;
    }
    var remove = event.target.closest('[data-service-remove]');
    if (remove) {
      var owner = remove.closest('[data-service-picker]');
      remove.closest('.sv-svc-chip').remove();
      changed(owner);
    }
  });
  dialog.querySelector('[data-service-close]').addEventListener('click', function () { dialog.close(); });
  dialog.addEventListener('click', function (event) { if (event.target === dialog) dialog.close(); });
  search.addEventListener('input', render);
  search.addEventListener('keydown', function (event) {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    var found = matches();
    if (found.length) add(found[0]);
  });
})();
