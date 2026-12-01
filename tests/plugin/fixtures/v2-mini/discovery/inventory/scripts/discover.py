import client


def main(ctx):
    return {"summary": {"widgets": len(client.list_widgets())}}
