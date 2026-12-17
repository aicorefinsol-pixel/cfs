"""The per-operation actor and reason of every snapshot creation and state transition.

Same mechanism as Phase 1 (apps/portfolio_changes/services.py), in its own namespace: just before
the one INSERT / UPDATE of a snapshot row the caller sets two TRANSACTION-LOCAL settings,

    set_config('portfolio_holdings.actor_id', '<user id>', true)
    set_config('portfolio_holdings.reason',   '<reason>',   true)

and the guard trigger (migration 0002) reads them, clears both at once, validates them, and
overwrites updated_by / last_reason of the row from them. A statement without a fresh pair, with a
blank or malformed one, or naming an inactive user, an Admin or a Boss, is refused. A statement
that touches a second snapshot row finds no context left and is refused.

LIMIT (do not read more into it): the settings are not proof of who the human is. A caller with
SQL access can name any valid user. The database guarantees that every operation names a valid
actor and a reason of its own, and that none is inherited from an earlier operation; it does not
defend against an arbitrary SQL session, the table owner or a superuser."""

from contextlib import contextmanager

from django.db import DatabaseError, connection

from .validation import reason as clean_reason


def set_context(actor, reason: str) -> str:
    """Hand the database this operation's actor and reason. Returns the cleaned reason. Must run
    inside transaction.atomic(), on the connection that writes the row."""
    if not connection.in_atomic_block:
        raise RuntimeError("The snapshot actor and reason must be set inside transaction.atomic().")
    cleaned = clean_reason(reason)
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT set_config('portfolio_holdings.actor_id', %s, true), "
            "set_config('portfolio_holdings.reason', %s, true)",
            [str(actor.pk), cleaned],
        )
    return cleaned


def _put_content_actor(value: str) -> None:
    if not connection.in_atomic_block:
        raise RuntimeError("The content actor must be set inside transaction.atomic().")
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('portfolio_holdings.content_actor', %s, true)", [value])


def set_content_actor(actor) -> None:
    """The AUTHOR of the line / lot / mandate / evidence writes that follow (migration 0005). Unlike
    the snapshot context it is NOT cleared by the database per statement: one operation writes many
    content rows. The caller clears it again when it is done (content_actor() does both). Without
    it the content guards refuse every write (fail closed). Same limit as the snapshot context: the
    setting does not prove who the human is."""
    _put_content_actor(str(actor.pk))


def clear_content_actor() -> None:
    _put_content_actor("")


def _current_content_actor() -> str:
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT coalesce(current_setting('portfolio_holdings.content_actor', true), '')"
        )
        return cursor.fetchone()[0]


@contextmanager
def content_actor(actor):
    """Set the content author for the writes inside the block, then put back whatever was set
    before (normally nothing, i.e. cleared)."""
    previous = _current_content_actor()  # read BEFORE the block, while the transaction is healthy
    set_content_actor(actor)
    try:
        yield
    finally:
        try:
            _put_content_actor(previous)
        except DatabaseError:
            # The block failed inside the database: the transaction (or its savepoint) is aborted
            # and will be rolled back, which also rolls this transaction-local setting back. Do not
            # let this restore hide the original error.
            pass
