"""
Database class containing wrappers for the asyncpg pool instance.
"""
import contextlib

import asyncpg


class Database():
    """
    This database class is a wrapper for an asynchronous connection pool to a postgres database.
    It can be directly used as a context manager through the connect method for batch queries,
    or individual queries can be made with the other methods.
    """
    def __init__(self, pool):
        self.__pool = pool

    # Return simplified context manager
    def connect(self):
        """
        Allows multiple queries to be executed within a single connection under a
        context manager.
        """
        return self.__pool.acquire()

    @contextlib.asynccontextmanager
    async def transaction(self):
        """A connection inside a transaction: committed on exit, rolled back on an exception."""
        async with self.__pool.acquire() as conn:
            async with conn.transaction():
                yield conn

    async def execute(self, *args, **kwargs):
        """Wrapper for single execute call"""
        async with self.__pool.acquire() as c:
            return await c.execute(*args, **kwargs)

    async def fetchrow(self, *args, **kwargs):
        """Wrapper for single fetchrow call"""
        async with self.__pool.acquire() as c:
            return await c.fetchrow(*args, **kwargs)

    async def fetch(self, *args, **kwargs):
        """Wrapper for single fetch call"""
        async with self.__pool.acquire() as c:
            return await c.fetch(*args, **kwargs)
