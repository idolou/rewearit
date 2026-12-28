"""Unit tests for the 15-minute reservation TTL auto-release reaper."""
import time
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.models.item import ConditionGrade, Item, ItemStatus
from app.services.reservation_reaper import reap_expired_reservations


@pytest.mark.asyncio
async def test_reap_expired_reservations_releases_only_expired_items() -> None:
    now = int(time.time())
    expired_item = Item(
        id=uuid.uuid4(),
        seller_id=uuid.uuid4(),
        title="Expired Reserved Jacket",
        category="Outerwear",
        brand="Levi's",
        size="M",
        condition_grade=ConditionGrade.EXCELLENT,
        price_units=120,
        status=ItemStatus.RESERVED,
        reserved_by_order_id=uuid.uuid4(),
        reserved_until_timestamp=now - 60,
    )

    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = [expired_item]

    mock_session = AsyncMock()
    mock_session.get_bind = MagicMock(return_value=None)
    mock_session.execute = AsyncMock(return_value=mock_result)
    mock_session.add = MagicMock()
    mock_session.commit = AsyncMock()

    released = await reap_expired_reservations(mock_session, now_timestamp=now)

    assert released == [expired_item.id]
    assert expired_item.status == ItemStatus.ACTIVE
    assert expired_item.reserved_by_order_id is None
    assert expired_item.reserved_until_timestamp is None
    mock_session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_reap_expired_reservations_noop_when_none_expired() -> None:
    mock_result = MagicMock()
    mock_result.scalars.return_value.all.return_value = []

    mock_session = AsyncMock()
    mock_session.get_bind = MagicMock(return_value=None)
    mock_session.execute = AsyncMock(return_value=mock_result)
    mock_session.commit = AsyncMock()

    released = await reap_expired_reservations(mock_session, now_timestamp=int(time.time()))

    assert released == []
    mock_session.commit.assert_not_awaited()
