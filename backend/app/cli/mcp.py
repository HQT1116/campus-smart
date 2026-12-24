"""Run a single explicitly selected domain; never start chat or migrations."""
import argparse
from urllib.parse import urlsplit


def parser():
    result = argparse.ArgumentParser(description='Campus internal MCP domain server')
    result.add_argument('domain', choices=['venue', 'billing', 'knowledge', 'academic'])
    return result


def main():
    args = parser().parse_args()
    from app.core.config import Settings
    from app.bootstrap.mcp import build_server
    import uvicorn
    settings = Settings()
    endpoint = urlsplit(getattr(settings, f'mcp_{args.domain}_url'))
    app = build_server(args.domain, settings)
    uvicorn.run(app, host=endpoint.hostname, port=endpoint.port or 80, access_log=False)


if __name__ == '__main__':
    main()
