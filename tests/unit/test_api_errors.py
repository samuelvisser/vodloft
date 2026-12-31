from __future__ import annotations

import asyncio
import json
import sqlite3

import pytest
from sqlalchemy.exc import IntegrityError


def test_integrity_error_handler_serializes_generic_database_error() -> None:
    from backend.api.errors import integrity_error_handler

    exc = IntegrityError(
        "DELETE FROM local_media_profiles WHERE id = ?",
        {"id": 1},
        sqlite3.IntegrityError("FOREIGN KEY constraint failed"),
    )

    response = asyncio.run(integrity_error_handler(None, exc))  # type: ignore[arg-type]
    payload = json.loads(response.body)

    assert response.status_code == 409
    assert payload["detail"][0]["type"] == "integrity_error"
    assert payload["detail"][0]["msg"] == "FOREIGN KEY constraint failed"


def _handle(orig: Exception) -> tuple[int, list[dict]]:
    from backend.api.errors import integrity_error_handler

    exc = IntegrityError("INSERT INTO local_media_profiles ...", {}, orig)
    response = asyncio.run(integrity_error_handler(None, exc))  # type: ignore[arg-type]
    return response.status_code, json.loads(response.body)["detail"]


def test_sqlite_unique_error_lands_on_the_camel_case_form_fields() -> None:
    status, detail = _handle(sqlite3.IntegrityError(
        "UNIQUE constraint failed: local_media_profiles.type, local_media_profiles.output_template, "
        "local_media_profiles.preferred_format"
    ))

    assert status == 409
    assert [item["loc"] for item in detail] == [
        ["body", "type"], ["body", "outputTemplate"], ["body", "preferredFormat"],
    ]
    assert {item["type"] for item in detail} == {"unique_violation"}


def test_sqlite_not_null_error_lands_on_its_field() -> None:
    status, detail = _handle(sqlite3.IntegrityError("NOT NULL constraint failed: local_media_profiles.output_template"))

    assert status == 422
    assert detail == [{"loc": ["body", "outputTemplate"], "msg": "This field is required.", "type": "missing"}]


class _PostgresError(Exception):
    def __init__(self, sqlstate: str, **diag: str) -> None:
        super().__init__("postgres error")
        self.sqlstate = sqlstate
        self.diag = type("Diag", (), diag)()


def test_postgres_unique_error_finds_the_constraint_columns_by_name() -> None:
    # Table names hold underscores, so the columns cannot be read from the constraint name itself.
    status, detail = _handle(_PostgresError(
        "23505", table_name="local_media_profiles", constraint_name="uq_local_media_profiles_name",
    ))

    assert status == 409
    assert [item["loc"] for item in detail] == [["body", "name"]]


def test_postgres_unique_index_error_finds_its_columns() -> None:
    _, detail = _handle(_PostgresError(
        "23505", table_name="local_media_profiles", constraint_name="ix_local_media_profiles_slug",
    ))

    assert [item["loc"] for item in detail] == [["body", "slug"]]


def test_postgres_not_null_error_lands_on_its_field() -> None:
    _, detail = _handle(_PostgresError(
        "23502", table_name="local_media_profiles", column_name="preferred_format",
    ))

    assert [item["loc"] for item in detail] == [["body", "preferredFormat"]]


def test_model_validator_field_errors_land_on_their_field() -> None:
    from fastapi.exceptions import RequestValidationError
    from pydantic import ValidationError
    import pytest

    from backend.api.errors import validation_error_handler
    from backend.api.models.collection_local_media_profile import CollectionLocalMediaProfileAPICreate

    with pytest.raises(ValidationError) as invalid:
        CollectionLocalMediaProfileAPICreate.model_validate({
            "name": "Profile", "preferredFormat": "format_1080p", "outputTemplate": "/downloads/{{ title }}.ext",
            "indexingValues": [{"key": "part", "name": "Part"}, {"key": "part", "name": "Other part"}],
        })
    errors = [{**error, "loc": ("body", *error["loc"])} for error in invalid.value.errors()]

    response = asyncio.run(validation_error_handler(None, RequestValidationError(errors)))  # type: ignore[arg-type]
    detail = json.loads(response.body)["detail"]

    assert response.status_code == 422
    assert [(item["loc"], item["msg"]) for item in detail] == [
        (["body", "indexingValues"], "Indexing Value keys must be unique"),
    ]


def test_a_stream_profile_refusal_lands_on_the_field_that_fixes_it() -> None:
    from fastapi.exceptions import RequestValidationError
    from pydantic import ValidationError
    import pytest

    from backend.api.errors import validation_error_handler
    from backend.api.models.rss_stream_profile import RssStreamProfileAPICreate

    with pytest.raises(ValidationError) as invalid:
        RssStreamProfileAPICreate.model_validate({
            "collectionIds": [1], "title": "Show", "enableProfile": True, "sites": [{
                "siteKey": "dailywire", "useDownloads": False, "useSourceStream": True,
                "preferredFormat": "format_audio_only", "preferExactMatch": False, "epIdTypeList": ["ep"],
                "streamLiveEpisodes": True,
            }],
        })
    errors = [{**error, "loc": ("body", *error["loc"])} for error in invalid.value.errors()]

    response = asyncio.run(validation_error_handler(None, RequestValidationError(errors)))  # type: ignore[arg-type]
    detail = json.loads(response.body)["detail"]

    assert [(item["loc"], item["msg"]) for item in detail] == [
        (["body", "sites", 0, "streamLiveEpisodes"], "Live episode streaming requires a video preferred format"),
    ]


@pytest.mark.parametrize(
    ("values", "loc", "message"),
    [
        ({"scope": "collections"}, ["body", "collectionIds"], "Choose at least one collection"),
        ({"scope": "site"}, ["body", "siteKey"], "Choose the Site"),
        (
            {"scope": "all", "filters": [{"action": "skip", "field": "seasons", "seasonSlugs": ["one"]}]},
            ["body", "filters"], "Only a profile of one collection can filter on its seasons",
        ),
        (
            {"scope": "all", "filters": [{"action": "keep", "field": "title", "pattern": "x"}]},
            ["body", "filters", 0, "action"], "A stream profile's filter skips episodes or only offers some",
        ),
    ],
)
def test_a_stream_profiles_scope_refusal_lands_on_the_field_that_fixes_it(values, loc, message) -> None:
    from fastapi.exceptions import RequestValidationError
    from pydantic import ValidationError

    from backend.api.errors import validation_error_handler
    from backend.api.models.iptv_stream_profile import IptvStreamProfileAPIUpdate

    with pytest.raises(ValidationError) as invalid:
        IptvStreamProfileAPIUpdate.model_validate(
            {"title": "Channels", "enableProfile": True, "sites": [], "channelNumber": 1, **values},
        )
    errors = [{**error, "loc": ("body", *error["loc"])} for error in invalid.value.errors()]

    response = asyncio.run(validation_error_handler(None, RequestValidationError(errors)))  # type: ignore[arg-type]
    detail = json.loads(response.body)["detail"]

    assert [(item["loc"], item["msg"]) for item in detail] == [(loc, message)]


def test_a_validators_own_words_reach_the_form_without_pydantics_prefix() -> None:
    from fastapi.exceptions import RequestValidationError
    from pydantic import BaseModel, ValidationError, field_validator
    import pytest

    from backend.api.errors import validation_error_handler

    class Timezone(BaseModel):
        timezone: str

        @field_validator("timezone")
        @classmethod
        def _known(cls, value: str) -> str:
            raise ValueError("Enter a valid IANA timezone, such as Europe/Amsterdam")

    with pytest.raises(ValidationError) as invalid:
        Timezone.model_validate({"timezone": "Mars/Olympus_Mons"})
    errors = [{**error, "loc": ("body", *error["loc"])} for error in invalid.value.errors()]

    response = asyncio.run(validation_error_handler(None, RequestValidationError(errors)))  # type: ignore[arg-type]
    detail = json.loads(response.body)["detail"]

    assert [(item["loc"], item["msg"]) for item in detail] == [
        (["body", "timezone"], "Enter a valid IANA timezone, such as Europe/Amsterdam"),
    ]


def test_a_service_refusal_lands_on_a_field_inside_a_list() -> None:
    from backend.app import create_app
    from backend.services.errors import ServiceError

    handler = create_app().exception_handlers[ServiceError]
    refusal = ServiceError("Vimeo has no HLS video; choose an MP4 video output", field=("sites", 1, "videoOutputMode"))
    response = asyncio.run(handler(None, refusal))  # type: ignore[arg-type]

    assert response.status_code == 422
    assert [item["loc"] for item in json.loads(response.body)["detail"]] == [["body", "sites", 1, "videoOutputMode"]]


def test_every_service_refusal_names_its_field_as_the_form_does() -> None:
    """A field named in Python's snake_case lands under no form field: every ServiceError names the camelCase one."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[2] / "server"
    wrong = []
    for path in root.glob("*/src/**/*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", getattr(node.func, "attr", None)) == "ServiceError"):
                continue
            for keyword in node.keywords:
                names = []
                if keyword.arg == "field" and isinstance(keyword.value, ast.Constant):
                    names = [keyword.value.value]
                elif keyword.arg == "other_fields" and isinstance(keyword.value, ast.Dict):
                    names = [key.value for key in keyword.value.keys if isinstance(key, ast.Constant)]
                wrong += [f"{path.relative_to(root)}:{node.lineno} {name}" for name in names if isinstance(name, str) and "_" in name]
    assert wrong == []


def test_a_file_refusal_has_the_type_the_ui_shows_the_access_steps_for() -> None:
    from pathlib import Path

    from backend.api.errors import files_refused_handler
    from backend.services.download_ownership import FilesRefusedError, RefusedFile

    refusal = FilesRefusedError("delete", [RefusedFile.look_at(Path("/downloads/a.mp4"))], adopted=1)
    response = asyncio.run(files_refused_handler(None, refusal))  # type: ignore[arg-type]

    assert response.status_code == 409
    assert json.loads(response.body)["detail"] == [
        {"loc": ["body", "__all__"], "msg": str(refusal), "type": "files_refused", "ctx": {"access": refusal.access}},
    ]
