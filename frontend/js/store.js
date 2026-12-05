/* Mercado360 -- estado local, fila de operações e persistência.
 *
 * Regra central: TODA alteração e aplicada localmente e enfileirada no mesmo
 * passo, e só depois persistida num único snapshot. A tela nunca espera a rede.
 * A operação só sai da fila quando o servidor confirma o op_id dela.
 *
 * ES5 puro.
 */
(function (global) {
  'use strict';

  var Merge = global.M360Merge;
  var Storage = global.M360Storage;

  var SESSION_KEY = 'm360:session';
  var DEVICE_KEY = 'm360:device';

  var state = emptyState();
  var listeners = [];
  var savePending = null;
  var saveError = null;

  function emptyState() {
    return {
      version: 1,
      household_id: null,
      list_id: null,
      cursor: 0,
      items: {},
      base_items: {},
      ops: [],
      last_sync_at: null
    };
  }

  /* ------------------------------------------------------------- identidade */

  function uuid() {
    // RFC 4122 v4. crypto.getRandomValues existe no Safari 12; o fallback cobre
    // qualquer ambiente em que não exista.
    var bytes = new Array(16);
    var i;
    if (global.crypto && global.crypto.getRandomValues) {
      var buffer = new Uint8Array(16);
      global.crypto.getRandomValues(buffer);
      for (i = 0; i < 16; i++) {
        bytes[i] = buffer[i];
      }
    } else {
      for (i = 0; i < 16; i++) {
        bytes[i] = Math.floor(Math.random() * 256);
      }
    }
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;

    var hex = [];
    for (i = 0; i < 16; i++) {
      hex.push((bytes[i] + 0x100).toString(16).slice(1));
    }
    return (
      hex.slice(0, 4).join('') + '-' +
      hex.slice(4, 6).join('') + '-' +
      hex.slice(6, 8).join('') + '-' +
      hex.slice(8, 10).join('') + '-' +
      hex.slice(10, 16).join('')
    );
  }

  function deviceId() {
    var value = null;
    try {
      value = global.localStorage.getItem(DEVICE_KEY);
    } catch (err) {
      value = null;
    }
    if (!value) {
      // Prefixo legivel: ajuda a identificar o aparelho no log do servidor e no
      // desempate de relógios idênticos.
      value = devicePrefix() + '-' + uuid().slice(0, 8);
      try {
        global.localStorage.setItem(DEVICE_KEY, value);
      } catch (err) {
        /* modo privado: o id dura só esta sessão */
      }
    }
    return value;
  }

  function devicePrefix() {
    var ua = (global.navigator && navigator.userAgent) || '';
    if (/iPod/i.test(ua)) { return 'ipod'; }
    if (/iPhone/i.test(ua)) { return 'iphone'; }
    if (/iPad/i.test(ua)) { return 'ipad'; }
    if (/Android/i.test(ua)) { return 'android'; }
    return 'web';
  }

  /* --------------------------------------------------------------- sessão */

  function loadSession() {
    try {
      var raw = global.localStorage.getItem(SESSION_KEY);
      return raw ? JSON.parse(raw) : null;
    } catch (err) {
      return null;
    }
  }

  function saveSession(session) {
    try {
      global.localStorage.setItem(SESSION_KEY, JSON.stringify(session));
    } catch (err) {
      /* sem persistência de sessão: o usuário tera que entrar de novo */
    }
  }

  function clearSession() {
    try {
      global.localStorage.removeItem(SESSION_KEY);
    } catch (err) {
      /* nada a fazer */
    }
  }

  /* ----------------------------------------------------------- persistência */

  function persist() {
    savePending = Storage.saveSnapshot(state)
      .then(function () {
        saveError = null;
      })
      ['catch'](function (err) {
        saveError = err;
        notify();
        return null;
      });
    return savePending;
  }

  function load() {
    return Storage.loadSnapshot().then(function (snapshot) {
      if (snapshot && snapshot.version === 1) {
        state = snapshot;
        state.items = state.items || {};
        state.ops = state.ops || [];
        if (!state.base_items) {
          // Um cliente anterior podia avançar o cursor sem guardar a Lista Base.
          state.base_items = {};
          state.cursor = 0;
        }
      }
      return state;
    });
  }

  /* -------------------------------------------------------------- listeners */

  function subscribe(fn) {
    listeners.push(fn);
    return function () {
      for (var i = 0; i < listeners.length; i++) {
        if (listeners[i] === fn) {
          listeners.splice(i, 1);
          return;
        }
      }
    };
  }

  function notify() {
    for (var i = 0; i < listeners.length; i++) {
      try {
        listeners[i](state);
      } catch (err) {
        if (global.console) { console.error('[m360] listener falhou', err); }
      }
    }
  }

  /* -------------------------------------------------------------- operações */

  function enqueue(op) {
    state.ops.push(op);
  }

  function buildClocks(fields, clock) {
    var clocks = {};
    for (var key in fields) {
      if (Object.prototype.hasOwnProperty.call(fields, key)) {
        clocks[key] = clock;
      }
    }
    return clocks;
  }

  function writeFields(itemId, fields) {
    var item = state.items[itemId];
    if (!item || item.deleted) {
      return null;
    }
    var clock = Merge.nowClock(deviceId());
    var clocks = buildClocks(fields, clock);

    Merge.mergeItem(item, fields, clocks);

    enqueue({
      op_id: uuid(),
      type: 'item.upsert',
      entity_id: itemId,
      list_id: item.list_id,
      fields: fields,
      clocks: clocks,
      client_ts: clock.t
    });

    persist();
    notify();
    return item;
  }

  /* ------------------------------------------------------------- mutacoes */

  function queueItem(fields, type) {
    var id = uuid();
    var clock = Merge.nowClock(deviceId());
    var item = Merge.emptyItem(id, state.list_id);

    var payload = {
      name: fields.name,
      quantity: fields.quantity === undefined ? 1 : fields.quantity,
      unit: fields.unit === undefined ? null : fields.unit,
      note: fields.note === undefined ? null : fields.note,
      checked: false
    };
    var clocks = buildClocks(payload, clock);
    Merge.mergeItem(item, payload, clocks);
    state.items[id] = item;

    enqueue({
      op_id: uuid(),
      type: type,
      entity_id: id,
      list_id: state.list_id,
      fields: payload,
      clocks: clocks,
      client_ts: clock.t
    });

    return item;
  }

  function addItem(fields) {
    var item = queueItem(fields, 'item.upsert');
    persist();
    notify();
    return item;
  }

  function updateItem(itemId, fields) {
    return writeFields(itemId, fields);
  }

  function toggleItem(itemId) {
    var item = state.items[itemId];
    if (!item) { return null; }
    return writeFields(itemId, { checked: !item.checked });
  }

  function removeItem(itemId) {
    var item = state.items[itemId];
    if (!item || item.deleted) { return; }
    var clock = Merge.nowClock(deviceId());

    Merge.deleteItem(item, clock);
    enqueue({
      op_id: uuid(),
      type: 'item.delete',
      entity_id: itemId,
      clock: clock,
      client_ts: clock.t
    });

    persist();
    notify();
  }

  function clearChecked() {
    var ids = [];
    for (var id in state.items) {
      if (Object.prototype.hasOwnProperty.call(state.items, id)) {
        var item = state.items[id];
        if (!item.deleted && item.checked) {
          ids.push(id);
        }
      }
    }
    for (var i = 0; i < ids.length; i++) {
      removeItem(ids[i]);
    }
    return ids.length;
  }

  function cleanName(name) {
    return name.replace(/[\t\n\v\f\r \u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000\ufeff]+/g, ' ')
      .replace(/^ | $/g, '');
  }

  function nameKey(name) {
    return cleanName(name).toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]+/g, '');
  }

  function visibleBaseItems() {
    var items = Object.create(null);
    Object.keys(state.base_items).forEach(function (id) {
      if (!state.base_items[id].deleted) { items[id] = state.base_items[id]; }
    });
    // A cópia do servidor permanece intacta. A fila reaplica as mudanças
    // locais até a confirmação, inclusive após fechar e reabrir a PWA.
    state.ops.forEach(function (op) {
      var id = op.entity_id;
      if (op.type === 'base.add' || (op.type === 'base.rename' && items[id])) {
        items[id] = { id: id, name: op.fields.name };
      } else if (op.type === 'base.delete') {
        delete items[id];
      }
    });
    return Object.keys(items).map(function (id) { return items[id]; }).sort(function (a, b) {
      return a.name.localeCompare(b.name, 'pt-BR');
    });
  }

  function queueBase(type, id, name) {
    enqueue({
      op_id: uuid(),
      entity_id: id,
      type: type,
      fields: name ? { name: name } : undefined,
      client_ts: Merge.isoNow()
    });
  }

  function validName(name) {
    var characters = name.replace(/[\ud800-\udbff][\udc00-\udfff]/g, '.');
    return nameKey(name) && characters.length <= 200 && !/[\x00\ud800-\udfff]/.test(characters);
  }

  function importBase(text) {
    var known = Object.create(null);
    visibleBaseItems().forEach(function (item) { known[nameKey(item.name)] = true; });
    var result = { added: 0, duplicate: 0, invalid: 0 };
    text.split(/\r\n|[\n\r]/).forEach(function (line) {
      var name = cleanName(line);
      if (!name) { return; }
      if (!validName(name)) {
        result.invalid += 1;
      } else if (known[nameKey(name)]) {
        result.duplicate += 1;
      } else {
        queueBase('base.add', uuid(), name);
        known[nameKey(name)] = true;
        result.added += 1;
      }
    });
    if (result.added) { persist(); notify(); }
    return result;
  }

  function editBase(id, value) {
    var items = visibleBaseItems();
    if (!items.some(function (item) { return item.id === id; })) {
      return 'Este produto já saiu da Lista Base.';
    }
    var name = value === null ? null : cleanName(value);
    if (name !== null) {
      if (!validName(name)) { return 'Digite um nome de até 200 caracteres.'; }
      if (items.some(function (item) { return item.id !== id && nameKey(item.name) === nameKey(name); })) {
        return 'Este produto já está na Lista Base.';
      }
    }
    queueBase(name === null ? 'base.delete' : 'base.rename', id, name);
    persist();
    notify();
    return null;
  }

  function shoppingNames() {
    var names = Object.create(null);
    var groups = visibleItems();
    groups.open.concat(groups.done).forEach(function (item) {
      names[nameKey(item.name)] = true;
    });
    return names;
  }

  function addBaseSelection(selected) {
    if (!state.list_id) { return 0; }
    var names = shoppingNames();
    var added = 0;
    visibleBaseItems().forEach(function (item) {
      var key = nameKey(item.name);
      if (!selected[item.id] || names[key]) { return; }
      queueItem({ name: item.name }, 'item.add_from_base');
      names[key] = true;
      added += 1;
    });
    if (added) { persist(); notify(); }
    return added;
  }

  /* ---------------------------------------------------- resultado do sync */

  function pendingOps(limit) {
    return state.ops.slice(0, limit || 200);
  }

  function ackResults(results) {
    if (!results || !results.length) { return []; }

    var acked = {};
    var problems = [];
    var discarded = Object.create(null);
    for (var i = 0; i < results.length; i++) {
      var result = results[i];
      if (!result || !result.op_id) { continue; }
      acked[result.op_id] = true;
      if (result.discard_item) {
        discarded[result.discard_item] = true;
        delete state.items[result.discard_item];
      }
      // "rejected" também sai da fila: reenviar não vai mudar o resultado.
      if (result.status === 'rejected') {
        problems.push(result);
      }
    }

    var remaining = [];
    for (var j = 0; j < state.ops.length; j++) {
      if (!acked[state.ops[j].op_id] &&
          !(state.ops[j].type.indexOf('item.') === 0 && discarded[state.ops[j].entity_id])) {
        remaining.push(state.ops[j]);
      }
    }
    state.ops = remaining;
    return problems;
  }

  function applyServerChanges(changes) {
    if (!changes) { return 0; }
    var items = changes.items || [];
    for (var i = 0; i < items.length; i++) {
      var remote = items[i];
      var merged = Merge.applyRemote(state.items[remote.id], remote);
      state.items[remote.id] = merged;
    }
    (changes.base_items || []).forEach(function (item) {
      if (item.deleted) {
        delete state.base_items[item.id];
      } else {
        state.base_items[item.id] = item;
      }
    });
    return items.length;
  }

  function setCursor(cursor) {
    if (typeof cursor === 'number' && cursor > state.cursor) {
      state.cursor = cursor;
    }
  }

  function markSynced(serverTime) {
    state.last_sync_at = serverTime || Merge.isoNow();
  }

  /* ---------------------------------------------------------------- leitura */

  function visibleItems() {
    var open = [];
    var done = [];
    for (var id in state.items) {
      if (!Object.prototype.hasOwnProperty.call(state.items, id)) { continue; }
      var item = state.items[id];
      if (item.deleted) { continue; }
      if (state.list_id && item.list_id !== state.list_id) { continue; }
      (item.checked ? done : open).push(item);
    }
    open.sort(byName);
    done.sort(byName);
    return { open: open, done: done };
  }

  function byName(a, b) {
    var an = (a.name || '').toLowerCase();
    var bn = (b.name || '').toLowerCase();
    if (an === bn) { return 0; }
    return an < bn ? -1 : 1;
  }

  function reset(householdId, listId) {
    state = emptyState();
    state.household_id = householdId || null;
    state.list_id = listId || null;
    return persist().then(function () {
      notify();
      return state;
    });
  }

  global.M360Store = {
    uuid: uuid,
    deviceId: deviceId,

    loadSession: loadSession,
    saveSession: saveSession,
    clearSession: clearSession,

    load: load,
    persist: persist,
    reset: reset,
    clearLocal: function () {
      state = emptyState();
      return Storage.clear();
    },

    subscribe: subscribe,
    notify: notify,
    getState: function () { return state; },
    saveError: function () { return saveError; },

    setContext: function (householdId, listId) {
      state.household_id = householdId;
      state.list_id = listId;
      persist();
    },

    addItem: addItem,
    updateItem: updateItem,
    toggleItem: toggleItem,
    removeItem: removeItem,
    clearChecked: clearChecked,

    pendingOps: pendingOps,
    pendingCount: function () { return state.ops.length; },
    ackResults: ackResults,
    applyServerChanges: applyServerChanges,
    setCursor: setCursor,
    markSynced: markSynced,

    visibleItems: visibleItems,
    visibleBaseItems: visibleBaseItems,
    nameKey: nameKey,
    shoppingNames: shoppingNames,
    importBase: importBase,
    editBase: editBase,
    addBaseSelection: addBaseSelection
  };
})(this);
