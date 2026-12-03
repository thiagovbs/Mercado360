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

  function addItem(fields) {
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
      type: 'item.upsert',
      entity_id: id,
      list_id: state.list_id,
      fields: payload,
      clocks: clocks,
      client_ts: clock.t
    });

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

  /* ---------------------------------------------------- resultado do sync */

  function pendingOps(limit) {
    return state.ops.slice(0, limit || 200);
  }

  function ackResults(results) {
    if (!results || !results.length) { return []; }

    var acked = {};
    var problems = [];
    for (var i = 0; i < results.length; i++) {
      var result = results[i];
      if (!result || !result.op_id) { continue; }
      acked[result.op_id] = true;
      // "rejected" também sai da fila: reenviar não vai mudar o resultado.
      if (result.status === 'rejected') {
        problems.push(result);
      }
    }

    var remaining = [];
    for (var j = 0; j < state.ops.length; j++) {
      if (!acked[state.ops[j].op_id]) {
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

    visibleItems: visibleItems
  };
})(this);
