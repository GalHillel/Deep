"""
deep.commands.ai_cmd
~~~~~~~~~~~~~~~~~~~~
Deep ``ai`` command: suggestions from fixed rules.
"""

from __future__ import annotations

import sys

from deep.ai.assistant import Assistant
from deep.core.errors import DeepCLIException, DeepError
from deep.core.repository import find_repo


def run(args) -> None:
    try:
        assistant = Assistant(find_repo())
        action = args.ai_command
        if action == "review":
            result = assistant.review()
        elif action == "branch-name":
            result = assistant.branch_name(args.description or args.target or "")
        elif action == "predict-merge":
            result = assistant.predict_merge(args.source or "HEAD", args.branch or args.target or "main")
        else:
            result = assistant.commit_message()
    except (FileNotFoundError, ValueError, DeepError) as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    if result is None:
        print("Deep: nothing is staged, so there is nothing to describe.", file=sys.stderr)
        raise DeepCLIException(1)
    print(result.text)
    for detail in result.details:
        print(f"  {detail}")
