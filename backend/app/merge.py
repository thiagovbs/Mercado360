"""Regra de resolucao de conflitos -- a mesma nos dois lados.

Este arquivo tem um gemeo em ``frontend/js/merge.js``. **Qualquer mudanca aqui
precisa ser espelhada la**, senao servidor e dispositivo divergem.

Politica adotada
----------------

1. **Last-writer-wins por campo.** Cada campo (``name``, ``quantity``, ``unit``,
   ``note``, ``checked``) carrega seu próprio relógio lógico ``{"t": <ISO UTC>,
   "d": <device_id>}``, gravado pelo dispositivo que fez aquela alteração. Na
   hora de aplicar, só vence quem tem relógio mais novo.

   Consequência prática, que e o caso do documento: o iPod marcar arroz e
   feijao offline e o Android adicionar cafe não conflita em nada -- são itens
   distintos. E se os dois editarem o *mesmo* item em campos diferentes
   (um muda a quantidade, outro marca como comprado), as duas alterações
   sobrevivem.

2. **Desempate deterministico.** Relógios idênticos (mesmo milissegundo) são
   desempatados pela comparacao do ``device_id``. Arbitrario, mas garante que
   todos os dispositivos cheguem ao mesmo resultado.

3. **Exclusão e terminal.** Remover um item vence qualquer edição concorrente,
   independentemente da ordem de chegada ao servidor, e o item não ressuscita.
   Numa lista de compras isso e o comportamento menos surpreendente: quem tirou
   o item da lista tirou de proposito, e recolocar e uma acao explicita.

4. **Hora de chegada não e hora de edição.** A ordenacao usa sempre o relógio do
   dispositivo que escreveu, nunca o ``received_at`` do servidor. Uma edição
   feita as 10h e sincronizada as 18h continua valendo como 10h.

Limite conhecido: o relógio e o do aparelho. Se o relógio do iPod estiver muito
adiantado, as edições dele ganham de forma indevida. O cliente mitiga isso
guardando a diferenca medida contra o ``server_time`` devolvido no sync.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

# Campos que participam do merge campo a campo.
MERGEABLE_FIELDS = ("name", "quantity", "unit", "note", "checked")

# Chave usada para o relógio da exclusão.
DELETE_CLOCK = "_deleted"


def now_clock(device_id: str) -> dict:
    return {"t": iso_now(), "d": device_id}


def iso_now() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def clock_is_newer(candidate: dict | None, current: dict | None) -> bool:
    """True se ``candidate`` deve sobrescrever ``current``.

    Comparacao lexicografica da string ISO-8601 em UTC -- que, no formato
    canonico usado aqui, e equivalente a comparacao cronologica -- e
    desempate pelo ``device_id``.
    """
    if not candidate or not candidate.get("t"):
        return False
    if not current or not current.get("t"):
        return True

    ct, cu = str(candidate["t"]), str(current["t"])
    if ct != cu:
        return ct > cu
    return str(candidate.get("d", "")) > str(current.get("d", ""))


def coerce_value(field: str, value):
    """Normaliza o valor recebido do cliente para o tipo da coluna."""
    if field == "checked":
        return bool(value)
    if field == "quantity":
        if value is None or value == "":
            return None
        try:
            qty = Decimal(str(value))
        except (InvalidOperation, ValueError):
            return None
        # Quantidade negativa não faz sentido numa lista de compras.
        return qty if qty >= 0 else None
    if field == "name":
        return (str(value) if value is not None else "").strip()[:200]
    if field == "unit":
        if value is None:
            return None
        text = str(value).strip()[:20]
        return text or None
    if field == "note":
        if value is None:
            return None
        text = str(value).strip()
        return text or None
    return value


def merge_item(item, fields: dict, clocks: dict, device_id: str) -> list[str]:
    """Aplica uma alteração sobre ``item``. Devolve os campos efetivamente mudados.

    ``item`` pode ser um ``ShoppingItem`` do SQLAlchemy ou qualquer objeto com os
    mesmos atributos; ``item.clocks`` e um dict.
    """
    # Regra 3: item removido não aceita mais nada.
    if getattr(item, "deleted_at", None) is not None:
        return []

    current_clocks = dict(item.clocks or {})
    changed: list[str] = []

    for field in MERGEABLE_FIELDS:
        if field not in fields:
            continue
        incoming_clock = clocks.get(field)
        if not clock_is_newer(incoming_clock, current_clocks.get(field)):
            continue

        value = coerce_value(field, fields[field])
        if field == "quantity":
            same = _decimals_equal(getattr(item, field), value)
        else:
            same = getattr(item, field) == value
        setattr(item, field, value)
        current_clocks[field] = {
            "t": str(incoming_clock["t"]),
            "d": str(incoming_clock.get("d", device_id)),
        }
        if field == "checked":
            item.checked_at = _parse_iso(incoming_clock["t"]) if value else None
        if not same:
            changed.append(field)
        elif field not in changed:
            # Relógio avancou mesmo sem mudar o valor: precisa persistir o clock
            # para que uma edição antiga que chegue depois não reverta nada.
            changed.append(field)

    item.clocks = current_clocks
    return changed


def delete_item(item, clock: dict) -> bool:
    """Marca o item como removido. Devolve True se o estado mudou."""
    if getattr(item, "deleted_at", None) is not None:
        return False
    clocks = dict(item.clocks or {})
    clocks[DELETE_CLOCK] = {"t": str(clock["t"]), "d": str(clock.get("d", ""))}
    item.clocks = clocks
    item.deleted_at = _parse_iso(clock["t"]) or datetime.now(timezone.utc)
    return True


def _decimals_equal(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    try:
        return Decimal(str(a)) == Decimal(str(b))
    except (InvalidOperation, ValueError):
        return False


def _parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)
