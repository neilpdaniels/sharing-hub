import os
from zoneinfo import ZoneInfo
from celery import Celery
from celery.schedules import crontab

os.environ.setdefault(
    "DJANGO_SETTINGS_MODULE",
    "rentalution.settings.production"
)

app = Celery('rentalution')

app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()
UK_TIMEZONE = ZoneInfo('Europe/London')


class UKCrontab(crontab):
    """Run customer-facing deadline jobs in UK civil time across BST changes."""

    @property
    def tz(self):
        return UK_TIMEZONE


minutes_between_scrapes = 23
app.conf.beat_schedule  = {
    'assign-active-returns-to-temporal': {
        'task': 'transaction.tasks.assign_active_returns_to_temporal',
        'schedule': crontab(minute='*'),
    },
    'assign-agreements-to-temporal': {
        'task': 'transaction.tasks.assign_agreements_to_temporal',
        'schedule': crontab(minute='*'),
    },
    'monitor-temporal-returns': {
        'task': 'transaction.tasks.monitor_temporal_returns',
        'schedule': crontab(minute='*/5'),
    },
    # all orders are set to expire at :59 seconds so we'll cron the expiry to work at 00:
    'add-task-order-expiry' : {
        'task': 'transaction.tasks.expireOrders',
        'schedule' : crontab(minute="*") # 5 # seconds - must be an integer
    },
    'auto-close-feedback-windows': {
        'task': 'transaction.tasks.auto_close_feedback_windows',
        'schedule': crontab(minute='15', hour='*'),
    },
    'auto-cancel-overdue-first-day-bookings': {
        'task': 'transaction.tasks.auto_cancel_overdue_first_day_bookings',
        'schedule': crontab(minute='10', hour='0'),
    },
    'send-pending-action-reminders': {
        'task': 'transaction.tasks.send_pending_action_reminders',
        'schedule': crontab(minute='5', hour='*'),
    },
    'return-resolution-alert-end-of-return-day': {
        'task': 'transaction.tasks.process_uncontested_overdue_returns',
        'schedule': UKCrontab(minute='0', hour='21'),
    },
    'return-resolution-auto-close': {
        'task': 'transaction.tasks.process_uncontested_overdue_returns',
        'schedule': UKCrontab(minute='30', hour='23'),
    },
    'send-rental-day-reminders': {
        'task': 'transaction.tasks.send_rental_day_reminders',
        'schedule': crontab(minute='0', hour='10'),
    },
    'archive-expired-condition-media': {
        'task': 'transaction.tasks.archive_expired_condition_media',
        'schedule': UKCrontab(minute='30', hour='3'),
    },
    'delete-expired-archived-condition-media': {
        'task': 'transaction.tasks.delete_expired_archived_condition_media',
        'schedule': UKCrontab(minute='45', hour='3'),
    },
    'queue-monthly-catalogue-taxonomy-review': {
        'task': 'navigation.tasks.queue_monthly_catalogue_taxonomy_review',
        'schedule': crontab(minute='15', hour='3', day_of_month='1'),
    },
    # 'add-task-kitco-gold-am': {
    #     'task': 'reference_price.tasks.scrapeKitcoGoldPrice',
    #     'schedule': crontab(minute='35,45,59', hour='10', day_of_week='0-6'),
    #     # 'args': (*args)
    # },
    # 'add-task-kitco-gold-pm': {
    #     'task': 'reference_price.tasks.scrapeKitcoGoldPrice',
    #     'schedule': crontab(minute='5,15,30', hour='14,15', day_of_week='0-6'),
    #     # 'args': (*args)
    # },
    # # TODO : Review Frequency pre golive
    # 'add-task-scrapeFXCombos': {
    #     'task': 'reference_price.tasks.scrapeFXCombos',
    #     'schedule': crontab(minute='10', hour='10', day_of_week='1-5'),
    #     # 'args': (*args)
    # },
    # 'add-task-intialise_scrape': {
    #     'task': 'quotes.tasks.intialise_scrape',
    #     'schedule': (minutes_between_scrapes*60),
    #     'args': ([minutes_between_scrapes])
    # },
    # 'add-task-scrape_thegoldbullion': {
    #     'task': 'quotes.tasks.scrape_thegoldbullion',
    #     'schedule': 15000.0 # seconds - not sure why set at 10 days
    # },
    
}
