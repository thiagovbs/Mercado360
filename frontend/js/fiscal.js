/* Importação online e histórico de NFC-e. Compatível com Safari 12. */
(function (global) {
  'use strict';

  var doc = global.document;
  var Api = global.M360Api;
  var screen;

  function add(parent, tag, text) {
    var node = doc.createElement(tag);
    if (text) { node.textContent = text; }
    parent.appendChild(node);
    return node;
  }

  function button(parent, text, action, primary) {
    var node = add(parent, 'button', text);
    node.type = 'button';
    node.className = 'btn' + (primary ? ' btn--primary' : '');
    node.addEventListener('click', action);
    return node;
  }

  function money(value) {
    return 'R$ ' + String(value).replace('.', ',');
  }

  function showReceipt(container, result) {
    container.textContent = '';
    add(container, 'h2', result.receipt.store_name);
    add(container, 'p', 'NFC-e ' + result.receipt.number + ' · ' + money(result.receipt.net));
    var lines = add(container, 'ol');
    return result.items.map(function (item) {
      var quantity = item.quantity.replace(/(\.\d*?)0+$/, '$1').replace(/\.$/, '');
      var row = add(lines, 'li', item.description + ' · ' + quantity.replace('.', ',') +
        ' ' + item.unit + ' · ' + money(item.total));
      var candidates = item.generic_name ? [item.generic_name] : item.suggestions;
      if (candidates && candidates.length) {
        add(row, 'small', 'Sugestão: ' + candidates.join(', '));
      }
      if (item.reconciliation) {
        add(row, 'small', 'Conciliado com ' + item.reconciliation.generic_name);
      } else if (!result.cart) {
        add(row, 'small', 'Sem vínculo');
      }
      return row;
    });
  }

  function selectTarget(parent, labelText, options) {
    var label = add(parent, 'label', labelText);
    var select = add(label, 'select');
    add(select, 'option', 'Sem vínculo').value = '';
    options.forEach(function (item) { add(select, 'option', item.name).value = item.id; });
    return select;
  }

  function showReview(container, result) {
    var rows = showReceipt(container, result);
    var summary = add(container, 'p');
    summary.setAttribute('aria-live', 'polite');

    function updateSummary() {
      var selected = choices.map(function (choice) { return choice.cart && choice.cart.value; });
      var unmatched = result.cart.filter(function (item) { return selected.indexOf(item.id) === -1; });
      var loose = choices.filter(function (choice) {
        return !(choice.cart && choice.cart.value) && !(choice.base && choice.base.value);
      }).length;
      summary.textContent = loose + ' linhas da nota sem vínculo.' +
        (unmatched.length ? ' No carrinho, sem correspondência: ' + unmatched.map(function (item) {
          return item.name;
        }).join(', ') + '.' : '');
    }

    var choices = rows.map(function (row, index) {
      var fields = add(row, 'div');
      fields.className = 'fiscal-links';
      var cart = result.cart.length ? selectTarget(fields, 'Carrinho', result.cart) : null;
      var base = result.base_items.length ? selectTarget(fields, 'Lista Base', result.base_items) : null;
      if (!cart && !base) { return {}; }
      var remember = add(fields, 'label', 'Memorizar associação');
      var learn = doc.createElement('input');
      learn.type = 'checkbox';
      learn.disabled = true;
      remember.insertBefore(learn, remember.firstChild);

      function updateChoice() {
        learn.disabled = !(cart && cart.value) && !(base && base.value);
        if (learn.disabled) { learn.checked = false; }
        updateSummary();
      }

      if (cart) { cart.addEventListener('change', updateChoice); }
      if (base) { base.addEventListener('change', updateChoice); }
      return { line: result.items[index].line_number, cart: cart, base: base, learn: learn };
    });
    updateSummary();
    return choices;
  }

  function render(view, householdId, listId) {
    if (screen && screen.parentNode === view && screen.householdId === householdId &&
        screen.listId === listId) { return; }
    view.className = 'view view--settings';
    view.textContent = '';
    screen = add(view, 'section');
    var root = screen;
    root.className = 'fiscal';
    root.householdId = householdId;
    root.listId = listId;
    add(root, 'h1', 'Notas fiscais');
    var label = add(root, 'label', 'Texto da NFC-e');
    label.className = 'field';
    var input = add(label, 'textarea');
    input.rows = 5;
    input.maxLength = 256000;
    var controls = add(root, 'div');
    var report = add(root, 'p');
    report.setAttribute('role', 'status');
    var preview = add(root, 'section');
    var history = add(root, 'section');
    add(history, 'h2', 'Histórico');
    var records = add(history, 'ul');
    var more = button(history, 'Mais notas', function () { loadHistory(next); });
    more.hidden = true;
    var historyStatus = add(history, 'p');
    historyStatus.setAttribute('role', 'status');
    var detail = add(history, 'section');
    var next;
    var previewedText;
    var choices = [];

    function loadHistory(after) {
      historyStatus.textContent = 'Carregando histórico…';
      more.disabled = true;
      Api.listReceipts(householdId, after).then(function (page) {
        if (!after) { records.textContent = ''; }
        page.receipts.forEach(function (receipt) {
          var row = add(records, 'li');
          var show = button(row, receipt.store_name + ' · ' + money(receipt.net), function () {
            show.disabled = true;
            Api.getReceipt(householdId, receipt.id).then(function (result) {
              showReceipt(detail, result);
              show.disabled = false;
              detail.scrollIntoView();
            }, function (err) {
              historyStatus.textContent = err.message;
              show.disabled = false;
            });
          });
        });
        next = page.next;
        more.hidden = !next;
        more.disabled = false;
        historyStatus.textContent = page.receipts.length ? '' : 'Nenhuma nota importada.';
      }, function (err) {
        historyStatus.textContent = err.message;
        more.disabled = false;
      });
    }

    function busy(active) {
      input.readOnly = active;
      review.disabled = active;
      save.disabled = active || !previewedText;
    }

    var review = button(controls, 'Conferir nota', function () {
      var text = input.value;
      previewedText = null;
      preview.textContent = '';
      report.textContent = 'Conferindo nota…';
      busy(true);
      Api.previewReceipt(householdId, text, listId).then(function (result) {
        if (result.duplicate) {
          report.textContent = 'Esta nota já está no histórico.';
        } else {
          choices = showReview(preview, result);
          previewedText = text;
          report.textContent = result.items.length + ' itens para conferir.';
        }
        busy(false);
      }, function (err) {
        report.textContent = err.message;
        busy(false);
      });
    }, true);
    var save = button(controls, 'Importar nota', function () {
      if (!previewedText || previewedText !== input.value) { return; }
      var reconciliations = [];
      choices.forEach(function (choice) {
        var cart = choice.cart && choice.cart.value;
        var base = choice.base && choice.base.value;
        if (cart || base) {
          reconciliations.push({
            line_number: choice.line,
            shopping_item_id: cart || null,
            base_list_item_id: base || null,
            learn: choice.learn.checked
          });
        }
      });
      busy(true);
      report.textContent = 'Importando nota…';
      Api.importReceipt(householdId, previewedText, listId, reconciliations).then(function (result) {
        report.textContent = result.duplicate ? 'Esta nota já está no histórico.' : 'Nota importada.';
        input.value = '';
        previewedText = null;
        choices = [];
        preview.textContent = '';
        busy(false);
        loadHistory();
      }, function (err) {
        report.textContent = err.message;
        busy(false);
      });
    });
    save.disabled = true;
    input.addEventListener('input', function () {
      previewedText = null;
      save.disabled = true;
      preview.textContent = '';
    });
    loadHistory();
  }

  global.M360Fiscal = { render: render };
})(this);
