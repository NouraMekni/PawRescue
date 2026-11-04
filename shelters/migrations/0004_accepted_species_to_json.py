from django.db import migrations, models


def copy_accepted_species(apps, schema_editor):
    Refuge = apps.get_model("shelters", "Refuge")
    database = schema_editor.connection.alias
    for refuge in Refuge.objects.using(database).all().iterator():
        refuge.accepted_species_names = list(
            refuge.accepted_species.using(database).values_list("name", flat=True)
        )
        refuge.save(update_fields=["accepted_species_names"])


class Migration(migrations.Migration):
    dependencies = [
        ("animals", "0001_initial"),
        ("shelters", "0003_refuge_governorate_refuge_official_email_and_more"),
    ]

    operations = [
        migrations.AddField(
            model_name="refuge",
            name="accepted_species_names",
            field=models.JSONField(blank=True, default=list),
        ),
        migrations.RunPython(copy_accepted_species, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="refuge",
            name="accepted_species",
        ),
        migrations.RenameField(
            model_name="refuge",
            old_name="accepted_species_names",
            new_name="accepted_species",
        ),
    ]
