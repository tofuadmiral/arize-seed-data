# arize-seed-data

Seeds an Arize space with a dataset and four experiments through the [Arize REST API](https://arize.com/docs/ax/rest-reference). Takes about a minute.

The data is a support assistant for a fictional online furniture store: 30 customer questions with reference answers, and four experiments that answer them with different prompts and models. Each run carries its output, latency, token count, cost and three evals (correctness, groundedness, tone).

## Setup

You need Python 3.9 or later. There is nothing to install.

1. Copy the env file and fill in your own values:

   ```bash
   cp .env.example .env
   ```

   | Variable | Where to find it |
   | --- | --- |
   | `ARIZE_API_KEY` | Settings > API Keys |
   | `ARIZE_SPACE_ID` | Settings > Space Settings |
   | `ARIZE_API_HOST` | Leave the default unless your account is on a regional instance |

2. Run the seed:

   ```bash
   python3 seed.py
   ```

3. Open your space in Arize and go to Datasets & Experiments.

## Options

- `python3 seed.py --dry-run` prints sample payloads without calling the API.
- `python3 seed.py --suffix demo` sets the suffix on the dataset name. Dataset names must be unique in a space, so the default suffix is a timestamp and the script is safe to run more than once.

## Troubleshooting

- `401`: the API key is wrong or was revoked.
- `403` or `404` on dataset creation: the space ID is wrong, or the key cannot write to that space.
- `409`: a dataset with that name already exists. Run again with a different `--suffix`.
