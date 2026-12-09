import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Hashable
from typing import Any


class AsyncLRUCache:
    """In-process cache for query results that never change while the process lives.

    The site reads a snapshot DB: new data means a restore plus `systemctl restart forum`,
    and the restart empties the cache, so entries need no TTL. The only thing that changes
    at runtime is admin input (settings, hidden players): settings are never cached,
    and hiding a player clears the caches that list players (see routers/admin.py).

    Each key has its own lock, so when a crowd hits a cold key at once, the first request
    runs the queries and the rest wait for its result instead of all going to Postgres.
    """

    def __init__(self, maxsize: int):
        self._maxsize = maxsize
        self._data: OrderedDict[Hashable, Any] = OrderedDict()
        self._locks: dict[Hashable, asyncio.Lock] = {}

    async def get_or_load(self, key: Hashable, loader: Callable[[], Awaitable[Any]]) -> Any:
        """Return the cached value for key, or await loader() once and remember the result"""
        if key in self._data:
            self._data.move_to_end(key)
            return self._data[key]

        lock = self._locks.setdefault(key, asyncio.Lock())
        try:
            async with lock:
                # someone else may have loaded it while we were waiting for the lock
                if key in self._data:
                    return self._data[key]
                value = await loader()
                self._data[key] = value
                # LRU: drop the entry nobody has asked for the longest
                if len(self._data) > self._maxsize:
                    self._data.popitem(last=False)
                return value
        finally:
            # waiters still hold their reference to the lock; new arrivals find the value.
            # The identity check keeps a late waiter from removing a newer lock for the same key
            if self._locks.get(key) is lock:
                del self._locks[key]

    def clear(self) -> None:
        self._data.clear()


# forum-wide charts and dashboard counts on the homepage: a handful of fixed keys
forum_cache = AsyncLRUCache(maxsize=8)
# one entry per slider range; months^2 / 2 combinations at most, each is four short cards
leaders_cache = AsyncLRUCache(maxsize=2000)
# heavy part of a profile page; bounded because a profile carries quotes and the worker has MemoryMax=420M
player_cache = AsyncLRUCache(maxsize=300)

# One compact snapshot of catalog counters per forum; visibility is read live from User.
catalog_cache = AsyncLRUCache(maxsize=2)
