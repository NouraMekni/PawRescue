from django.db import migrations, models


def preserve_species_in_breed(apps, schema_editor):
    Animal = apps.get_model("animals", "Animal")
    database = schema_editor.connection.alias
    animals = (
        Animal.objects.using(database)
        .select_related("species")
        .iterator()
    )
    for animal in animals:
        species_name = animal.species.name.strip()
        breed = animal.breed.strip()
        if species_name and breed and species_name.casefold() not in breed.casefold():
            animal.breed = f"{species_name} - {breed}"
        elif species_name and not breed:
            animal.breed = species_name
        else:
            animal.breed = breed
        animal.save(update_fields=["breed"])


class Migration(migrations.Migration):
    dependencies = [
        ("animals", "0002_initial"),
        ("reports", "0002_species_to_text"),
        ("shelters", "0004_accepted_species_to_json"),
    ]

    operations = [
        migrations.AlterField(
            model_name="animal",
            name="breed",
            field=models.CharField(blank=True, max_length=250),
        ),
        migrations.RunPython(preserve_species_in_breed, migrations.RunPython.noop),
        migrations.RemoveField(
            model_name="animal",
            name="species",
        ),
        migrations.DeleteModel(
            name="Species",
        ),
    ]
