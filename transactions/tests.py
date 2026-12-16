import logging
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from io import StringIO

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import SimpleTestCase, TestCase, TransactionTestCase
from rest_framework.test import APIClient

from .models import Account


def transfer_url(account_number):
    return f'/api/accounts/{account_number}/transfer/'


class TransferAPITests(TestCase):
    """Functional tests for POST /api/accounts/<account_number>/transfer/."""

    def setUp(self):
        self.client = APIClient()
        self.a = Account.objects.create(account_number='A1001', balance=Decimal('1000.00'))
        self.b = Account.objects.create(account_number='A1002', balance=Decimal('500.00'))
        self.c = Account.objects.create(account_number='A1003', balance=Decimal('0.00'))

    def post_transfer(self, source, payload):
        return self.client.post(transfer_url(source), payload, format='json')

    def balances(self):
        return {
            a.account_number: a.balance
            for a in Account.objects.all().order_by('account_number')
        }

    # ---------- success paths ----------

    def test_transfer_moves_amount_between_accounts(self):
        response = self.post_transfer('A1001', {'to_account': 'A1002', 'amount': '250.50'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['status'], 'success')
        self.assertEqual(response.data['from_account'], 'A1001')
        self.assertEqual(response.data['to_account'], 'A1002')
        self.assertEqual(Decimal(str(response.data['amount'])), Decimal('250.50'))
        self.assertEqual(Decimal(str(response.data['from_balance'])), Decimal('749.50'))
        self.assertEqual(Decimal(str(response.data['to_balance'])), Decimal('750.50'))

        self.assertEqual(self.balances(), {
            'A1001': Decimal('749.50'),
            'A1002': Decimal('750.50'),
            'A1003': Decimal('0.00'),
        })

    def test_transfer_of_entire_balance_is_allowed(self):
        response = self.post_transfer('A1001', {'to_account': 'A1002', 'amount': '1000.00'})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.balances()['A1001'], Decimal('0.00'))
        self.assertEqual(self.balances()['A1002'], Decimal('1500.00'))

    def test_transfer_to_account_with_zero_balance(self):
        response = self.post_transfer('A1001', {'to_account': 'A1003', 'amount': 10})

        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.balances()['A1001'], Decimal('990.00'))
        self.assertEqual(self.balances()['A1003'], Decimal('10.00'))

    def test_total_balance_is_conserved(self):
        before = sum(self.balances().values())
        self.post_transfer('A1002', {'to_account': 'A1003', 'amount': '123.45'})
        after = sum(self.balances().values())
        self.assertEqual(before, after)

    # ---------- consistency: insufficient funds ----------

    def test_insufficient_funds_rejected_and_nothing_changes(self):
        before = self.balances()
        response = self.post_transfer('A1001', {'to_account': 'A1002', 'amount': '1000.01'})

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.data['error_code'], 'INSUFFICIENT_FUNDS')
        self.assertEqual(self.balances(), before)

    def test_insufficient_funds_on_empty_account(self):
        response = self.post_transfer('A1003', {'to_account': 'A1001', 'amount': '0.01'})
        self.assertEqual(response.status_code, 422)
        self.assertEqual(self.balances()['A1003'], Decimal('0.00'))

    # ---------- unknown accounts ----------

    def test_unknown_source_account_returns_404(self):
        before = self.balances()
        response = self.post_transfer('Z9999', {'to_account': 'A1002', 'amount': '10.00'})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.data['error_code'], 'UNKNOWN_ACCOUNT')
        self.assertIn('Z9999', response.data['message'])
        self.assertEqual(self.balances(), before)

    def test_unknown_destination_account_returns_404_and_source_unchanged(self):
        before = self.balances()
        response = self.post_transfer('A1001', {'to_account': 'Z9999', 'amount': '10.00'})

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.data['error_code'], 'UNKNOWN_ACCOUNT')
        self.assertIn('Z9999', response.data['message'])
        self.assertEqual(self.balances(), before)
        self.assertFalse(Account.objects.filter(account_number='Z9999').exists())

    # ---------- invalid input ----------

    def test_self_transfer_rejected(self):
        before = self.balances()
        response = self.post_transfer('A1001', {'to_account': 'A1001', 'amount': '10.00'})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['error_code'], 'INVALID_INPUT')
        self.assertEqual(self.balances(), before)

    def test_invalid_inputs_rejected_with_400(self):
        invalid_payloads = [
            {'to_account': 'A1002', 'amount': '-50'},      # negative
            {'to_account': 'A1002', 'amount': '0'},        # zero
            {'to_account': 'A1002', 'amount': 'abc'},      # not a number
            {'to_account': 'A1002', 'amount': '10.999'},   # too many decimals
            {'to_account': 'A1002'},                       # missing amount
            {'to_account': 'A1002', 'amount': None},       # null amount
            {'to_account': 'A1002', 'amount': ''},         # blank amount
            {'amount': '10.00'},                           # missing destination
            {'to_account': '', 'amount': '10.00'},         # blank destination
            {'to_account': '   ', 'amount': '10.00'},      # whitespace destination
            {'to_account': 'X' * 21, 'amount': '10.00'},   # destination too long
            {},                                            # empty body
        ]
        before = self.balances()
        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                response = self.post_transfer('A1001', payload)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(response.data['error_code'], 'INVALID_INPUT')
        self.assertEqual(self.balances(), before)

    def test_malformed_json_returns_400(self):
        response = self.client.post(
            transfer_url('A1001'), data='{broken json', content_type='application/json'
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['error_code'], 'MALFORMED_REQUEST')
        self.assertEqual(self.balances()['A1001'], Decimal('1000.00'))

    def test_get_method_not_allowed(self):
        response = self.client.get(transfer_url('A1001'))
        self.assertIn(response.status_code, (404, 405))

    # ---------- regression: existing operations still work ----------

    def test_deposit_and_withdraw_still_work(self):
        r = self.client.post('/api/accounts/A1001/deposit/', {'amount': '50.00'}, format='json')
        self.assertEqual(r.status_code, 200)
        r = self.client.post('/api/accounts/A1001/withdraw/', {'amount': '20.00'}, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.balances()['A1001'], Decimal('1030.00'))


class TransferConcurrencyTests(TransactionTestCase):
    """
    Real concurrency tests against PostgreSQL. Each worker thread performs
    transfers through the HTTP API, so row locks and transactions behave
    exactly as they do in production.
    """

    reset_sequences = True

    def setUp(self):
        Account.objects.create(account_number='A1001', balance=Decimal('1000.00'))
        Account.objects.create(account_number='A1002', balance=Decimal('0.00'))

    @staticmethod
    def run_concurrently(tasks):
        """Run callables in threads and return their responses in order."""
        def worker(task):
            client = APIClient()
            try:
                return task(client)
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
            return list(pool.map(worker, tasks))

    @staticmethod
    def balance(account_number):
        return Account.objects.get(account_number=account_number).balance

    def test_concurrent_transfers_do_not_lose_updates(self):
        # 40 clients each move 10 from A1001 to A1002 at the same time.
        tasks = [
            (lambda c: c.post(transfer_url('A1001'),
                              {'to_account': 'A1002', 'amount': '10.00'}, format='json'))
            for _ in range(40)
        ]
        responses = self.run_concurrently(tasks)

        statuses = [r.status_code for r in responses]
        self.assertEqual(statuses, [200] * 40)
        self.assertEqual(self.balance('A1001'), Decimal('600.00'))
        self.assertEqual(self.balance('A1002'), Decimal('400.00'))

    def test_concurrent_opposite_transfers_do_not_deadlock(self):
        # A->B and B->A at the same time: naive locking orders would deadlock.
        Account.objects.filter(account_number='A1001').update(balance=Decimal('5000.00'))
        Account.objects.filter(account_number='A1002').update(balance=Decimal('5000.00'))

        tasks = []
        for _ in range(20):
            tasks.append(lambda c: c.post(transfer_url('A1001'),
                                          {'to_account': 'A1002', 'amount': '1.00'}, format='json'))
            tasks.append(lambda c: c.post(transfer_url('A1002'),
                                          {'to_account': 'A1001', 'amount': '1.00'}, format='json'))

        responses = self.run_concurrently(tasks)

        statuses = [r.status_code for r in responses]
        self.assertEqual(statuses, [200] * 40)
        a = self.balance('A1001')
        b = self.balance('A1002')
        self.assertEqual(a + b, Decimal('10000.00'))
        self.assertEqual(a, Decimal('5000.00'))
        self.assertEqual(b, Decimal('5000.00'))

    def test_concurrent_transfers_cannot_overdraw(self):
        # A1001 has 100; 25 clients each try to send 10. Only 10 may succeed.
        Account.objects.filter(account_number='A1001').update(balance=Decimal('100.00'))

        tasks = [
            (lambda c: c.post(transfer_url('A1001'),
                              {'to_account': 'A1002', 'amount': '10.00'}, format='json'))
            for _ in range(25)
        ]
        responses = self.run_concurrently(tasks)

        statuses = [r.status_code for r in responses]
        self.assertEqual(statuses.count(200), 10)
        self.assertEqual(statuses.count(422), 15)
        self.assertEqual(self.balance('A1001'), Decimal('0.00'))
        self.assertEqual(self.balance('A1002'), Decimal('100.00'))

    def test_mixed_deposits_withdrawals_and_transfers_stay_consistent(self):
        # Random mix of operations on the same account; final balance must equal
        # initial + deposits - withdrawals - outgoing + incoming.
        Account.objects.create(account_number='A1003', balance=Decimal('500.00'))
        tasks = []
        for i in range(15):
            tasks.append(lambda c: c.post('/api/accounts/A1001/deposit/',
                                          {'amount': '7.00'}, format='json'))
            tasks.append(lambda c: c.post('/api/accounts/A1001/withdraw/',
                                          {'amount': '3.00'}, format='json'))
            tasks.append(lambda c: c.post(transfer_url('A1001'),
                                          {'to_account': 'A1002', 'amount': '5.00'}, format='json'))
            tasks.append(lambda c: c.post(transfer_url('A1003'),
                                          {'to_account': 'A1001', 'amount': '2.00'}, format='json'))

        responses = self.run_concurrently(tasks)

        self.assertEqual([r.status_code for r in responses], [200] * len(tasks))
        a = self.balance('A1001')
        b = self.balance('A1002')
        c = self.balance('A1003')
        self.assertEqual(a, Decimal('1000.00') + 15 * 7 - 15 * 3 - 15 * 5 + 15 * 2)
        self.assertEqual(b, Decimal('15') * 5)
        self.assertEqual(c, Decimal('500.00') - 15 * 2)
        self.assertEqual(a + b + c, Decimal('1000.00') + 500 + 15 * 7 - 15 * 3)


class SeedAccountsCommandTests(TestCase):
    """Tests for python manage.py seed_accounts."""

    def seed(self, *args):
        out = StringIO()
        call_command('seed_accounts', *args, stdout=out)
        return out.getvalue()

    def test_default_seeds_2000_accounts_with_1000_balance_each(self):
        self.seed()

        self.assertEqual(Account.objects.count(), 2000)
        self.assertEqual(
            Account.objects.filter(balance=Decimal('1000.00'), is_active=True).count(), 2000
        )
        self.assertTrue(Account.objects.filter(account_number='A1001').exists())
        self.assertTrue(Account.objects.filter(account_number='A3000').exists())
        self.assertFalse(Account.objects.filter(account_number='A3001').exists())
        self.assertEqual(
            Account.objects.values('account_number').distinct().count(), 2000
        )

    def test_rerun_is_idempotent_and_restores_seeded_balance(self):
        self.seed('--count', '10')
        Account.objects.filter(account_number='A1001').update(balance=Decimal('5.00'))

        output = self.seed('--count', '10')

        self.assertIn('Created: 0, Updated: 10', output)
        self.assertEqual(Account.objects.count(), 10)
        self.assertEqual(Account.objects.get(account_number='A1001').balance, Decimal('1000.00'))

    def test_reset_deletes_existing_accounts_first(self):
        Account.objects.create(account_number='OLD1', balance=Decimal('50.00'))

        self.seed('--count', '5', '--reset')

        self.assertEqual(Account.objects.count(), 5)
        self.assertFalse(Account.objects.filter(account_number='OLD1').exists())

    def test_custom_count_start_prefix_and_balance(self):
        self.seed('--count', '3', '--start', '2001', '--balance', '250.50')

        accounts = list(Account.objects.order_by('account_number'))
        self.assertEqual([a.account_number for a in accounts], ['A2001', 'A2002', 'A2003'])
        self.assertTrue(all(a.balance == Decimal('250.50') for a in accounts))

    def test_invalid_arguments_raise_command_error(self):
        invalid = [
            ('--count', '0'),
            ('--balance', '-5'),
            ('--balance', 'abc'),
            ('--balance', '1.999'),
            ('--batch-size', '0'),
        ]
        for args in invalid:
            with self.subTest(args=args):
                with self.assertRaises(CommandError):
                    call_command('seed_accounts', *args, stdout=StringIO())
        self.assertEqual(Account.objects.count(), 0)


class ConsoleLoggingTests(TestCase):
    """Transaction logging goes to the console; no log file is configured."""

    def setUp(self):
        self.client = APIClient()
        Account.objects.create(account_number='A1001', balance=Decimal('1000.00'))
        Account.objects.create(account_number='A1002', balance=Decimal('0.00'))

    def test_logging_uses_only_console_stream_handler(self):
        handlers = settings.LOGGING['handlers']
        self.assertTrue(handlers)
        for handler in handlers.values():
            self.assertEqual(handler['class'], 'logging.StreamHandler')
            self.assertEqual(handler.get('stream'), 'ext://sys.stdout')
            self.assertNotIn('filename', handler)
        logger_config = settings.LOGGING['loggers']['banking_transactions']
        self.assertEqual(logger_config['handlers'], ['console'])

    def test_no_log_file_exists_in_project_directory(self):
        self.assertFalse((settings.BASE_DIR / 'transaction_logs.log').exists())

    def test_transfer_emits_structured_log_record(self):
        with self.assertLogs('banking_transactions', level='INFO') as captured:
            response = self.client.post(
                '/api/accounts/A1001/transfer/',
                {'to_account': 'A1002', 'amount': '10.00'},
                format='json',
            )

        self.assertEqual(response.status_code, 200)
        record = captured.records[-1]
        self.assertEqual(record.action, 'transfer')
        self.assertEqual(record.account, 'A1001->A1002')
        self.assertEqual(record.result, 'success')
        self.assertEqual(str(record.balance), '990.00')
        self.assertTrue(hasattr(record, 'latency'))
        self.assertTrue(hasattr(record, 'request_id'))
        # Format the record exactly as the configured console handler does
        config = settings.LOGGING['formatters']['transaction_format']
        formatter = logging.Formatter(fmt=config['format'], style='{', datefmt=config['datefmt'])
        formatted = formatter.format(record)
        self.assertIn('action=transfer', formatted)
        self.assertIn('account=A1001->A1002', formatted)
        self.assertIn('result=success', formatted)
        self.assertIn('balance=990.00', formatted)

    def test_failed_and_read_operations_are_logged(self):
        with self.assertLogs('banking_transactions', level='INFO') as captured:
            self.client.get('/api/accounts/A1001/')
            self.client.get('/api/accounts/')
            self.client.post(
                '/api/accounts/A1001/withdraw/',
                {'amount': '99999.00'},
                format='json',
            )

        results = [(r.action, r.result) for r in captured.records]
        self.assertIn(('inquiry', 'success'), results)
        self.assertIn(('list', 'success'), results)
        self.assertIn(('withdraw', 'error:insufficient_funds'), results)
