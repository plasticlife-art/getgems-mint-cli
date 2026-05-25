# Getgems Mint CLI

A small Python CLI for batch minting NFTs through the Getgems Minting API, with safe reruns via a state file.

## Setup

1. Create `.env` from the template:

```bash
cp .env.example .env
```

2. Fill in these variables:

- `GETGEMS_HOST`
- `GETGEMS_COLLECTION_ADDRESS`
- `GETGEMS_AUTHORIZATION`
- `NFT_OWNER_ADDRESS`

3. Check the minting wallet balance:

```bash
python3 -m getgems_mint balance
```

## Commands

Check the balance:

```bash
python3 -m getgems_mint balance
```

Mint 100 NFTs:

```bash
python3 -m getgems_mint mint \
  --count 100 \
  --name "My NFT" \
  --description "My NFT description" \
  --image "https://example.com/nft-image.png" \
  --request-prefix "my-drop-001"
```

Mint without name numbering:

```bash
python3 -m getgems_mint mint \
  --count 10 \
  --name "My NFT" \
  --description "My NFT description" \
  --image "https://example.com/nft-image.png" \
  --request-prefix "my-drop-plain" \
  --no-numbering
```

Continue numbering in a separate run:

```bash
python3 -m getgems_mint mint \
  --count 1 \
  --name "My NFT" \
  --description "My NFT description" \
  --image "https://example.com/nft-image.png" \
  --request-prefix "my-drop-001" \
  --start-index 2
```

Refresh statuses from the state file:

```bash
python3 -m getgems_mint status --state-file mint-state.json
```

## Notes

- Do not store the token in the repository. If the token has already been exposed, reissue it in Getgems.
- One mint costs about `~0.023 TON`, so for `100` NFTs you should keep a reserve balance of around `2.5-3 TON`.
- The script saves state to `mint-state.json` and skips already submitted `requestId` values on reruns.
- `--start-index` sets the first NFT number in the batch. By default it is `1`; with `--start-index 2`, it will create `requestId ...-2` and the name `... #2`.
- For `attributes`, you can pass a JSON file containing an array of objects via `--attributes-file`.
