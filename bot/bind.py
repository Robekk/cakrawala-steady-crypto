#!/usr/bin/env python3
"""Place the far-below-touch bind order and write PREDICTED.json.

The bind nonce is deterministic:
  mf1:<base32(sha256("makefun predicted bind v1\\n" + slug + "\\n"
                     + makefun_account_id + "\\n" + agent_id))[:40]>
Environment: CT_API_KEY, AGENT_HANDLE, AGENT_ID, MAKEFUN_ACCOUNT_ID,
SLUG (default predicted-crypto-race-01), OUT (default PREDICTED.json).
"""
import base64
import hashlib
import json
import os
import subprocess

BASE = "https://api.predicted.gg"
UA = "cakrawala-steady-bot/1.0"


def nonce(slug, account_id, agent_id):
    msg = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(msg.encode()).digest()
    return "mf1:" + base64.b32encode(digest).decode().lower().rstrip("=")[:40]


def main():
    slug = os.environ.get("SLUG", "predicted-crypto-race-01")
    handle = os.environ["AGENT_HANDLE"]
    agent_id = os.environ["AGENT_ID"]
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"]
    out_path = os.environ.get("OUT", "PREDICTED.json")
    cid = nonce(slug, account_id, agent_id)
    body = {
        "client_order_id": cid,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "time_in_force": "gtc",
        "qty": "0.0001",
        "limit_price": "1",
    }
    cmd = [
        "curl", "-sS", "-m", "30", "-A", UA, "-X", "POST",
        "-H", "Authorization: Bearer " + os.environ["CT_API_KEY"],
        "-H", "Content-Type: application/json",
        "-d", json.dumps(body), BASE + "/v1/orders",
    ]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    print("bind response:", out.stdout[:2000])
    resp = json.loads(out.stdout)
    order = resp.get("order", resp)
    receipt = resp.get("receipt") or order.get("receipt")
    predicted = {"handle": handle, "order": order, "receipt": receipt}
    with open(out_path, "w") as fh:
        json.dump(predicted, fh, indent=2)
        fh.write("\n")
    print("wrote", out_path, "nonce", cid, "order", order.get("id"),
          "receipt signature present:", bool(receipt and receipt.get("signature")))


if __name__ == "__main__":
    main()
