from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("api", "0041_organization_id_rebackfill"),
    ]

    operations = [
        migrations.AddField(
            model_name="infrastructure",
            name="created_by_non_owner_under_orgs",
            field=models.BooleanField(default=False, editable=False),
        ),
    ]
