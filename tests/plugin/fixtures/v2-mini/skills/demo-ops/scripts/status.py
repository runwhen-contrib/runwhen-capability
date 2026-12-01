import client


def main(ctx):
    return {"state": client.status()}
