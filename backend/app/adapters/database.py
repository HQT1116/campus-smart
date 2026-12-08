from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
from sqlalchemy import select, func
from app.core.errors import AppError
from app.models.chat import utcnow


class Database:
    def __init__(self, url: str):
        self.engine = create_async_engine(url, pool_pre_ping=True) if url else None
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False) if self.engine else None

    def session(self):
        if self.sessions is None:
            raise AppError("DATABASE_UNAVAILABLE", "请先填写 MYSQL_URL 并执行数据库迁移。", 503)
        return self.sessions()

    async def close(self):
        if self.engine:
            await self.engine.dispose()


async def db_now(session):
    if session.bind.dialect.name == "mysql":
        return (await session.execute(select(func.utc_timestamp(6)))).scalar_one()
    return utcnow()

