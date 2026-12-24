from app.mcp_servers.common import create_business_server


def create_server(settings, store, audit, business, workflow):
    return create_business_server('billing', settings, store, audit, business, workflow)
