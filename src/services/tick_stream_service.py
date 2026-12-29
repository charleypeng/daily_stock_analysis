"""One producer per active market/plan in an ASGI worker, bounded client queues."""

from __future__ import annotations

import asyncio
import time
from contextlib import aclosing
from dataclasses import dataclass, field

from data_provider.market_feed import FeedUnavailable, instrument, utc_now
from src.core.tick_replay import TickEngine, TickPlan
from src.services.market_feed_service import MarketFeedService


@dataclass
class _Room:
    clients: set[asyncio.Queue] = field(default_factory=set)
    task: asyncio.Task | None = None
    boundary: tuple[str, dict] | None = None

    def subscribe(self, queue):
        # Joiners need the venue and paper plan even when the producer already started.
        if self.boundary:
            event, data = self.boundary
            queue.put_nowait((event, {**data, "joined": True}))
        self.clients.add(queue)

    def emit(self, name: str, data: dict):
        if name in {"session", "reconnecting"}:
            self.boundary = name, data
        for queue in list(self.clients):
            if queue.full():
                # Never silently discard fills or leave an unbounded producer running.
                self.clients.discard(queue)
                while not queue.empty():
                    queue.get_nowait()
                queue.put_nowait(("end", {"reason": "slow_consumer"}))
            else:
                queue.put_nowait((name, data))


class TickHub:
    def __init__(self, service: MarketFeedService, *, clock=utc_now, wait=asyncio.sleep):
        self.service = service
        self.clock = clock
        self.wait = wait
        self.rooms = {}

    async def events(self, symbol: str, provider: str, plan: TickPlan):
        asset = instrument(symbol)
        feeds = self.service.select(asset, provider, streaming=True)
        key = (asset, provider, plan)
        if sum(len(r.clients) for r in self.rooms.values()) >= 64 or (key not in self.rooms and len(self.rooms) >= 12):
            yield "end", {"reason": "busy"}
            return
        room = self.rooms.setdefault(key, _Room())
        queue = asyncio.Queue(maxsize=128)
        room.subscribe(queue)
        if room.task is None:
            room.task = asyncio.create_task(self._run(room, key, feeds))
        try:
            while True:
                try:
                    event, data = await asyncio.wait_for(queue.get(), timeout=10)
                except asyncio.TimeoutError:
                    yield "heartbeat", {"time": self.clock().isoformat()}
                    continue
                yield event, data
                if event == "end":
                    break
        finally:
            room.clients.discard(queue)
            if not room.clients and self.rooms.get(key) is room:
                self.rooms.pop(key)
                room.task.cancel()
                await asyncio.gather(room.task, return_exceptions=True)

    async def _run(self, room, key, feeds):
        asset, _, plan = key
        try:
            for attempt in range(6):
                if not room.clients:
                    return
                feed = feeds[attempt % len(feeds)]
                if attempt:
                    room.emit("reconnecting", {"source": feed.spec.id, "attempt": attempt, "paper_reset": True})
                    await self.wait(min(2 ** (attempt - 1), 8))
                engine = TickEngine(plan)
                room.emit(
                    "session",
                    {
                        "symbol": asset.symbol,
                        "source": feed.spec.id,
                        "mode": "paper",
                        "plan": plan.model_dump(mode="json"),
                    },
                )
                next_view = next_status = 0
                try:
                    async with aclosing(feed.trades(asset)) as events:
                        while room.clients:
                            tick = await asyncio.wait_for(events.__anext__(), timeout=45)
                            if tick.symbol != asset.symbol or tick.source != feed.spec.id:
                                raise FeedUnavailable("Unexpected tick identity")
                            view = engine.on_trade(tick, received_at=self.clock())
                            now = time.monotonic()
                            if view is None:
                                if now >= next_status:
                                    room.emit("filtered", engine.stats.model_dump())
                                    next_status = now + 1
                                continue
                            # Process every trade. Sample the display, never fills or completed buckets.
                            if now >= next_view or view.fill or view.closed_bar:
                                room.emit("tick", view.model_dump(mode="json"))
                                next_view = now + 0.1
                except (FeedUnavailable, StopAsyncIteration, asyncio.TimeoutError):
                    continue
        finally:
            # Detach before clients drain the terminal event. A new subscriber
            # must start a producer even if an old consumer is still blocked.
            if self.rooms.get(key) is room:
                self.rooms.pop(key)
            room.emit("end", {"reason": "feed_unavailable"})
