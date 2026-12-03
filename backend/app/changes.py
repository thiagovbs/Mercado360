"""Cursor de sincronização: contador monotonico por família.

Cada registro que precisa ser propagado recebe um ``change_seq`` novo. O
cliente guarda o maior número que já viu e pede apenas o que vier depois --
nada de reenviar a lista inteira a cada sincronização.

O contador vive na própria linha de ``households``. Tomar o lock dessa linha
também serializa as sincronizações concorrentes da mesma família, o que e
exatamente o que queremos: duas requisições simultaneas não podem intercalar
leitura e escrita do mesmo item.
"""

from __future__ import annotations

from .errors import NotFound
from .extensions import db
from .models import Household


def lock_household(household_id: str) -> Household:
    query = db.session.query(Household).filter_by(id=household_id)
    # SQLite (usado nos testes) não conhece SELECT ... FOR UPDATE, e la a
    # serializacao já vem do lock de escrita do próprio arquivo/conexão.
    if db.session.bind is not None and db.session.bind.dialect.name != "sqlite":
        query = query.with_for_update()
    household = query.first()
    if household is None:
        raise NotFound("Família não encontrada.")
    return household


def next_change_seq(household: Household) -> int:
    household.change_seq = (household.change_seq or 0) + 1
    return household.change_seq
