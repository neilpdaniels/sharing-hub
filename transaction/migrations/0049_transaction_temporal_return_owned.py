from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('transaction', '0048_workflowevent')]

    operations = [
        migrations.AddField(
            model_name='transaction', name='temporal_return_owned',
            field=models.BooleanField(db_index=True, default=False),
        ),
        migrations.AddField(
            model_name='historicaltransaction', name='temporal_return_owned',
            field=models.BooleanField(db_index=True, default=False),
        ),
    ]
