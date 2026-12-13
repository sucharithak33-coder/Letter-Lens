from django.db import migrations


def create(apps, schema_editor):
    # Full-text search over every official wording. SQLite only; elsewhere search falls back to LIKE.
    if schema_editor.connection.vendor == "sqlite":
        schema_editor.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS snomed_fts USING fts5(term, concept_id UNINDEXED, tokenize='porter unicode61')")


def drop(apps, schema_editor):
    if schema_editor.connection.vendor == "sqlite":
        schema_editor.execute("DROP TABLE IF EXISTS snomed_fts")


class Migration(migrations.Migration):
    dependencies = [("documents", "0002_workflow_and_terms")]
    operations = [migrations.RunPython(create, drop)]
