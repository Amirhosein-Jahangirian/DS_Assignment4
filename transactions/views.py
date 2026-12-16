from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from .models import Account
from .serializers import AccountDetailSerializer
from django.db import transaction
from .serializers import (
    AmountInputSerializer,
    TransactionResponseSerializer,
    TransferInputSerializer,
    TransferResponseSerializer,
)
import time


class BalanceInquiryView(APIView):
    """
    Balance Inquiry API
    GET /api/accounts/<account_number>/

    Returns the current balance of the specified account.
    """

    def get(self, request, account_number):
        time.sleep(0.3)  # TESTING ONLY: 100ms delay
        try:
            account = Account.objects.get(account_number=account_number)
        except Account.DoesNotExist:
            # Populate transaction data for logging
            request.transaction_data.update({
                'action': 'inquiry',
                'account': account_number,
                'result': 'error:unknown_account',
                'balance': 'N/A'
            })
            # Handles Section 2.3: Unknown account error
            return Response(
                {
                    'status': 'error',
                    'error_code': 'UNKNOWN_ACCOUNT',
                    'message': f'Account {account_number} does not exist'
                },
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = AccountDetailSerializer(account)
        # Populate transaction data for logging
        request.transaction_data.update({
            'action': 'inquiry',
            'account': account.account_number,
            'result': 'success',
            'balance': account.balance
        })
        return Response(serializer.data, status=status.HTTP_200_OK)


class AccountListView(APIView):
    """
    List All Accounts API
    GET /api/accounts/

    Returns a list of all accounts with their balances.
    """

    def get(self, request):
        accounts = Account.objects.all().order_by('account_number')
        serializer = AccountDetailSerializer(accounts, many=True)
        request.transaction_data.update({
            'action': 'list',
            'account': 'all',
            'result': 'success',
            'balance': 'N/A'
        })
        return Response(serializer.data, status=status.HTTP_200_OK)


class DepositView(APIView):
    """
    Deposit API
    POST /api/accounts/<account_number>/deposit/

    Adds the specified amount to the account balance.
    Guarantees ACID properties:
    - Atomicity: Uses transaction.atomic()
    - Consistency: Balance never negative (enforced by model validator)
    - Isolation: Uses select_for_update() to lock the row
    - Durability: PostgreSQL writes to disk before response
    """

    def post(self, request, account_number):
        # Step 1: Validate input (handles missing fields, invalid amounts)
        # time.sleep(1)  # TESTING ONLY: 100ms delay
        serializer = AmountInputSerializer(data=request.data)
        if not serializer.is_valid():
            request.transaction_data.update({
                'action': 'deposit',
                'account': account_number,
                'result': 'error:invalid_input',
                'balance': 'N/A'
            })
            
            return Response(
                {
                    'status': 'error',
                    'error_code': 'INVALID_INPUT',
                    'message': serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        amount = serializer.validated_data['amount']

        # Step 2: Execute transaction with ACID guarantees
        try:
            with transaction.atomic():
                # Lock the account row for Isolation (prevents lost updates)
                account = Account.objects.select_for_update().get(
                    account_number=account_number
                )

                # Perform the deposit
                account.balance += amount
                account.save()  # Durability: PostgreSQL commits to disk

        except Account.DoesNotExist:
            # Handles Section 2.3: Unknown account
            request.transaction_data.update({
                'action': 'deposit',
                'account': account_number,
                'result': 'error:unknown_account',
                'balance': 'N/A'
            })
            
            return Response(
                {
                    'status': 'error',
                    'error_code': 'UNKNOWN_ACCOUNT',
                    'message': f'Account {account_number} does not exist'
                },
                status=status.HTTP_404_NOT_FOUND
            )

        # Step 3: Return success response in assignment format
        response_serializer = TransactionResponseSerializer({
            'status': 'success',
            'account': account.account_number,
            'balance': account.balance
        })
        
        request.transaction_data.update({
            'action': 'deposit',
            'account': account.account_number,
            'result': 'success',
            'balance': account.balance
        })

        return Response(response_serializer.data, status=status.HTTP_200_OK)


class WithdrawView(APIView):
    """
    Withdraw API
    POST /api/accounts/<account_number>/withdraw/

    Subtracts the specified amount from the account balance.
    Guarantees ACID properties:
    - Atomicity: Uses transaction.atomic()
    - Consistency: Balance never negative (checked before withdrawal)
    - Isolation: Uses select_for_update() to lock the row
    - Durability: PostgreSQL writes to disk before response
    """

    def post(self, request, account_number):
        # time.sleep(1)  # TESTING ONLY: 100ms delay
        # Step 1: Validate input (handles missing fields, invalid amounts)
        serializer = AmountInputSerializer(data=request.data)
        if not serializer.is_valid():
            
        
            request.transaction_data.update({
                'action': 'withdraw',
                'account': account_number,
                'result': 'error:invalid_input',
                'balance': 'N/A'
            })
            
            return Response(
                {
                    'status': 'error',
                    'error_code': 'INVALID_INPUT',
                    'message': serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        amount = serializer.validated_data['amount']

        # Step 2: Execute transaction with ACID guarantees
        try:
            with transaction.atomic():
                # Lock the account row for Isolation (prevents lost updates)
                account = Account.objects.select_for_update().get(
                    account_number=account_number
                )

                # Check for sufficient funds (Consistency: no negative balances)
                if account.balance < amount:
                    request.transaction_data.update({
                        'action': 'withdraw',
                        'account': account_number,
                        'result': 'error:insufficient_funds',
                        'balance': account.balance
                    })
                    
                    return Response(
                        {
                            'status': 'error',
                            'error_code': 'INSUFFICIENT_FUNDS',
                            'message': f'Account {account_number} has insufficient funds. '
                                      f'Current balance: {account.balance}, requested: {amount}'
                        },
                        status=status.HTTP_422_UNPROCESSABLE_ENTITY
                    )

                # Perform the withdrawal
                account.balance -= amount
                account.save()  # Durability: PostgreSQL commits to disk

        except Account.DoesNotExist:
            # Handles Section 2.3: Unknown account
            request.transaction_data.update({
                'action': 'withdraw',
                'account': account_number,
                'result': 'error:unknown_account',
                'balance': 'N/A'
            })
            
            return Response(
                {
                    'status': 'error',
                    'error_code': 'UNKNOWN_ACCOUNT',
                    'message': f'Account {account_number} does not exist'
                },
                status=status.HTTP_404_NOT_FOUND
            )

        # Step 3: Return success response in assignment format
        response_serializer = TransactionResponseSerializer({
            'status': 'success',
            'account': account.account_number,
            'balance': account.balance
        })
        
        request.transaction_data.update({
            'action': 'withdraw',
            'account': account.account_number,
            'result': 'success',
            'balance': account.balance
        })

        return Response(response_serializer.data, status=status.HTTP_200_OK)


class TransferView(APIView):
    """
    Transfer API
    POST /api/accounts/<account_number>/transfer/
    Body: {"to_account": "A1002", "amount": 100}

    Moves the specified amount atomically from the source account to the
    destination account.

    Guarantees ACID properties:
    - Atomicity: debit and credit happen inside a single transaction.atomic()
      block, so either both are committed or neither is.
    - Consistency: the source balance is checked under the row lock and can
      never go negative; the total balance of both accounts is unchanged.
    - Isolation: both rows are locked with select_for_update() for the whole
      read-check-write cycle. Rows are always locked in ascending account
      number order, so concurrent transfers in opposite directions (A->B and
      B->A) cannot deadlock and cannot observe or overwrite each other's
      uncommitted changes.
    - Durability: the commit is persisted by PostgreSQL before the response
      is returned.
    """

    def post(self, request, account_number):
        # Step 1: Validate input (missing fields, invalid amount, self transfer)
        serializer = TransferInputSerializer(data=request.data)
        if not serializer.is_valid():
            request.transaction_data.update({
                'action': 'transfer',
                'account': account_number,
                'result': 'error:invalid_input',
                'balance': 'N/A'
            })
            return Response(
                {
                    'status': 'error',
                    'error_code': 'INVALID_INPUT',
                    'message': serializer.errors
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        to_account_number = serializer.validated_data['to_account']
        amount = serializer.validated_data['amount']

        if to_account_number == account_number:
            request.transaction_data.update({
                'action': 'transfer',
                'account': account_number,
                'result': 'error:invalid_input',
                'balance': 'N/A'
            })
            return Response(
                {
                    'status': 'error',
                    'error_code': 'INVALID_INPUT',
                    'message': {'to_account': ['Source and destination accounts must be different']}
                },
                status=status.HTTP_400_BAD_REQUEST
            )

        # Step 2: Execute the transfer with ACID guarantees
        try:
            with transaction.atomic():
                # Lock both rows in a deterministic (ascending account number)
                # order to prevent deadlocks between opposite-direction transfers.
                locked = {}
                for number in sorted((account_number, to_account_number)):
                    locked[number] = Account.objects.select_for_update().get(
                        account_number=number
                    )

                source = locked[account_number]
                destination = locked[to_account_number]

                # Check for sufficient funds while holding both locks
                if source.balance < amount:
                    request.transaction_data.update({
                        'action': 'transfer',
                        'account': account_number,
                        'result': 'error:insufficient_funds',
                        'balance': source.balance
                    })
                    return Response(
                        {
                            'status': 'error',
                            'error_code': 'INSUFFICIENT_FUNDS',
                            'message': f'Account {account_number} has insufficient funds. '
                                       f'Current balance: {source.balance}, requested: {amount}'
                        },
                        status=status.HTTP_422_UNPROCESSABLE_ENTITY
                    )

                # Debit source and credit destination in the same transaction
                source.balance -= amount
                destination.balance += amount
                source.save()
                destination.save()

        except Account.DoesNotExist:
            # The atomic block has been rolled back; identify which side is
            # missing without changing anything.
            if not Account.objects.filter(account_number=account_number).exists():
                missing = account_number
            else:
                missing = to_account_number
            request.transaction_data.update({
                'action': 'transfer',
                'account': account_number,
                'result': 'error:unknown_account',
                'balance': 'N/A'
            })
            return Response(
                {
                    'status': 'error',
                    'error_code': 'UNKNOWN_ACCOUNT',
                    'message': f'Account {missing} does not exist'
                },
                status=status.HTTP_404_NOT_FOUND
            )

        # Step 3: Return success response
        response_serializer = TransferResponseSerializer({
            'status': 'success',
            'from_account': source.account_number,
            'to_account': destination.account_number,
            'amount': amount,
            'from_balance': source.balance,
            'to_balance': destination.balance,
        })

        request.transaction_data.update({
            'action': 'transfer',
            'account': f'{source.account_number}->{destination.account_number}',
            'result': 'success',
            'balance': source.balance
        })

        return Response(response_serializer.data, status=status.HTTP_200_OK)
