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
    var parts = String(value).split('.');
    return 'R$ ' + parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.') + ',' + (parts[1] || '00');
  }

  function reportBars(parent, title, rows, empty) {
    var section = add(parent, 'section');
    add(section, 'h3', title);
    if (!rows.length) {
      add(section, 'p', empty);
      return section;
    }
    var max = rows.reduce(function (value, row) { return Math.max(value, Number(row.amount)); }, 0);
    var list = add(section, 'ul');
    list.className = 'fiscal-bars';
    rows.forEach(function (row) {
      var line = add(list, 'li');
      var label = add(line, 'div');
      label.className = 'fiscal-bar-label';
      add(label, 'span', row.name);
      add(label, 'strong', money(row.amount));
      var track = add(line, 'div');
      track.className = 'fiscal-bar-track';
      track.setAttribute('aria-hidden', 'true');
      add(track, 'div').style.width = (max ? Math.max(0, Number(row.amount) / max * 100) : 0) + '%';
    });
    return section;
  }

  function drawPrices(parent, data) {
    var palette = ['#2774b8', '#ad3c53', '#2a8363', '#a15a13', '#7353b6', '#007b87', '#936a29', '#647239'];
    var values = [];
    data.series.forEach(function (series) {
      series.prices.forEach(function (price) { if (price !== null) { values.push(Number(price)); } });
    });
    var bottom = Math.min.apply(null, values);
    var top = Math.max.apply(null, values);
    if (bottom === top) { bottom = Math.max(0, bottom - 1); top += 1; }

    function svg(parentNode, tag, attrs) {
      var node = doc.createElementNS('http://www.w3.org/2000/svg', tag);
      Object.keys(attrs).forEach(function (key) { node.setAttribute(key, attrs[key]); });
      parentNode.appendChild(node);
      return node;
    }

    function x(index) {
      return data.months.length === 1 ? 195 : 57 + index * 277 / (data.months.length - 1);
    }

    function shortMonth(month) { return month.slice(5) + '/' + month.slice(2, 4); }

    var chart = svg(parent, 'svg', {
      viewBox: '0 0 360 178', 'class': 'fiscal-price-chart', role: 'img',
      'aria-label': 'Preço unitário médio por mês. Os valores estão na tabela abaixo.'
    });
    for (var tick = 0; tick <= 3; tick++) {
      var y = 14 + tick * 44;
      svg(chart, 'line', { x1: 57, x2: 334, y1: y, y2: y, 'class': 'fiscal-price-grid' });
      var axis = svg(chart, 'text', { x: 52, y: y + 3, 'text-anchor': 'end' });
      axis.textContent = money((top - (top - bottom) * tick / 3).toFixed(2));
    }
    data.months.forEach(function (month, index) {
      var stride = Math.ceil(data.months.length / 5);
      if (index !== data.months.length - 1 && (index % stride || data.months.length - index <= stride)) { return; }
      svg(chart, 'text', { x: x(index), y: 165, 'text-anchor': 'middle' }).textContent = shortMonth(month);
    });

    var legend = add(parent, 'ul');
    legend.className = 'fiscal-price-legend';
    var details = add(parent, 'details');
    add(details, 'summary', 'Ver valores por mês');
    data.series.forEach(function (series, index) {
      var color = palette[index % palette.length];
      var previous = null;
      var firstPrice;
      var lastPrice;
      var table = add(details, 'table');
      add(table, 'caption', series.name + ' · ' + series.unit);
      var body = add(table, 'tbody');
      series.prices.forEach(function (price, month) {
        var row = add(body, 'tr');
        add(row, 'th', shortMonth(data.months[month])).scope = 'row';
        add(row, 'td', price === null ? 'Sem compra' : money(price));
        if (price === null) {
          previous = null;
          return;
        }
        if (firstPrice === undefined) { firstPrice = Number(price); }
        lastPrice = Number(price);
        var point = [x(month), 14 + (top - lastPrice) / (top - bottom) * 132];
        if (previous) {
          svg(chart, 'line', { x1: previous[0], y1: previous[1], x2: point[0], y2: point[1],
            stroke: color, 'stroke-width': 2 });
        }
        svg(chart, 'circle', { cx: point[0], cy: point[1], r: 3, fill: color });
        previous = point;
      });
      var swatch = add(add(legend, 'li'), 'span', series.name + ' · ' + series.unit);
      swatch.style.borderColor = color;
      if (firstPrice > 0 && series.prices.filter(function (price) { return price !== null; }).length > 1) {
        var change = (lastPrice / firstPrice - 1) * 100;
        add(swatch.parentNode, 'small', (change > 0 ? '+' : '') + change.toFixed(1).replace('.', ',') + '%');
      }
    });
  }

  function pricePanel(parent, householdId) {
    var panel = add(parent, 'section');
    add(panel, 'h3', 'Variação de preço por produto');
    add(panel, 'p', 'Preço unitário médio por mês, ponderado pela quantidade comprada. Use o período acima.');
    var form = add(panel, 'form');
    var products = add(form, 'fieldset');
    products.className = 'fiscal-price-products';
    var submit = add(form, 'button', 'Comparar preços');
    submit.className = 'btn';
    submit.type = 'submit';
    var status = add(panel, 'p');
    status.setAttribute('role', 'status');
    var chart = add(panel, 'div');
    var period;
    var selected = [];
    var requestId = 0;

    function refresh(from, to) {
      period = [from, to];
      var request = ++requestId;
      submit.disabled = true;
      products.disabled = true;
      status.textContent = 'Carregando preços…';
      chart.textContent = '';
      Api.fiscalPrices(householdId, from, to, selected).then(function (data) {
        if (request !== requestId) { return; }
        products.textContent = '';
        add(products, 'legend', 'Produtos conciliados');
        data.products.forEach(function (product) {
          var label = add(products, 'label');
          var input = add(label, 'input');
          input.type = 'checkbox';
          input.value = product.id;
          input.checked = selected.indexOf(product.id) >= 0;
          add(label, 'span', product.name);
        });
        products.disabled = false;
        submit.disabled = !data.products.length;
        status.textContent = data.series.length ? '' : !data.products.length ?
          'Concilie itens nas notas para comparar seus preços.' : selected.length ?
          'Sem compras dos produtos selecionados neste período.' : 'Selecione até oito produtos para comparar.';
        if (data.series.length) { drawPrices(chart, data); }
      }, function (err) {
        if (request !== requestId) { return; }
        products.disabled = submit.disabled = false;
        status.textContent = err.message;
      });
    }

    products.addEventListener('change', function (event) {
      var checked = Array.prototype.map.call(products.querySelectorAll('input:checked'), function (input) {
        return input.value;
      });
      if (checked.length > 8) {
        event.target.checked = false;
        status.textContent = 'Selecione até oito produtos.';
        return;
      }
      selected = checked;
    });
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      refresh(period[0], period[1]);
    });
    panel.hidden = true;
    return function (from, to) {
      panel.hidden = false;
      refresh(from, to);
    };
  }

  function dashboard(parent, householdId) {
    var panel = add(parent, 'section');
    panel.className = 'fiscal-dashboard';
    add(panel, 'h2', 'Painel de gastos');
    var form = add(panel, 'form');
    form.className = 'fiscal-period';

    function monthField(text) {
      var input = add(add(form, 'label', text), 'input');
      input.type = 'month';
      input.placeholder = 'AAAA-MM';
      return input;
    }

    var from = monthField('De');
    var to = monthField('Até');
    var submit = add(form, 'button', 'Filtrar');
    submit.className = 'btn';
    submit.type = 'submit';
    var status = add(panel, 'p');
    status.setAttribute('role', 'status');
    var results = add(panel, 'div');
    var refreshPrices = pricePanel(panel, householdId);
    var requestId = 0;

    function load() {
      var current = ++requestId;
      submit.disabled = true;
      from.disabled = true;
      to.disabled = true;
      status.textContent = 'Carregando painel…';
      results.textContent = '';
      return Api.fiscalDashboard(householdId, from.value, to.value).then(function (data) {
        if (current !== requestId) { return; }
        from.value = data.from;
        to.value = data.to;
        refreshPrices(data.from, data.to);
        status.textContent = data.receipt_count ? '' : 'Nenhuma nota importada neste período.';
        submit.disabled = from.disabled = to.disabled = false;
        if (!data.receipt_count) { return; }
        var metrics = add(results, 'dl');
        metrics.className = 'fiscal-metrics';
        [
          ['Total pago', money(data.total)],
          ['Notas', String(data.receipt_count)],
          ['Média por nota', money(data.average)],
          ['Descontos nas notas', money(data.discounts)]
        ].forEach(function (metric) {
          var card = add(metrics, 'div');
          add(card, 'dt', metric[0]);
          add(card, 'dd', metric[1]);
        });
        reportBars(results, 'Gastos por mês', data.months.map(function (month) {
          return { name: month.name.slice(5) + '/' + month.name.slice(0, 4), amount: month.amount };
        }));
        reportBars(results, 'Gastos por estabelecimento', data.stores.map(function (store) {
          return { name: store.name + ' · ' + store.cnpj, amount: store.amount };
        }));
        var products = reportBars(results, 'Produtos conciliados', data.products,
          'Nenhum produto conciliado neste período.');
        add(products, 'p', 'Até 20 produtos por valor de linha. Descontos gerais entram no total da nota.');
        add(products, 'p', 'Itens sem conciliação: ' + money(data.unlinked));
      }, function (err) {
        if (current !== requestId) { return; }
        status.textContent = err.message;
        submit.disabled = from.disabled = to.disabled = false;
      });
    }

    form.addEventListener('submit', function (event) {
      event.preventDefault();
      load();
    });
    load();
    return load;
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

      var item = result.items[index];
      var candidates = item.generic_name ? [item.generic_name] : (item.suggestions || []);
      var candidate = candidates.length ? candidates[0] : null;

      function choose(select, options) {
        if (!select || !candidate) { return; }
        for (var i = 0; i < options.length; i += 1) {
          if (options[i].name === candidate) {
            select.value = options[i].id;
            return;
          }
        }
      }

      choose(base, result.base_items);
      choose(cart, result.cart);

      function updateLearn() {
        learn.disabled = !(cart && cart.value) && !(base && base.value);
        learn.checked = !learn.disabled;
      }

      function updateChoice() {
        updateLearn();
        updateSummary();
      }

      updateLearn();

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
    var reloadDashboard = dashboard(history, householdId);
    add(history, 'h3', 'Notas importadas');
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
        reloadDashboard();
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
