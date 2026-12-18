"""Settings read from the environment.

Secrets live in a .env file in the repo's top folder, which git ignores.
Copy .env.example to .env and put your key in it.
"""

import os

from dotenv import load_dotenv

load_dotenv()


def openrouter_api_key() -> str:
    """Return OPENROUTER_API_KEY, or raise if it is not set."""
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set. Copy .env.example to .env "
            "and put your OpenRouter key in it."
        )
    return key
