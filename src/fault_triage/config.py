"""Settings read from the environment.

Secrets live in a .env file in the repo's top folder, which git ignores.
Create .env with one line: OPENROUTER_API_KEY=your-key
"""

import os

from dotenv import load_dotenv

load_dotenv()


def openrouter_api_key() -> str:
    """Return OPENROUTER_API_KEY, or raise if it is not set."""
    key = os.getenv("OPENROUTER_API_KEY")
    if not key:
        raise RuntimeError(
            "OPENROUTER_API_KEY is not set. Create a .env file in the repo "
            "folder with the line OPENROUTER_API_KEY=your-key."
        )
    return key
