import uuid

from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('account', '0027_socialidentity_and_more'),
    ]

    operations = [
        migrations.CreateModel(
            name='SocialLinkChallenge',
            fields=[
                ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
                ('provider', models.CharField(choices=[('google', 'Google'), ('apple', 'Apple')], max_length=16)),
                ('provider_subject', models.CharField(max_length=255)),
                ('provider_email', models.EmailField(max_length=254)),
                ('verification_code_hash', models.CharField(max_length=128)),
                ('return_path', models.CharField(blank=True, max_length=500)),
                ('expires_at', models.DateTimeField(db_index=True)),
                ('attempts', models.PositiveSmallIntegerField(default=0)),
                ('resend_count', models.PositiveSmallIntegerField(default=0)),
                ('last_sent_at', models.DateTimeField()),
                ('consumed_at', models.DateTimeField(blank=True, null=True)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('user', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.AddIndex(
            model_name='sociallinkchallenge',
            index=models.Index(fields=['user', 'provider', 'created_at'], name='account_soc_user_pr_0c4b35_idx'),
        ),
    ]
