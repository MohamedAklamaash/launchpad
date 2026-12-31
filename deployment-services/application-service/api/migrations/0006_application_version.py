from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('api', '0005_infrastructure_name'),
    ]

    operations = [
        migrations.AddField(
            model_name='application',
            name='version',
            field=models.IntegerField(default=1),
        ),
    ]
