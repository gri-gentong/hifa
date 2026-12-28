from django.core.management.base import BaseCommand
from django.utils import timezone

from tenancy.models import Subscription
from tenancy.services import OPEN_SUBSCRIPTION_STATUSES, expire_due_subscriptions


class Command(BaseCommand):
    help = "Tandai langganan terbuka yang melewati tanggal kedaluwarsa sebagai kedaluwarsa."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Hitung kandidat tanpa mengubah data.",
        )

    def handle(self, *args, **options):
        if options["dry_run"]:
            count = Subscription.objects.filter(
                status__in=OPEN_SUBSCRIPTION_STATUSES,
                expires_at__isnull=False,
                expires_at__lte=timezone.now(),
            ).count()
            self.stdout.write(f"{count} langganan akan ditandai kedaluwarsa.")
            return

        count = expire_due_subscriptions()
        self.stdout.write(f"{count} langganan ditandai kedaluwarsa.")
