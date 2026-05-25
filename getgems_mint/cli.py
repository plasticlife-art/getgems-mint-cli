from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from .client import ApiResponseError, GetgemsClient, GetgemsError, RetryableRequestError
from .env import load_dotenv
from .state import load_state, save_state


def positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("value must be a positive integer")
    return parsed


def non_negative_float(value: str) -> float:
    parsed = float(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("value must be non-negative")
    return parsed


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Batch mint NFTs with Getgems Minting API")
    subparsers = parser.add_subparsers(dest="command", required=True)

    balance_parser = subparsers.add_parser("balance", help="Check the collection minting wallet balance")
    balance_parser.set_defaults(handler=handle_balance)

    mint_parser = subparsers.add_parser("mint", help="Mint a batch of NFTs")
    mint_parser.add_argument("--count", type=positive_int, required=True, help="How many NFTs to mint")
    mint_parser.add_argument("--name", required=True, help="Base NFT name")
    mint_parser.add_argument("--description", required=True, help="NFT description")
    mint_parser.add_argument("--image", required=True, help="NFT image URL")
    mint_parser.add_argument("--request-prefix", default=f"mint-{int(time.time())}", help="Request ID prefix")
    mint_parser.add_argument("--attributes-file", help="Path to JSON file with attributes array")
    mint_parser.add_argument("--no-numbering", action="store_true", help="Do not append #N to the name")
    mint_parser.add_argument(
        "--start-index",
        type=positive_int,
        default=1,
        help="Starting NFT number for request IDs and NFT numbering",
    )
    mint_parser.add_argument("--delay-ms", type=positive_int, default=500, help="Delay between mint requests")
    mint_parser.add_argument(
        "--status-delay-s",
        type=non_negative_float,
        default=6.0,
        help="Delay between status checks",
    )
    mint_parser.add_argument(
        "--state-file",
        default="mint-state.json",
        help="Path to JSON file with mint progress",
    )
    mint_parser.set_defaults(handler=handle_mint)

    status_parser = subparsers.add_parser("status", help="Refresh statuses from the saved state file")
    status_parser.add_argument("--request-prefix", help="Refresh only items whose requestId starts with this prefix")
    status_parser.add_argument(
        "--status-delay-s",
        type=non_negative_float,
        default=6.0,
        help="Delay between status checks",
    )
    status_parser.add_argument(
        "--state-file",
        default="mint-state.json",
        help="Path to JSON file with mint progress",
    )
    status_parser.set_defaults(handler=handle_status)

    return parser.parse_args(argv)


def validate_address(value: str, *, env_name: str) -> str:
    if not value or not value.startswith(("EQ", "UQ")):
        raise GetgemsError(f"{env_name} must start with EQ or UQ")
    return value


def required_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise GetgemsError(f"Missing required environment variable: {name}")
    return value


def build_client() -> tuple[GetgemsClient, str]:
    load_dotenv()
    host = required_env("GETGEMS_HOST")
    collection_address = required_env("GETGEMS_COLLECTION_ADDRESS")
    authorization = required_env("GETGEMS_AUTHORIZATION")
    owner_address = validate_address(required_env("NFT_OWNER_ADDRESS"), env_name="NFT_OWNER_ADDRESS")
    client = GetgemsClient(
        host=host,
        collection_address=collection_address,
        authorization=authorization,
    )
    return client, owner_address


def read_attributes(path: str | None) -> list[dict[str, Any]]:
    if not path:
        return []
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise GetgemsError("Attributes file must contain a JSON array")
    return raw


def format_name(base_name: str, index: int, numbering: bool) -> str:
    if numbering:
        return f"{base_name} #{index}"
    return base_name


def build_mint_payload(
    *,
    request_id: str,
    owner_address: str,
    name: str,
    description: str,
    image: str,
    attributes: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "requestId": request_id,
        "ownerAddress": owner_address,
        "name": name,
        "description": description,
        "image": image,
        "attributes": attributes,
    }


def summarize_items(items: list[dict[str, Any]]) -> str:
    ready = sum(1 for item in items if item.get("status") == "ready")
    in_queue = sum(1 for item in items if item.get("status") == "in_queue")
    failed = sum(1 for item in items if item.get("status") not in (None, "ready", "in_queue"))
    return f"Ready: {ready} | In queue: {in_queue} | Failed: {failed}"


def handle_balance(args: argparse.Namespace) -> int:
    del args
    client, _owner_address = build_client()
    balance = client.wallet_balance()
    print(json.dumps(balance, indent=2, ensure_ascii=False))
    return 0


def handle_mint(args: argparse.Namespace) -> int:
    client, owner_address = build_client()
    attributes = read_attributes(args.attributes_file)
    defaults = {
        "collectionAddress": client.collection_address,
        "requestPrefix": args.request_prefix,
        "parameters": {
            "count": args.count,
            "name": args.name,
            "description": args.description,
            "image": args.image,
            "numbering": not args.no_numbering,
            "startIndex": args.start_index,
        },
    }
    state = load_state(args.state_file, defaults=defaults)
    print(f"Collection: {client.collection_address}")
    print(f"Owner: {owner_address}")
    print(f"Count: {args.count}")
    print(f"Request prefix: {args.request_prefix}")
    print(f"Start index: {args.start_index}")

    for local_index in range(args.count):
        item_index = args.start_index + local_index
        request_id = f"{args.request_prefix}-{item_index}"
        existing = next((item for item in state["items"] if item.get("requestId") == request_id), None)
        if existing:
            print(f"[{local_index + 1}/{args.count}] already requested: {request_id}")
            continue

        nft_name = format_name(args.name, item_index, numbering=not args.no_numbering)
        payload = build_mint_payload(
            request_id=request_id,
            owner_address=owner_address,
            name=nft_name,
            description=args.description,
            image=args.image,
            attributes=attributes,
        )
        print(f"[{local_index + 1}/{args.count}] creating NFT: {request_id}")
        try:
            response = client.mint(payload)
        except RetryableRequestError as exc:
            print(f"Retry-safe failure for {request_id}: {exc}", file=sys.stderr)
            save_state(args.state_file, state)
            return 1
        except ApiResponseError as exc:
            print(f"Mint failed for {request_id}: {exc}", file=sys.stderr)
            save_state(args.state_file, state)
            return 1

        state["items"].append(
            {
                "requestId": request_id,
                "localIndex": local_index,
                "itemIndex": item_index,
                "status": response.get("status"),
                "nftAddress": response.get("address"),
                "url": response.get("url"),
                "raw": response,
            }
        )
        save_state(args.state_file, state)
        print(f"  status: {response.get('status')}")
        print(f"  address: {response.get('address')}")
        print(f"  url: {response.get('url')}")
        time.sleep(args.delay_ms / 1000)

    print("All mint requests sent.")
    return refresh_statuses(client, state, args.state_file, args.status_delay_s)


def handle_status(args: argparse.Namespace) -> int:
    client, _owner_address = build_client()
    state = load_state(args.state_file, defaults={"collectionAddress": client.collection_address})
    if not state["items"]:
        raise GetgemsError("State file has no items to refresh")
    return refresh_statuses(
        client,
        state,
        args.state_file,
        args.status_delay_s,
        request_prefix=args.request_prefix,
    )


def refresh_statuses(
    client: GetgemsClient,
    state: dict[str, Any],
    state_file: str,
    status_delay_s: float,
    request_prefix: str | None = None,
) -> int:
    print("Refreshing statuses...")
    filtered_items = [
        item for item in state["items"] if not request_prefix or item.get("requestId", "").startswith(request_prefix)
    ]
    if not filtered_items:
        raise GetgemsError("No state entries matched the requested prefix")

    for item in filtered_items:
        request_id = item["requestId"]
        try:
            status = client.status(request_id)
        except RetryableRequestError as exc:
            print(f"Retry-safe status failure for {request_id}: {exc}", file=sys.stderr)
            continue
        except ApiResponseError as exc:
            print(f"Status failed for {request_id}: {exc}", file=sys.stderr)
            item["status"] = "failed"
            item["statusError"] = str(exc)
            save_state(state_file, state)
            continue

        item["status"] = status.get("status")
        item["nftAddress"] = status.get("address")
        item["url"] = status.get("url")
        item["rawStatus"] = status
        print(f"{request_id}: {status.get('status')} {status.get('address') or ''}".rstrip())
        save_state(state_file, state)
        time.sleep(status_delay_s)

    print(summarize_items(filtered_items))
    print(f"State saved to {state_file}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return args.handler(args)
    except GetgemsError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
