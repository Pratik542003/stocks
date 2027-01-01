"""Write the API's OpenAPI schema for the frontend's type generator.

    python -m scripts.export_openapi                      # writes ../frontend/openapi.json
    python -m scripts.export_openapi path/to/openapi.json

Then, in the frontend directory: `npm run gen:api` regenerates src/api/schema.d.ts.
"""

import json
import sys
from pathlib import Path

from app.main import create_app


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2] / "frontend" / "openapi.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(create_app().openapi(), indent=1), encoding="utf-8")
    print(f"wrote {target}")


if __name__ == "__main__":
    main()
