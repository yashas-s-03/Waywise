from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings

# Tests run the ASGI app through Starlette's TestClient, which executes each
# request in a portal event loop. NullPool ensures no asyncpg connection is
# cached in a loop other than the one that created it.
if settings.env == "test":
    engine = create_async_engine(settings.database_url, poolclass=NullPool)
else:
    engine = create_async_engine(settings.database_url)

SessionLocal = async_sessionmaker(engine, expire_on_commit=False)
