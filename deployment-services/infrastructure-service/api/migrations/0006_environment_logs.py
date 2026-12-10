from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ('api', '0005_environment'),
    ]

    operations = [
        migrations.AddField(
            model_name='environment',
            name='logs',
            field=models.TextField(blank=True, null=True),
        ),
    ]
