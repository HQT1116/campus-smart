"""Run with PYTHONPATH=backend and python -m app.cli.knowledge --help."""
import argparse
import asyncio
import json
import sys

from app.adapters.database import Database
from app.adapters.embedding import OpenAIEmbedding
from app.adapters.vector import ChromaVectorStore
from app.core.config import Settings
from app.core.errors import AppError
from app.repositories.knowledge import KnowledgeRepository
from app.services.ingestion import IngestionService


def parser():
    result = argparse.ArgumentParser(description="离线公共知识资料维护；执行导入前停止后端服务。")
    commands = result.add_subparsers(dest="command", required=True)
    for name in ("import", "rebuild"):
        command = commands.add_parser(name, help="导入资料；失败版本重新执行会创建新版本")
        command.add_argument("--file", required=True)
        command.add_argument("--source-key", required=True)
        command.add_argument("--title", required=True)
        command.add_argument("--source-url")
    for name in ("status", "disable"):
        command = commands.add_parser(name)
        command.add_argument("--source-key", required=True)
    commands.add_parser("recover", help="标记过期导入失败并清理其向量产物")
    return result


async def execute(args, settings=None):
    settings = settings or Settings()
    database = Database(settings.mysql_url)
    repo = KnowledgeRepository(database, settings)
    embedding, vector = None, None
    try:
        if args.command == "status":
            return await repo.status(args.source_key)
        if args.command == "disable":
            return await repo.disable(args.source_key)
        vector = ChromaVectorStore(settings)
        if args.command == "recover":
            ids = await repo.recover_expired()
            for version_id in ids:
                await vector.delete_version(version_id)
            return {"recovered_version_ids": ids}
        embedding = OpenAIEmbedding(settings)
        return await IngestionService(repo, embedding, vector, settings).ingest(
            args.file, args.source_key, args.title, args.source_url)
    finally:
        if embedding:
            await embedding.close()
        if vector:
            await vector.close()
        await database.close()


def main():
    args = parser().parse_args()
    try:
        data = asyncio.run(execute(args))
        print(json.dumps({"data": data, "error": None}, ensure_ascii=False))
        return 0
    except AppError as error:
        print(json.dumps({"data": None, "error": {"code": error.code, "message": error.message}}, ensure_ascii=False))
        return 1
    except Exception:
        print(json.dumps({"data": None, "error": {"code": "KNOWLEDGE_MAINTENANCE_FAILED",
            "message": "资料维护失败，请检查配置、迁移和依赖状态。"}}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
