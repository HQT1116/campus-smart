import asyncio
from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine
from app.core.config import Settings
from app.models.chat import Base
from app.models import business  # noqa: F401
import app.models.knowledge  # Register the knowledge schema for migration comparison.
import app.models.tools
import app.models.agent_steps
import app.models.memory

config = context.config
url = Settings().mysql_url
if not url:
    raise RuntimeError("Set MYSQL_URL in the project .env before running migrations")


def migrate(connection):
    context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
    with context.begin_transaction():
        context.run_migrations()


async def online():
    engine = create_async_engine(url)
    async with engine.connect() as connection:
        await connection.run_sync(migrate)
    await engine.dispose()


if context.is_offline_mode():
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True, dialect_opts={"paramstyle":"named"})
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(online())
