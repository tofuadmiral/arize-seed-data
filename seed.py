#!/usr/bin/env python3
"""Seed an Arize space with a dataset and a set of experiments via the REST API.

Standard library only. Usage:

    cp .env.example .env   # then fill in the values
    python3 seed.py
"""

import argparse
import json
import os
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from data import EXAMPLES, EXPERIMENTS

ROOT = Path(__file__).parent
PLACEHOLDER_PREFIX = "your-"


def load_env(path):
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def require(name):
    value = os.environ.get(name, "")
    if not value or value.startswith(PLACEHOLDER_PREFIX):
        sys.exit(f"{name} is not set. Copy .env.example to .env and fill it in.")
    return value


class Client:
    def __init__(self, host, api_key):
        self.host = host.rstrip("/")
        self.api_key = api_key

    def request(self, method, path, body=None, query=None):
        url = f"{self.host}{path}"
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.api_key}")
        req.add_header("Content-Type", "application/json")
        for attempt in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    return json.loads(resp.read() or b"{}")
            except urllib.error.HTTPError as err:
                detail = err.read().decode(errors="replace")
                if err.code == 429 and attempt < 3:
                    time.sleep(2**attempt)
                    continue
                sys.exit(f"{method} {path} failed with {err.code}: {detail}")
            except urllib.error.URLError as err:
                sys.exit(f"Could not reach {self.host}: {err.reason}")


def list_examples(client, dataset_id):
    examples, cursor = [], None
    while True:
        query = {"limit": 100}
        if cursor:
            query["cursor"] = cursor
        page = client.request("GET", f"/v2/datasets/{dataset_id}/examples", query=query)
        examples.extend(page["examples"])
        pagination = page.get("pagination", {})
        if not pagination.get("has_more"):
            return examples
        cursor = pagination["next_cursor"]


def partial_answer(expected):
    first_sentence = expected.split(". ")[0].rstrip(".")
    return f"{first_sentence}. For anything beyond that, please contact our support team."


def assign_outcomes(experiment, rng):
    by_category = {}
    for example in EXAMPLES:
        by_category.setdefault(example["category"], []).append(example["case_id"])
    outcomes = {}
    for category, case_ids in by_category.items():
        quality = experiment["quality"].get(category, experiment["quality"]["default"])
        correct = int(quality["correct"] * len(case_ids) + 0.5)
        partial = min(int(quality["partial"] * len(case_ids) + 0.5), len(case_ids) - correct)
        shuffled = rng.sample(case_ids, len(case_ids))
        for i, case_id in enumerate(shuffled):
            outcomes[case_id] = "correct" if i < correct else "partial" if i < correct + partial else "incorrect"
    return outcomes


def build_runs(experiment, example_ids, rng):
    runs = []
    tone_rng = random.Random(experiment["name"])
    outcomes = assign_outcomes(experiment, rng)
    for example in EXAMPLES:
        outcome = outcomes[example["case_id"]]
        if outcome == "correct":
            output, label, score = example["expected_answer"], "correct", 1.0
            explanation = "The response matches the reference answer and policy."
        elif outcome == "partial":
            output, label, score = partial_answer(example["expected_answer"]), "partially_correct", 0.5
            explanation = "The response is accurate but omits details the customer needs."
        else:
            output, label, score = example["wrong_answer"], "incorrect", 0.0
            explanation = "The response contradicts the reference answer."

        prompt_tokens = experiment["prompt_tokens"] + len(example["question"]) // 4
        completion_tokens = max(8, len(output) // 4)
        latency_ms = int(rng.gauss(experiment["latency_ms"], experiment["latency_ms"] * 0.25))
        if example["difficulty"] == "hard":
            latency_ms = int(latency_ms * 1.6)

        prompt_cost = prompt_tokens * experiment["input_cost"]
        completion_cost = completion_tokens * experiment["output_cost"]

        grounded = label != "incorrect"
        friendly, neutral = experiment["tone"]
        tone_roll = tone_rng.random()
        if tone_roll < friendly:
            tone, tone_score = "friendly", 1.0
            tone_explanation = "Warm and courteous, and acknowledges the customer's situation."
        elif tone_roll < friendly + neutral:
            tone, tone_score = "neutral", 0.5
            tone_explanation = "Polite but impersonal."
        else:
            tone, tone_score = "curt", 0.0
            tone_explanation = "Abrupt, with no acknowledgement of the customer's situation."

        # latency (ms), token_count (total) and total_cost (USD) are the run
        # columns Arize aggregates into experiment-level metrics.
        runs.append(
            {
                "example_id": example_ids[example["case_id"]],
                "output": output,
                "model": experiment["model"],
                "prompt_version": experiment["prompt_version"],
                "temperature": experiment["temperature"],
                "execution_status": "COMPLETED",
                "latency": max(120, latency_ms),
                "token_count": prompt_tokens + completion_tokens,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "total_cost": round(prompt_cost + completion_cost, 6),
                "prompt_cost": round(prompt_cost, 6),
                "completion_cost": round(completion_cost, 6),
                "eval.correctness.label": label,
                "eval.correctness.score": score,
                "eval.correctness.explanation": explanation,
                "eval.groundedness.label": "grounded" if grounded else "ungrounded",
                "eval.groundedness.score": 1.0 if grounded else 0.0,
                "eval.groundedness.explanation": (
                    "Every claim is supported by the store policy."
                    if grounded
                    else "The response states policy details that are not in the store policy."
                ),
                "eval.tone.label": tone,
                "eval.tone.score": tone_score,
                "eval.tone.explanation": tone_explanation,
            }
        )
    return runs


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="print the payloads without calling the API")
    parser.add_argument("--suffix", default=time.strftime("%m%d-%H%M"), help="suffix that keeps names unique")
    args = parser.parse_args()

    load_env(ROOT / ".env")
    dataset_name = f"support-assistant-{args.suffix}"
    rng = random.Random(7)

    if args.dry_run:
        example_ids = {e["case_id"]: f"example-{e['case_id']}" for e in EXAMPLES}
        print(json.dumps({"name": dataset_name, "examples": EXAMPLES[:2]}, indent=2))
        for experiment in EXPERIMENTS:
            runs = build_runs(experiment, example_ids, rng)
            print(json.dumps({"name": experiment["name"], "experiment_runs": runs[:2]}, indent=2))
        print(f"\n{len(EXAMPLES)} examples, {len(EXPERIMENTS)} experiments. Nothing was sent.")
        return

    client = Client(os.environ.get("ARIZE_API_HOST") or "https://api.arize.com", require("ARIZE_API_KEY"))
    space_id = require("ARIZE_SPACE_ID")

    dataset = client.request(
        "POST", "/v2/datasets", {"name": dataset_name, "space_id": space_id, "examples": EXAMPLES}
    )
    print(f"Created dataset {dataset_name} ({dataset['id']}) with {len(EXAMPLES)} examples")

    example_ids = {e["case_id"]: e["id"] for e in list_examples(client, dataset["id"])}
    missing = [e["case_id"] for e in EXAMPLES if e["case_id"] not in example_ids]
    if missing:
        sys.exit(f"Dataset is missing examples after creation: {missing}")

    for experiment in EXPERIMENTS:
        created = client.request(
            "POST",
            "/v2/experiments",
            {
                "name": experiment["name"],
                "dataset_id": dataset["id"],
                "experiment_runs": build_runs(experiment, example_ids, rng),
            },
        )
        print(f"Created experiment {experiment['name']} ({created['id']})")

    print("\nDone. Open your space in Arize and look under Datasets & Experiments.")


if __name__ == "__main__":
    main()
