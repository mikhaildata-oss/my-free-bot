"""Контрактные тесты API: YAML-контракт обязан совпадать с приложением.

Если тест упал — значит изменения в эндпоинтах не зафиксированы в openapi.yaml:
    python -m scripts.export_openapi
"""

import pytest

from main import VERSION, app
from scripts.export_openapi import CONTRACT_PATH, build_schema, render

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}


@pytest.fixture(scope="module")
def schema() -> dict:
    return build_schema()


def test_contract_file_exists_and_is_up_to_date():
    assert CONTRACT_PATH.exists(), "openapi.yaml отсутствует в репозитории"

    if CONTRACT_PATH.read_text(encoding="utf-8") != render():
        pytest.fail(
            "openapi.yaml расходится с приложением. "
            "Запусти: python -m scripts.export_openapi"
        )


def test_contract_declares_expected_endpoints(schema):
    paths = schema["paths"]

    assert set(paths["/"]) == {"get"}
    assert set(paths["/health"]) == {"get", "head"}
    assert set(paths["/webhook"]) == {"post"}
    assert set(paths["/health/deep"]) == {"get"}


def test_contract_documents_every_operation(schema):
    """Swagger без описаний бесполезен: у каждой операции должны быть summary и tags."""
    for path, operations in schema["paths"].items():
        for method, operation in operations.items():
            if method not in HTTP_METHODS:
                continue
            assert operation.get("summary"), f"{method.upper()} {path}: нет summary"
            assert operation.get("description"), f"{method.upper()} {path}: нет description"
            assert operation.get("tags"), f"{method.upper()} {path}: нет tags"


def test_deep_health_documents_degraded_state(schema):
    responses = schema["paths"]["/health/deep"]["get"]["responses"]

    assert {"200", "503"} <= set(responses)


def test_webhook_documents_all_response_codes(schema):
    responses = schema["paths"]["/webhook"]["post"]["responses"]

    assert {"200", "400", "403", "503"} <= set(responses)


def test_contract_version_matches_application(schema):
    assert schema["info"]["version"] == VERSION
    assert schema["info"]["title"] == "My Free Bot"


def test_contract_has_no_leftover_deprecated_startup_events(schema):
    """Страховка от возврата к устаревшему API FastAPI."""
    assert "callbacks" not in schema
    assert app.router.on_startup == []
