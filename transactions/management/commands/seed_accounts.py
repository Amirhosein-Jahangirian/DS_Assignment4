# transactions/management/commands/seed_accounts.py
from decimal import Decimal, InvalidOperation

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from transactions.models import Account


class Command(BaseCommand):
    help = (
        'Seed the database with test accounts '
        '(default: 2000 accounts A1001-A3000 with 1000.00 balance each)'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--count',
            type=int,
            default=2000,
            help='Number of accounts to seed (default: 2000)',
        )
        parser.add_argument(
            '--start',
            type=int,
            default=1001,
            help='Number of the first account (default: 1001)',
        )
        parser.add_argument(
            '--prefix',
            default='A',
            help='Account number prefix (default: A)',
        )
        parser.add_argument(
            '--balance',
            default='1000.00',
            help='Balance for every seeded account (default: 1000.00)',
        )
        parser.add_argument(
            '--batch-size',
            type=int,
            default=500,
            help='Rows inserted per batch (default: 500)',
        )
        parser.add_argument(
            '--reset',
            action='store_true',
            help='Delete existing accounts before seeding',
        )

    def handle(self, *args, **options):
        count = options['count']
        start = options['start']
        prefix = options['prefix']
        batch_size = options['batch_size']

        try:
            balance = Decimal(options['balance'])
        except InvalidOperation:
            raise CommandError(f"Invalid balance: {options['balance']!r}")
        if not balance.is_finite():
            raise CommandError(f"Invalid balance: {options['balance']!r}")
        if count < 1:
            raise CommandError('--count must be at least 1')
        if batch_size < 1:
            raise CommandError('--batch-size must be at least 1')
        if balance < 0:
            raise CommandError('--balance cannot be negative')
        if balance != balance.quantize(Decimal('0.01')):
            raise CommandError('--balance can have at most 2 decimal places')

        if options['reset']:
            deleted_count, _ = Account.objects.all().delete()
            self.stdout.write(self.style.WARNING(f'Deleted {deleted_count} existing account(s).'))

        numbers = [f'{prefix}{start + i:04d}' for i in range(count)]
        existing = set(
            Account.objects.filter(account_number__in=numbers)
            .values_list('account_number', flat=True)
        )

        # Insert in batches and upsert on account_number, so re-running the
        # command is safe: existing accounts are reset to the seeded balance.
        for offset in range(0, count, batch_size):
            batch_numbers = numbers[offset:offset + batch_size]
            accounts = [
                Account(account_number=number, balance=balance, is_active=True)
                for number in batch_numbers
            ]
            with transaction.atomic():
                Account.objects.bulk_create(
                    accounts,
                    batch_size=batch_size,
                    update_conflicts=True,
                    unique_fields=['account_number'],
                    update_fields=['balance', 'is_active', 'updated_at'],
                )
            self.stdout.write(f'  Seeded {min(offset + batch_size, count)}/{count} accounts')

        created = count - len(existing)
        updated = len(existing)
        self.stdout.write(self.style.SUCCESS(
            f'Done! Created: {created}, Updated: {updated}. '
            f'Accounts: {numbers[0]}-{numbers[-1]} ({count}), balance: {balance}'
        ))
