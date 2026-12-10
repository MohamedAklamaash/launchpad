from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0018_add_database_model'),
    ]

    operations = [
        migrations.AddField(
            model_name='infrastructure',
            name='policy_version',
            field=models.IntegerField(blank=True, null=True),
        ),
    ]
