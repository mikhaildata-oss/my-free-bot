"""Экспорт OpenAPI-контракта приложения в openapi.yaml и проверка актуальности.

Зачем отдельный YAML, если FastAPI отдаёт /openapi.json:
  * контракт попадает в git и его видно в ревью (изменение API = diff в YAML);
  * внешние потребители (Swagger UI, Postman, генераторы клиентов) работают
    без запущенного сервиса;
  * тест сверяет YAML с фактической схемой и ловит расхождение.

Использование:
    python -m scripts.export_openapi            # перезаписать openapi.yaml
    python -m scripts.export_openapi --check    # проверить, что файл актуален (для CI)
"""

import json
import sys
from pathlib import Path
from typing import Any, Dict

import yaml

from main import app

CONTRACT_PATH = Path(__file__).resolve().parent.parent / "openapi.yaml"


def build_schema() -> Dict[str, Any]:
    """Схема из приложения — через JSON, чтобы получить чистые dict/list без моделей pydantic."""
    return json.loads(json.dumps(app.openapi()))


def render() -> str:
    return yaml.safe_dump(
        build_schema(),
        allow_unicode=True,
        sort_keys=False,
        width=100,
    )


def main() -> int:
    if "--check" in sys.argv:
        if not CONTRACT_PATH.exists():
            print(f"❌ {CONTRACT_PATH.name} отсутствует — запусти python -m scripts.export_openapi")
            return 1
        if CONTRACT_PATH.read_text(encoding="utf-8") != render():
            print(
                "❌ openapi.yaml расходится с приложением — "
                "запусти python -m scripts.export_openapi и закоммить результат"
            )
            return 1
        print("✅ openapi.yaml соответствует приложению")
        return 0

    CONTRACT_PATH.write_text(render(), encoding="utf-8")
    print(f"✅ записан {CONTRACT_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
