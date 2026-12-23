"""docs/reference/report-yaml.md is what ``yamlboard.reference`` writes from the schema, and every key has a meaning."""

from pathlib import Path

from yamlboard import reference

PAGE = Path(__file__).resolve().parents[1] / "docs" / "reference" / "report-yaml.md"


def test_every_key_of_the_schema_has_a_description():
    missing = [f"{model.__name__}.{name}" for model, _, _ in reference.MODELS
               for name, _, info in reference.keys(model) if not info.description]
    assert not missing, f"add a Field(description=...) to: {', '.join(missing)}"


def test_the_reference_page_matches_the_schema():
    assert PAGE.read_text(encoding="utf-8") == reference.render(), (
        "the schema changed: run `uv run python -m yamlboard.reference docs/reference/report-yaml.md` and commit")


def test_a_key_shows_its_canonical_name_and_its_legacy_ones():
    page = reference.render()
    assert "| `result_columns` |" in page and "also read as `fields`" in page
    assert "| `folder` |" not in page and "| `filename` |" not in page   # set by the loader, not in a file
    assert "| `providers` |" in page and "| `roles` |" in page              # access.yml


def test_the_page_writes_from_the_command_line(tmp_path):
    out = tmp_path / "ref.md"
    assert reference.main([str(out)]) == 0 and out.read_text(encoding="utf-8") == reference.render()
    assert reference.main([]) == 2


def test_a_key_read_under_one_other_name_shows_that_name():
    # access.yml's row-level security key is the field `reader_rules`, read as `reader` (pydantic: a plain alias).
    from pydantic import BaseModel, Field

    class Model(BaseModel):
        reader_rules: dict = Field({}, validation_alias="reader", description="rules")
        plain: int = Field(0, description="plain")

    assert [(name, older) for name, older, _ in reference.keys(Model)] == [("reader", ()), ("plain", ())]
