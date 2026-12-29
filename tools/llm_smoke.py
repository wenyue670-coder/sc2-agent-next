"""Smoke-test the LLM-backed intent router with a real API key.

Usage:
    set OPENAI_API_KEY=sk-...
    set OPENAI_BASE_URL=https://api.openai.com/v1   # optional
    set LLM_MODEL=gpt-4o-mini                        # optional
    python tools/llm_smoke.py "把 min_marines 改成 8"
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from agent import IntentRouter, NoThinkLLMParser, OpenAICompatibleLLMClient  # noqa: E402


def main() -> None:
    if not os.environ.get("OPENAI_API_KEY"):
        print("OPENAI_API_KEY is not set.")
        print("Example:")
        print("  set OPENAI_API_KEY=sk-...")
        print("  set OPENAI_BASE_URL=https://api.openai.com/v1")
        print("  set LLM_MODEL=gpt-4o-mini")
        print('  python tools/llm_smoke.py "把 min_marines 改成 8"')
        raise SystemExit(1)

    parser = argparse.ArgumentParser()
    parser.add_argument("--force-llm", action="store_true", help="skip local rules and force LLM inference")
    parser.add_argument("message", nargs="*", default=["把 min_marines 改成 8"])
    args = parser.parse_args()
    message = " ".join(args.message) or "把 min_marines 改成 8"

    client = OpenAICompatibleLLMClient()
    llm_parser = NoThinkLLMParser(llm_client=client)
    router = IntentRouter(llm_parser=llm_parser)

    print(f"Message: {message}")
    try:
        result = llm_parser.parse_with_llm(message) if args.force_llm else router.route(message)
    except httpx.HTTPStatusError as exc:
        print(f"HTTP {exc.response.status_code} error from {exc.request.url}")
        print(exc.response.text)
        if exc.response.status_code == 401:
            print("\nTips:")
            print("  - Check OPENAI_API_KEY is correct and has no extra spaces/quotes.")
            print("  - If using a proxy/gateway, set OPENAI_BASE_URL to its /v1 endpoint.")
            print("  - Check the model name in LLM_MODEL is available to this key.")
        raise SystemExit(1) from None
    print("Result:")
    print(result)


if __name__ == "__main__":
    main()
