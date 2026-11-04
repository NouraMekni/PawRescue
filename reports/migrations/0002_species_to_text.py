from django.db import migrations, models


def copy_species_names(apps, schema_editor):
    Report = apps.get_model("reports", "Report")
    database = schema_editor.connection.alias
    reports = (
        Report.objects.using(database)
        .exclude(species_id=None)
        .select_related("species")
    )
    for report in reports.iterator():
        report.species_name = report.species.name
        report.save(update_fields=["species_name"])


class Migration(migrations.Migration):
    dependencies = [
        ("animals", "0001_initial"),
        ("reports", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="report",
            name="species_name",
            field=models.CharField(blank=True, default="", max_length=100),
            preserve_default=False,
        ),
        migrations.RunPython(copy_species_names, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="report",
            name="species",
        ),
        migrations.RenameField(
            model_name="report",
            old_name="species_name",
            new_name="species",
        ),
    ]
