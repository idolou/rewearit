"""Background reaper releasing expired 1-of-1 garment reservations back to ACTIVE."""
import asyncio
import time
import uuid
from datetime import UTC, datetime

from prometheus_client import Counter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import col

from app.core.config import settings
from app.core.database import async_session_maker
from app.core.logging import logger
from app.models.item import Item, ItemStatus

RESERVATIONS_EXPIRED_COUNTER = Counter(
    "rewearit_reservations_expired_total",
    "Total expired 1-of-1 garment reservations reclaimed back to ACTIVE",
)


async def reap_expired_reservations(
    session: AsyncSession,
    *,
    now_timestamp: int | None = None,
) -> list[uuid.UUID]:
    """Release all RESERVED garments whose reservation TTL has elapsed back to ACTIVE.

    Uses `FOR UPDATE SKIP LOCKED` on PostgreSQL so multiple catalog-service replicas
    can run the reaper concurrently without contention.
    """
    now = now_timestamp if now_timestamp is not None else int(time.time())
    stmt = select(Item).where(
        col(Item.status) == ItemStatus.RESERVED,
        col(Item.reserved_until_timestamp).is_not(None),
        col(Item.reserved_until_timestamp) <= now,
    )

    bind = session.get_bind()
    dialect_name = bind.dialect.name if bind is not None else ""
    if dialect_name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    result = await session.execute(stmt)
    expired_items = list(result.scalars().all())
    if not expired_items:
        return []

    released_ids: list[uuid.UUID] = []
    now_dt = datetime.now(UTC)
    for item in expired_items:
        previous_order = item.reserved_by_order_id
        item.status = ItemStatus.ACTIVE
        item.reserved_by_order_id = None
        item.reserved_until_timestamp = None
        item.updated_at = now_dt
        session.add(item)
        released_ids.append(item.id)
        logger.info(
            f"Reservation TTL expired for item_id={item.id} (former order={previous_order}); "
            "released back to ACTIVE."
        )

    await session.commit()
    RESERVATIONS_EXPIRED_COUNTER.inc(len(released_ids))
    return released_ids


class ReservationReaper:
    """Periodic asyncio worker reclaiming abandoned 1-of-1 garment reservations."""

    def __init__(self, interval_seconds: int | None = None) -> None:
        self.interval_seconds = interval_seconds or settings.RESERVATION_REAPER_INTERVAL_SECONDS
        self._task: asyncio.Task[None] | None = None
        self._running = False

    async def start(self) -> None:
        if self._running or self.interval_seconds <= 0:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info(f"Started reservation TTL reaper (interval={self.interval_seconds}s).")

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
            logger.info("Stopped reservation TTL reaper.")

    async def _loop(self) -> None:
        try:
            while self._running:
                try:
                    async with async_session_maker() as session:
                        released = await reap_expired_reservations(session)
                        if released:
                            logger.info(f"Reaper cycle released {len(released)} expired reservation(s).")
                except Exception as exc:
                    logger.warning(f"Reservation reaper cycle encountered an error ({exc}); will retry.")
                await asyncio.sleep(self.interval_seconds)
        except asyncio.CancelledError:
            return


reservation_reaper = ReservationReaper()
