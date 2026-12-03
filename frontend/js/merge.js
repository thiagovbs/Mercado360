/* Mercado360 -- resolucao de conflitos no cliente.
 *
 * ESTE ARQUIVO E O GEMEO DE backend/app/merge.py.
 * Qualquer mudanca de regra tem que ser feita nos dois, senao o aparelho e o
 * servidor divergem silenciosamente. A politica esta documentada por extenso
 * no arquivo Python.
 *
 * Resumo: last-writer-wins por campo, relógio lógico do aparelho que escreveu,
 * desempate pelo device_id, e exclusão terminal.
 *
 * ES5 puro: sem let/const, sem arrow function, sem template literal.
 */
(function (global) {
  'use strict';

  var MERGEABLE_FIELDS = ['name', 'quantity', 'unit', 'note', 'checked'];
  var DELETE_CLOCK = '_deleted';

  /* Diferenca medida entre o relógio deste aparelho e o do servidor, em ms.
   * O iPod de 2015 costuma estar com a hora torta; corrigir por aqui evita que
   * ele ganhe (ou perca) todas as disputas de last-writer-wins. */
  var clockSkewMs = 0;

  function setClockSkew(ms) {
    if (typeof ms === 'number' && isFinite(ms)) {
      clockSkewMs = ms;
    }
  }

  function getClockSkew() {
    return clockSkewMs;
  }

  /* ISO-8601 em UTC com milissegundos -- o formato canonico que torna a
   * comparacao de strings equivalente a comparacao cronologica. */
  function isoNow() {
    return new Date(Date.now() + clockSkewMs).toISOString();
  }

  function nowClock(deviceId) {
    return { t: isoNow(), d: deviceId };
  }

  function clockIsNewer(candidate, current) {
    if (!candidate || !candidate.t) {
      return false;
    }
    if (!current || !current.t) {
      return true;
    }
    var ct = String(candidate.t);
    var cu = String(current.t);
    if (ct !== cu) {
      return ct > cu;
    }
    return String(candidate.d || '') > String(current.d || '');
  }

  function coerceValue(field, value) {
    if (field === 'checked') {
      return !!value;
    }
    if (field === 'quantity') {
      if (value === null || value === undefined || value === '') {
        return null;
      }
      var qty = parseFloat(String(value).replace(',', '.'));
      if (isNaN(qty) || qty < 0) {
        return null;
      }
      return qty;
    }
    if (field === 'name') {
      return String(value === null || value === undefined ? '' : value).replace(/^\s+|\s+$/g, '').slice(0, 200);
    }
    if (field === 'unit') {
      if (value === null || value === undefined) {
        return null;
      }
      var unit = String(value).replace(/^\s+|\s+$/g, '').slice(0, 20);
      return unit || null;
    }
    if (field === 'note') {
      if (value === null || value === undefined) {
        return null;
      }
      var note = String(value).replace(/^\s+|\s+$/g, '');
      return note || null;
    }
    return value;
  }

  function emptyItem(id, listId) {
    return {
      id: id,
      list_id: listId,
      name: '',
      quantity: null,
      unit: null,
      note: null,
      checked: false,
      deleted: false,
      clocks: {},
      change_seq: 0,
      created_by: null,
      checked_by: null
    };
  }

  /* Aplica campos sobre um item local. Devolve a lista de campos alterados. */
  function mergeItem(item, fields, clocks) {
    if (item.deleted) {
      return [];
    }
    var changed = [];
    var currentClocks = item.clocks || {};

    for (var i = 0; i < MERGEABLE_FIELDS.length; i++) {
      var field = MERGEABLE_FIELDS[i];
      if (!Object.prototype.hasOwnProperty.call(fields, field)) {
        continue;
      }
      var incoming = clocks[field];
      if (!clockIsNewer(incoming, currentClocks[field])) {
        continue;
      }
      item[field] = coerceValue(field, fields[field]);
      currentClocks[field] = { t: String(incoming.t), d: String(incoming.d || '') };
      changed.push(field);
    }

    item.clocks = currentClocks;
    return changed;
  }

  function deleteItem(item, clock) {
    if (item.deleted) {
      return false;
    }
    var clocks = item.clocks || {};
    clocks[DELETE_CLOCK] = { t: String(clock.t), d: String(clock.d || '') };
    item.clocks = clocks;
    item.deleted = true;
    return true;
  }

  /* Aplica no item local o estado que veio do servidor.
   *
   * Não sobrescrevemos o item cegamente: rodamos o MESMO merge campo a campo.
   * E isso que faz uma edição local ainda não enviada sobreviver a chegada de
   * uma versão do servidor -- o relógio dela e mais novo, então ela ganha.
   */
  function applyRemote(local, remote) {
    if (!local) {
      local = emptyItem(remote.id, remote.list_id);
    }
    var remoteClocks = remote.clocks || {};

    if (remoteClocks[DELETE_CLOCK] || remote.deleted) {
      deleteItem(local, remoteClocks[DELETE_CLOCK] || { t: isoNow(), d: 'server' });
      local.change_seq = remote.change_seq;
      return local;
    }

    mergeItem(
      local,
      {
        name: remote.name,
        quantity: remote.quantity,
        unit: remote.unit,
        note: remote.note,
        checked: remote.checked
      },
      remoteClocks
    );

    local.list_id = remote.list_id;
    local.change_seq = remote.change_seq;
    if (remote.created_by) {
      local.created_by = remote.created_by;
    }
    local.checked_by = remote.checked_by;
    return local;
  }

  global.M360Merge = {
    MERGEABLE_FIELDS: MERGEABLE_FIELDS,
    DELETE_CLOCK: DELETE_CLOCK,
    isoNow: isoNow,
    nowClock: nowClock,
    clockIsNewer: clockIsNewer,
    coerceValue: coerceValue,
    emptyItem: emptyItem,
    mergeItem: mergeItem,
    deleteItem: deleteItem,
    applyRemote: applyRemote,
    setClockSkew: setClockSkew,
    getClockSkew: getClockSkew
  };
})(this);
