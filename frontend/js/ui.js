/* Mercado360 -- renderizacao e interacao.
 *
 * Sem framework: o estado e pequeno e redesenhar a lista inteira custa menos
 * do que carregar uma biblioteca no Safari 12. Tudo e montado com createElement
 * e textContent -- nomes de item vem de outras pessoas da família e nunca são
 * interpolados como HTML.
 *
 * ES5 puro.
 */
(function (global) {
  'use strict';

  var doc = global.document;
  var handlers = {};
  var currentView = 'list';
  var booting = true;
  // Anima a entrada da lista uma vez por visita à aba, não a cada redesenho.
  var animateList = true;

  /* ------------------------------------------------------------- helpers */

  function el(tag, attrs, children) {
    var node = doc.createElement(tag);
    if (attrs) {
      for (var key in attrs) {
        if (!Object.prototype.hasOwnProperty.call(attrs, key)) { continue; }
        var value = attrs[key];
        if (value === null || value === undefined || value === false) { continue; }
        if (key === 'text') {
          node.appendChild(doc.createTextNode(String(value)));
        } else if (key === 'className') {
          node.className = value;
        } else if (key === 'html') {
          node.innerHTML = value; // só com markup nosso, nunca com dado do usuário
        } else {
          node.setAttribute(key, value === true ? '' : String(value));
        }
      }
    }
    if (children) {
      for (var i = 0; i < children.length; i++) {
        if (children[i]) { node.appendChild(children[i]); }
      }
    }
    return node;
  }

  var SVG_NS = 'http://www.w3.org/2000/svg';
  var XLINK_NS = 'http://www.w3.org/1999/xlink';

  /* SVG precisa de createElementNS. Com createElement sai um elemento HTML
     chamado "svg" que ocupa espaço e nao desenha nada -- o sintoma e um
     quadradinho vazio no lugar do icone. */
  function icon(name) {
    var svg = doc.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('aria-hidden', 'true');

    var use = doc.createElementNS(SVG_NS, 'use');
    // xlink:href para o Safari 12; href para os navegadores atuais.
    use.setAttributeNS(XLINK_NS, 'xlink:href', '#' + name);
    use.setAttribute('href', '#' + name);

    svg.appendChild(use);
    return svg;
  }

  function clear(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function byId(id) {
    return doc.getElementById(id);
  }

  /* Interpreta o que a pessoa digitou no campo de adicionar.
   *
   * "2 Leite"       -> 2 un de Leite
   * "1,5 kg Banana" -> 1,5 kg de Banana
   * "Arroz"         -> 1 un de Arroz
   *
   * Só número no COMECO e interpretado como quantidade. "Arroz 5kg" continua
   * sendo o nome inteiro, porque ali o 5kg e a embalagem, não a quantidade.
   */
  var UNITS = 'kg|g|l|ml|un|und|unid|cx|pct|pc|dz|duzia|dúzia|lata|garrafa|saco';
  var ENTRY_RE = new RegExp('^(\\d+(?:[.,]\\d+)?)\\s*(' + UNITS + ')?\\s+(.+)$', 'i');

  function parseEntry(text) {
    var raw = String(text || '').replace(/^\s+|\s+$/g, '');
    if (!raw) { return null; }

    var match = ENTRY_RE.exec(raw);
    if (match && match[3]) {
      return {
        quantity: parseFloat(match[1].replace(',', '.')),
        unit: match[2] ? match[2].toLowerCase() : null,
        name: match[3].replace(/^\s+|\s+$/g, '')
      };
    }
    return { quantity: 1, unit: null, name: raw };
  }

  function formatNumber(value) {
    if (value === null || value === undefined || value === '') { return ''; }
    var num = parseFloat(value);
    if (isNaN(num)) { return ''; }
    var text = String(Math.round(num * 1000) / 1000);
    return text.replace('.', ',');
  }

  /* O crachá de quantidade só aparece quando diz alguma coisa: "1" sem unidade
   * seria ruido em toda linha da lista. */
  function formatQty(item) {
    var qty = item.quantity;
    if (qty === null || qty === undefined) { return ''; }
    var num = parseFloat(qty);
    if (isNaN(num)) { return ''; }
    if (num === 1 && !item.unit) { return ''; }
    return formatNumber(num) + (item.unit ? ' ' + item.unit : '');
  }

  /* --------------------------------------------------------------- chrome */

  function setStatus(state, text) {
    var pill = byId('status');
    if (!pill) { return; }
    pill.setAttribute('data-state', state);
    byId('status-text').textContent = text;
  }

  function setChrome(visible) {
    byId('topbar').hidden = !visible;
    byId('tabbar').hidden = !visible;
  }

  function selectTab(view) {
    currentView = view;
    var tabs = doc.querySelectorAll('.tab');
    for (var i = 0; i < tabs.length; i++) {
      tabs[i].setAttribute('aria-selected', tabs[i].getAttribute('data-view') === view ? 'true' : 'false');
    }
  }

  /* ----------------------------------------------------------------- toast */

  var toastTimer = null;

  function toast(message, isError) {
    var root = byId('toast-root');
    clear(root);
    var node = el('div', { className: 'toast' + (isError ? ' toast--error' : ''), text: message });
    root.appendChild(node);
    if (toastTimer) { global.clearTimeout(toastTimer); }
    toastTimer = global.setTimeout(function () {
      clear(root);
    }, isError ? 5200 : 2600);
  }

  /* ----------------------------------------------------------------- folha */

  function openSheet(title, bodyNodes, onOpen) {
    var root = byId('sheet-root');
    clear(root);

    var sheet = el('div', { className: 'sheet', role: 'dialog', 'aria-modal': 'true', 'aria-label': title }, [
      el('div', { className: 'sheet-grip' }),
      el('h2', { text: title })
    ]);
    for (var i = 0; i < bodyNodes.length; i++) {
      sheet.appendChild(bodyNodes[i]);
    }

    var backdrop = el('div', { className: 'sheet-backdrop' }, [sheet]);
    backdrop.addEventListener('click', function (event) {
      if (event.target === backdrop) { closeSheet(); }
    }, false);

    root.appendChild(backdrop);
    if (onOpen) { onOpen(sheet); }
  }

  function closeSheet() {
    clear(byId('sheet-root'));
  }

  /* ------------------------------------------------------------ tela login */

  var authMode = 'login';

  function renderAuth(options) {
    options = options || {};
    setChrome(false);
    var view = byId('view');
    view.className = 'view';
    clear(view);

    var wrap = el('div', { className: 'auth' });

    wrap.appendChild(el('p', { className: 'auth-brand', html: 'Mercado<span>360</span>' }));
    wrap.appendChild(el('p', {
      className: 'auth-tagline',
      text: 'A lista da família, no bolso de todo mundo — com ou sem internet.'
    }));

    var tabLogin = el('button', { type: 'button', text: 'Entrar', 'aria-selected': authMode === 'login' ? 'true' : 'false' });
    var tabRegister = el('button', { type: 'button', text: 'Criar conta', 'aria-selected': authMode === 'register' ? 'true' : 'false' });
    tabLogin.addEventListener('click', function () { authMode = 'login'; renderAuth(); }, false);
    tabRegister.addEventListener('click', function () { authMode = 'register'; renderAuth(); }, false);
    wrap.appendChild(el('div', { className: 'switcher' }, [tabLogin, tabRegister]));

    if (options.error) {
      wrap.appendChild(el('div', { className: 'banner banner--danger' }, [
        el('strong', { text: 'Não deu certo' }),
        el('span', { text: options.error })
      ]));
    }

    var form = el('form', { novalidate: true });

    if (authMode === 'register') {
      form.appendChild(field('Seu nome', 'auth-name', { type: 'text', autocomplete: 'name', required: true }));
    }
    form.appendChild(field('E-mail', 'auth-email', {
      type: 'email', autocomplete: 'email', autocapitalize: 'off', autocorrect: 'off', required: true
    }));
    form.appendChild(field('Senha', 'auth-password', {
      type: 'password',
      autocomplete: authMode === 'register' ? 'new-password' : 'current-password',
      required: true
    }, authMode === 'register' ? 'Pelo menos 8 caracteres.' : null));

    if (authMode === 'register') {
      form.appendChild(field('Código de convite', 'auth-invite', {
        type: 'text', autocapitalize: 'characters', autocorrect: 'off', maxlength: '12'
      }, 'Deixe em branco para criar uma família nova. Quem já tem conta passa o código em Ajustes.'));
    }

    var submit = el('button', {
      type: 'submit',
      className: 'btn btn--primary',
      text: authMode === 'register' ? 'Criar conta' : 'Entrar'
    });
    form.appendChild(submit);

    form.addEventListener('submit', function (event) {
      event.preventDefault();
      submit.disabled = true;
      submit.textContent = 'Aguarde...';

      var payload = {
        email: byId('auth-email').value,
        password: byId('auth-password').value
      };
      if (authMode === 'register') {
        payload.display_name = byId('auth-name').value;
        payload.invite_code = byId('auth-invite').value;
      }
      handlers.submitAuth(authMode, payload);
    }, false);

    wrap.appendChild(form);
    wrap.appendChild(el('p', {
      className: 'note',
      text: 'Depois de entrar, adicione o Mercado360 à tela de início: no iPhone ou iPod, botão Compartilhar e “Adicionar à Tela de Início”.'
    }));

    view.appendChild(wrap);
  }

  function field(label, id, attrs, help) {
    attrs = attrs || {};
    attrs.id = id;
    attrs.name = id;
    var children = [el('label', { 'for': id, text: label }), el('input', attrs)];
    if (help) {
      children.push(el('span', { className: 'help', text: help }));
    }
    return el('div', { className: 'field' }, children);
  }

  /* ------------------------------------------------------------- tela lista */

  function renderList(state) {
    setChrome(true);
    selectTab('list');

    var view = byId('view');
    view.className = 'view view--list';
    clear(view);

    if (booting) {
      view.appendChild(skeleton());
      ensureComposer();
      return;
    }

    var groups = global.M360Store.visibleItems();
    var saveError = global.M360Store.saveError();

    if (saveError) {
      view.appendChild(el('div', { className: 'banner banner--danger' }, [
        el('strong', { text: 'Não consegui gravar no aparelho' }),
        el('span', { text: 'As alterações estão na memória, mas podem se perder se a aplicação fechar. Veja Ajustes.' })
      ]));
    }

    // Aviso de pendência: vale para aparelho sem rede E para servidor fora do
    // ar (o EliteDesk desliga por rotina). Nos dois casos a pessoa precisa
    // saber que o que ela fez ainda não chegou nos outros aparelhos.
    var pending = global.M360Store.pendingCount();
    var syncState = global.M360Sync.getStatus().status;
    var naoSubiu = syncState === 'offline' || syncState === 'unreachable' || syncState === 'error';
    if (pending > 0 && naoSubiu) {
      view.appendChild(el('div', { className: 'banner' }, [
        el('strong', { text: pending === 1 ? '1 alteração esperando' : pending + ' alterações esperando' }),
        el('span', { text: 'Estão salvas aqui e sobem assim que a conexão voltar.' })
      ]));
    }

    view.appendChild(el('div', { className: 'tally' }, [
      el('span', { className: 'tally-big', text: String(groups.open.length) }),
      el('span', { className: 'tally-label', text: groups.open.length === 1 ? 'item a comprar' : 'itens a comprar' })
    ]));

    if (!groups.open.length && !groups.done.length) {
      view.appendChild(el('div', { className: 'empty' }, [
        el('strong', { text: 'Lista vazia' }),
        el('p', { text: 'Escreva o que falta no campo ali embaixo. Funciona sem internet.' })
      ]));
    }

    if (groups.open.length) {
      view.appendChild(el('div', { className: 'section-head' }, [el('h2', { text: 'A comprar' })]));
      view.appendChild(itemList(groups.open));
    }

    if (groups.done.length) {
      var clearBtn = el('button', { type: 'button', className: 'link-btn', text: 'Limpar' });
      clearBtn.addEventListener('click', function () { handlers.clearChecked(); }, false);

      view.appendChild(el('div', { className: 'section-head' }, [
        el('h2', { text: 'No carrinho (' + groups.done.length + ')' }),
        clearBtn
      ]));
      view.appendChild(itemList(groups.done));
    }

    ensureComposer();
    animateList = false;
  }

  function skeleton() {
    var list = el('ul', { className: 'items', 'aria-busy': 'true', 'aria-label': 'Carregando a lista' });
    for (var i = 0; i < 4; i++) {
      list.appendChild(el('li', { className: 'skeleton-row' }));
    }
    return list;
  }

  function itemList(items) {
    var list = el('ul', { className: 'items' + (animateList ? ' items--enter' : '') });
    for (var i = 0; i < items.length; i++) {
      list.appendChild(itemRow(items[i]));
    }
    return list;
  }

  function itemRow(item) {
    var row = el('li', { className: 'item' + (item.checked ? ' is-checked' : '') });

    var check = el('button', {
      type: 'button',
      className: 'item-check',
      'aria-pressed': item.checked ? 'true' : 'false',
      'aria-label': (item.checked ? 'Desmarcar ' : 'Marcar ') + (item.name || 'item')
    }, [el('span', { className: 'box' }, [icon('i-check')])]);
    check.addEventListener('click', function () { handlers.toggleItem(item.id); }, false);

    var body = el('button', { type: 'button', className: 'item-body', 'aria-label': 'Editar ' + (item.name || 'item') }, [
      el('span', { className: 'item-name', text: item.name || '(sem nome)' })
    ]);
    if (item.note) {
      body.appendChild(el('span', { className: 'item-note', text: item.note }));
    }
    body.addEventListener('click', function () { openItemSheet(item); }, false);

    row.appendChild(check);
    row.appendChild(body);

    var qty = formatQty(item);
    if (qty) {
      row.appendChild(el('span', { className: 'qty', text: qty }));
    }
    return row;
  }

  /* O compositor fica fora do #view: assim o campo não perde o foco nem o
   * texto digitado quando a lista e redesenhada por uma sincronização. */
  function ensureComposer() {
    if (byId('composer')) { return; }

    var input = el('input', {
      id: 'composer-input',
      type: 'text',
      placeholder: 'O que falta? Ex.: 2 Leite',
      autocomplete: 'off',
      autocorrect: 'off',
      autocapitalize: 'sentences',
      'aria-label': 'Adicionar item à lista'
    });
    var button = el('button', { type: 'submit', text: 'Add' });

    var form = el('form', { className: 'composer-inner' }, [input, button]);
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      var parsed = parseEntry(input.value);
      if (!parsed) { return; }
      handlers.addItem(parsed);
      input.value = '';
      // No iPod, manter o foco deixa a pessoa despejar a lista inteira seguido.
      input.focus();
    }, false);

    var composer = el('div', { className: 'composer', id: 'composer' }, [
      form,
      el('p', { className: 'composer-hint', text: 'Comece pelo número para dizer a quantidade: “3 Iogurte”, “1,5 kg Banana”.' })
    ]);

    byId('app').appendChild(composer);
  }

  function removeComposer() {
    var composer = byId('composer');
    if (composer && composer.parentNode) {
      composer.parentNode.removeChild(composer);
    }
  }

  /* ------------------------------------------------------------ folha item */

  function openItemSheet(item) {
    var nameField = field('Item', 'edit-name', { type: 'text', value: item.name || '' });
    var qtyField = field('Quantidade', 'edit-qty', {
      type: 'text', inputmode: 'decimal', value: formatNumber(item.quantity)
    });
    var unitField = field('Unidade', 'edit-unit', {
      type: 'text', value: item.unit || '', placeholder: 'kg, l, cx...', autocapitalize: 'off'
    });
    var noteField = field('Observação', 'edit-note', {
      type: 'text', value: item.note || '', placeholder: 'marca, tamanho, quem pediu...'
    });

    var save = el('button', { type: 'submit', className: 'btn btn--primary', text: 'Salvar' });
    var remove = el('button', { type: 'button', className: 'btn btn--danger', text: 'Remover da lista' });
    var cancel = el('button', { type: 'button', className: 'btn', text: 'Cancelar' });

    remove.addEventListener('click', function () {
      handlers.removeItem(item.id);
      closeSheet();
    }, false);
    cancel.addEventListener('click', closeSheet, false);

    var form = el('form', { novalidate: true }, [
      nameField,
      el('div', { className: 'sheet-row' }, [qtyField, unitField]),
      noteField,
      save,
      remove,
      cancel
    ]);

    form.addEventListener('submit', function (event) {
      event.preventDefault();
      handlers.updateItem(item.id, {
        name: byId('edit-name').value,
        quantity: byId('edit-qty').value,
        unit: byId('edit-unit').value,
        note: byId('edit-note').value
      });
      closeSheet();
    }, false);

    openSheet('Editar item', [
      form,
      el('p', { className: 'note', text: 'Remover vale para a família toda e não pode ser desfeito — quem estiver offline vai ver o item sumir ao sincronizar.' })
    ], function (sheet) {
      var input = sheet.querySelector('#edit-name');
      if (input) { input.focus(); }
    });
  }

  /* ----------------------------------------------------------- tela ajustes */

  var baseScreen = null;

  function renderBase() {
    setChrome(true);
    selectTab('base');
    removeComposer();
    var view = byId('view');
    var store = global.M360Store;
    var household = store.getState().household_id;
    if (!baseScreen || baseScreen.root.parentNode !== view || baseScreen.household !== household) {
      clear(view);
      view.className = 'view view--settings';
      baseScreen = makeBaseScreen(store, household);
      view.appendChild(baseScreen.root);
    }
    baseScreen.refresh();
  }

  function makeBaseScreen(store, household) {
    var selected = Object.create(null);
    var search = el('input', { id: 'base-search', type: 'search', autocomplete: 'off' });
    var add = el('button', { type: 'button', className: 'btn', text: 'Novo produto' });
    var paste = el('button', { type: 'button', className: 'btn', text: 'Importar texto' });
    var send = el('button', { type: 'button', className: 'btn btn--primary' });
    var sendBottom = el('button', { type: 'button', className: 'btn btn--primary' });
    var rows = el('ul', { className: 'base-rows' });
    var empty = el('p', { className: 'note' });
    var error = el('p', { className: 'note', role: 'status' });
    var root = el('section', { className: 'card base-card' }, [
      el('h2', { text: 'Lista Base' }),
      el('div', { className: 'field' }, [
        el('label', { 'for': 'base-search', text: 'Buscar produto' }), search
      ]),
      el('div', { className: 'base-actions' }, [add, paste]),
      send, error, empty, rows, sendBottom
    ]);

    function updateButton() {
      var count = Object.keys(selected).length;
      send.disabled = !count || !store.getState().list_id;
      send.textContent = count ? 'Adicionar à lista atual (' + count + ')' : 'Adicionar à lista atual';
      sendBottom.disabled = send.disabled;
      sendBottom.textContent = send.textContent;
    }

    function redraw(items, names) {
      var query = store.nameKey(search.value);
      var shown = 0;
      clear(rows);
      items.forEach(function (item) {
        var key = store.nameKey(item.name);
        if (key.indexOf(query) === -1) { return; }
        shown += 1;
        var check = el('input', { type: 'checkbox' });
        check.disabled = !!names[key];
        check.checked = !!selected[item.id];
        check.addEventListener('change', function () {
          if (check.checked) {
            selected[item.id] = true;
          } else {
            delete selected[item.id];
          }
          updateButton();
        }, false);

        var edit = el('button', {
          type: 'button', className: 'btn', text: 'Editar',
          'aria-label': 'Editar ' + item.name
        });
        edit.addEventListener('click', function () { openBaseForm(store, item, false); }, false);
        rows.appendChild(el('li', {}, [
          el('label', { className: 'base-choice' }, [
            check, el('span', { text: item.name + (check.disabled ? ' (na lista atual)' : '') })
          ]),
          edit
        ]));
      });
      empty.hidden = !!shown;
      empty.textContent = query ? 'Nenhum produto encontrado.' : 'A Lista Base está vazia.';
    }

    function refresh() {
      var items = store.visibleBaseItems();
      var names = store.shoppingNames();
      var available = Object.create(null);
      items.forEach(function (item) {
        if (!names[store.nameKey(item.name)]) { available[item.id] = true; }
      });
      Object.keys(selected).forEach(function (id) {
        if (!available[id]) { delete selected[id]; }
      });
      error.textContent = store.saveError() ? 'O aparelho não conseguiu gravar as alterações.' : '';
      redraw(items, names);
      updateButton();
    }

    search.addEventListener('input', refresh, false);
    add.addEventListener('click', function () { openBaseForm(store, null, false); }, false);
    paste.addEventListener('click', function () { openBaseForm(store, null, true); }, false);
    function sendSelection() {
      var count = store.addBaseSelection(selected);
      selected = Object.create(null);
      updateButton();
      if (count) {
        global.M360Sync.nudge();
        handlers.showView('list');
        toast(count === 1 ? '1 produto adicionado' : count + ' produtos adicionados');
      }
    }
    send.addEventListener('click', sendSelection, false);
    sendBottom.addEventListener('click', sendSelection, false);

    return { root: root, household: household, refresh: refresh };
  }

  function openBaseForm(store, item, importing) {
    var input = importing
      ? el('textarea', { id: 'base-name', rows: 7, required: true })
      : el('input', { id: 'base-name', type: 'text', value: item ? item.name : '', required: true });
    var error = el('p', { className: 'note', role: 'alert' });
    var cancel = el('button', { type: 'button', className: 'btn', text: 'Cancelar' });
    var save = el('button', {
      type: 'submit', className: 'btn btn--primary', text: importing ? 'Importar' : 'Salvar'
    });
    var actions = el('div', { className: 'base-actions' }, [save, cancel]);
    var household = store.getState().household_id;

    function edited(value) {
      if (store.getState().household_id !== household) { closeSheet(); return; }
      var problem = store.editBase(item.id, value);
      if (problem) { error.textContent = problem; return; }
      global.M360Sync.nudge();
      closeSheet();
    }

    if (item) {
      var remove = el('button', { type: 'button', className: 'btn btn--danger', text: 'Remover' });
      remove.addEventListener('click', function () {
        if (global.confirm('Remover “' + item.name + '” da Lista Base?')) { edited(null); }
      }, false);
      actions.appendChild(remove);
    }

    var form = el('form', {}, [
      el('div', { className: 'field' }, [
        el('label', { 'for': 'base-name', text: importing ? 'Cole um produto por linha' : 'Nome do produto' }),
        input
      ]),
      error, actions
    ]);
    cancel.addEventListener('click', closeSheet, false);
    form.addEventListener('submit', function (event) {
      event.preventDefault();
      if (store.getState().household_id !== household) { closeSheet(); return; }
      if (item) { edited(input.value); return; }
      var result = store.importBase(input.value);
      if (!importing && !result.added) {
        error.textContent = result.duplicate
          ? 'Este produto já está na Lista Base.'
          : 'Digite um nome de até 200 caracteres.';
        return;
      }
      if (result.added) { global.M360Sync.nudge(); }
      if (importing) {
        toast('Adicionados: ' + result.added + ' · Repetidos: ' + result.duplicate +
          ' · Inválidos: ' + result.invalid, !!result.invalid);
      }
      closeSheet();
    }, false);

    openSheet(importing ? 'Importar Lembretes' : item ? 'Editar produto' : 'Novo produto', [form]);
  }

  function renderSettings(context) {
    setChrome(true);
    selectTab('settings');
    removeComposer();

    var view = byId('view');
    view.className = 'view view--settings';
    clear(view);

    var session = context.session || {};
    var household = context.household || {};
    var state = global.M360Store.getState();
    var status = global.M360Sync.getStatus();

    /* --- conta --- */
    view.appendChild(el('div', { className: 'card' }, [
      el('h2', { text: 'Conta' }),
      dl([
        ['Nome', (session.user && session.user.display_name) || '-'],
        ['E-mail', (session.user && session.user.email) || '-']
      ])
    ]));

    /* --- família --- */
    var inviteCard = el('div', { className: 'card' }, [
      el('h2', { text: 'Família' }),
      dl([['Grupo', household.name || '-']]),
      el('p', { className: 'note', text: 'Quem entrar com este código passa a ver e editar a mesma lista:' }),
      el('div', { className: 'code', text: household.invite_code || '------' })
    ]);

    if (household.role === 'owner') {
      var rotate = el('button', { type: 'button', className: 'btn', text: 'Gerar código novo' });
      rotate.addEventListener('click', function () {
        if (global.confirm('Gerar um código novo? O atual deixa de funcionar.')) {
          handlers.rotateInvite();
        }
      }, false);
      inviteCard.appendChild(rotate);
    }

    var join = el('button', { type: 'button', className: 'btn', text: 'Entrar em outra família' });
    join.addEventListener('click', function () {
      var code = global.prompt('Código de convite:');
      if (code) { handlers.joinHousehold(code); }
    }, false);
    inviteCard.appendChild(join);
    view.appendChild(inviteCard);

    /* --- sincronização --- */
    var syncNow = el('button', { type: 'button', className: 'btn btn--primary', text: 'Sincronizar agora' });
    syncNow.addEventListener('click', function () { handlers.syncNow(); }, false);

    view.appendChild(el('div', { className: 'card' }, [
      el('h2', { text: 'Sincronização' }),
      dl([
        ['Estado', statusLabel(status.status)],
        ['Pendentes', String(status.pending)],
        ['Última vez', formatWhen(state.last_sync_at)],
        ['Cursor', String(state.cursor)]
      ]),
      syncNow
    ]));

    /* --- aparelho --- */
    var persistence = context.persistence || {};
    var persistText;
    if (!persistence.supported) {
      persistText = 'Não informado por este navegador';
    } else {
      persistText = persistence.persisted ? 'Protegido contra limpeza automática' : 'Pode ser limpo pelo sistema';
    }

    view.appendChild(el('div', { className: 'card' }, [
      el('h2', { text: 'Este aparelho' }),
      dl([
        ['Identificador', global.M360Store.deviceId()],
        ['Guardando em', global.M360Storage.driverName()],
        ['Persistência', persistText],
        ['Relógio', describeSkew()]
      ]),
      el('p', {
        className: 'note',
        text: 'Os dados ficam no próprio aparelho para a lista abrir sem internet. O sistema pode apagar esse armazenamento sem avisar -- o que já foi sincronizado continua no servidor, o que estiver pendente se perde. Não da para prometer mais do que isso.'
      })
    ]));

    /* --- aparência --- */
    var themeSelect = el('select', { id: 'theme-select' });
    var options = [['auto', 'Seguir o sistema'], ['light', 'Claro'], ['dark', 'Escuro']];
    for (var i = 0; i < options.length; i++) {
      var option = el('option', { value: options[i][0], text: options[i][1] });
      if (options[i][0] === context.theme) { option.setAttribute('selected', 'selected'); }
      themeSelect.appendChild(option);
    }
    themeSelect.addEventListener('change', function () { handlers.setTheme(themeSelect.value); }, false);

    view.appendChild(el('div', { className: 'card' }, [
      el('h2', { text: 'Aparência' }),
      el('div', { className: 'field' }, [el('label', { 'for': 'theme-select', text: 'Tema' }), themeSelect])
    ]));

    /* --- sair --- */
    var logout = el('button', { type: 'button', className: 'btn btn--danger', text: 'Sair desta conta' });
    logout.addEventListener('click', function () {
      var pendentes = global.M360Store.pendingCount();
      var message = pendentes > 0
        ? 'Há ' + pendentes + ' alteração(oes) ainda não sincronizada(s). Sair agora descarta essas alterações. Continuar?'
        : 'Sair e apagar a cópia local da lista deste aparelho?';
      if (global.confirm(message)) { handlers.logout(); }
    }, false);

    view.appendChild(el('div', { className: 'card' }, [
      el('h2', { text: 'Sessão' }),
      logout
    ]));

    view.appendChild(el('p', { className: 'note', text: 'Mercado360 — fases 1 e 2. Escanear nota, histórico e painel de gastos entram nas próximas fases.' }));
  }

  function dl(pairs) {
    var list = el('dl', { style: 'margin:0' });
    for (var i = 0; i < pairs.length; i++) {
      list.appendChild(el('div', { className: 'row' }, [
        el('dt', { text: pairs[i][0] }),
        el('dd', { text: pairs[i][1] })
      ]));
    }
    return list;
  }

  function statusLabel(status) {
    var labels = {
      idle: 'Parado',
      syncing: 'Sincronizando',
      synced: 'Em dia',
      offline: 'Sem conexão',
      unreachable: 'Servidor fora do ar',
      error: 'Falhou',
      unauthorized: 'Sessão expirada'
    };
    return labels[status] || status;
  }

  function describeSkew() {
    var skew = global.M360Merge.getClockSkew();
    if (!skew) { return 'Igual ao do servidor'; }
    var seconds = Math.round(Math.abs(skew) / 1000);
    return (skew > 0 ? 'Atrasado ' : 'Adiantado ') + seconds + 's (corrigido)';
  }

  function formatWhen(iso) {
    if (!iso) { return 'Nunca'; }
    var date = new Date(iso);
    if (isNaN(date.getTime())) { return 'Nunca'; }
    var hh = ('0' + date.getHours()).slice(-2);
    var mm = ('0' + date.getMinutes()).slice(-2);
    var today = new Date();
    var sameDay = date.getFullYear() === today.getFullYear() &&
      date.getMonth() === today.getMonth() &&
      date.getDate() === today.getDate();
    if (sameDay) { return 'Hoje às ' + hh + ':' + mm; }
    var dd = ('0' + date.getDate()).slice(-2);
    var mo = ('0' + (date.getMonth() + 1)).slice(-2);
    return dd + '/' + mo + ' às ' + hh + ':' + mm;
  }

  /* ------------------------------------------------------------------ init */

  function init(appHandlers) {
    handlers = appHandlers;

    var tabs = doc.querySelectorAll('.tab');
    for (var i = 0; i < tabs.length; i++) {
      (function (tab) {
        tab.addEventListener('click', function () {
          handlers.showView(tab.getAttribute('data-view'));
        }, false);
      })(tabs[i]);
    }

    byId('status').addEventListener('click', function () { handlers.syncNow(); }, false);
    byId('theme-toggle').addEventListener('click', function () { handlers.toggleTheme(); }, false);
  }

  function setBooting(value) {
    booting = value;
  }

  /* Chamado ao voltar para a aba Lista: vale a pena animar de novo. */
  function armListAnimation() {
    animateList = true;
  }

  function updateThemeIcon(effective) {
    var use = byId('theme-toggle').querySelector('use');
    var id = effective === 'dark' ? '#i-sun' : '#i-moon';
    use.setAttribute('href', id);
    use.setAttributeNS('http://www.w3.org/1999/xlink', 'xlink:href', id);
  }

  global.M360UI = {
    init: init,
    setBooting: setBooting,
    armListAnimation: armListAnimation,
    renderAuth: renderAuth,
    renderList: renderList,
    renderBase: renderBase,
    renderSettings: renderSettings,
    removeComposer: removeComposer,
    setStatus: setStatus,
    setChrome: setChrome,
    selectTab: selectTab,
    updateThemeIcon: updateThemeIcon,
    toast: toast,
    closeSheet: closeSheet,
    parseEntry: parseEntry,
    formatQty: formatQty,
    statusLabel: statusLabel
  };
})(this);
