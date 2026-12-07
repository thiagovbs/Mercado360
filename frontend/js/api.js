/* Mercado360 -- cliente HTTP.
 *
 * XMLHttpRequest em vez de fetch: tem timeout nativo (fetch não tem) e não
 * depende de nada que o Safari 12 possa implementar pela metade. Timeout curto
 * importa aqui -- o servidor roda num EliteDesk que desliga, e a aplicação não
 * pode ficar pendurada esperando.
 *
 * ES5 puro.
 */
(function (global) {
  'use strict';

  var DEFAULT_TIMEOUT = 15000;
  var token = null;

  function setToken(value) {
    token = value || null;
  }

  function getToken() {
    return token;
  }

  function ApiError(message, status, code) {
    this.name = 'ApiError';
    this.message = message;
    this.status = status;
    this.code = code || null;
    // offline/timeout/servidor fora do ar -> vale a pena tentar de novo depois.
    this.retriable = status === 0 || status >= 500;
  }
  ApiError.prototype = new Error();

  function request(method, path, body, options) {
    options = options || {};
    return new Promise(function (resolve, reject) {
      var xhr = new XMLHttpRequest();
      xhr.open(method, path, true);
      xhr.timeout = options.timeout || DEFAULT_TIMEOUT;
      xhr.setRequestHeader('Accept', 'application/json');
      if (body !== undefined && body !== null) {
        xhr.setRequestHeader('Content-Type', 'application/json');
      }
      if (token && !options.anonymous) {
        xhr.setRequestHeader('Authorization', 'Bearer ' + token);
      }

      xhr.onload = function () {
        var payload = null;
        try {
          payload = xhr.responseText ? JSON.parse(xhr.responseText) : null;
        } catch (err) {
          payload = null;
        }
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(payload);
          return;
        }
        var info = (payload && payload.error) || {};
        reject(new ApiError(info.message || 'Falha na comunicacao com o servidor.', xhr.status, info.code));
      };
      xhr.onerror = function () {
        reject(new ApiError('Sem conexão com o servidor.', 0, 'offline'));
      };
      xhr.ontimeout = function () {
        reject(new ApiError('O servidor demorou demais para responder.', 0, 'timeout'));
      };
      xhr.onabort = function () {
        reject(new ApiError('Requisição cancelada.', 0, 'aborted'));
      };

      try {
        xhr.send(body === undefined || body === null ? null : JSON.stringify(body));
      } catch (err) {
        reject(new ApiError('Não foi possível enviar a requisição.', 0, 'send_failed'));
      }
    });
  }

  function fiscalPath(householdId) {
    return '/api/v1/households/' + encodeURIComponent(householdId) + '/fiscal/receipts';
  }

  global.M360Api = {
    ApiError: ApiError,
    setToken: setToken,
    getToken: getToken,

    register: function (payload) {
      return request('POST', '/api/v1/auth/register', payload, { anonymous: true });
    },
    login: function (payload) {
      return request('POST', '/api/v1/auth/login', payload, { anonymous: true });
    },
    me: function () {
      return request('GET', '/api/v1/auth/me');
    },
    changePassword: function (payload) {
      return request('POST', '/api/v1/auth/password', payload);
    },
    joinHousehold: function (inviteCode) {
      return request('POST', '/api/v1/auth/join', { invite_code: inviteCode });
    },
    rotateInvite: function (householdId) {
      return request('POST', '/api/v1/auth/households/' + householdId + '/invite', {});
    },
    members: function (householdId) {
      return request('GET', '/api/v1/auth/households/' + householdId + '/members');
    },
    createList: function (householdId, payload) {
      return request('POST', '/api/v1/auth/households/' + householdId + '/lists', payload);
    },
    previewReceipt: function (householdId, text, listId) {
      return request('POST', fiscalPath(householdId) + '/preview', { text: text, list_id: listId });
    },
    importReceipt: function (householdId, text, listId, reconciliations) {
      return request('POST', fiscalPath(householdId), {
        text: text, list_id: listId, reconciliations: reconciliations
      });
    },
    listReceipts: function (householdId, after) {
      return request('GET', fiscalPath(householdId) + (after ? '?after=' + encodeURIComponent(after) : ''));
    },
    getReceipt: function (householdId, id) {
      return request('GET', fiscalPath(householdId) + '/' + encodeURIComponent(id));
    },
    fiscalDashboard: function (householdId, from, to) {
      var params = [];
      if (from) { params.push('from=' + encodeURIComponent(from)); }
      if (to) { params.push('to=' + encodeURIComponent(to)); }
      return request('GET', fiscalPath(householdId).replace(/\/receipts$/, '/dashboard') +
        (params.length ? '?' + params.join('&') : ''));
    },
    fiscalPrices: function (householdId, from, to, products) {
      var params = ['from=' + encodeURIComponent(from), 'to=' + encodeURIComponent(to)];
      products.forEach(function (product) { params.push('product=' + encodeURIComponent(product)); });
      return request('GET', fiscalPath(householdId).replace(/\/receipts$/, '/dashboard/prices') +
        '?' + params.join('&'));
    },
    sync: function (payload) {
      return request('POST', '/api/v1/sync', payload, { timeout: 25000 });
    }
  };
})(this);
