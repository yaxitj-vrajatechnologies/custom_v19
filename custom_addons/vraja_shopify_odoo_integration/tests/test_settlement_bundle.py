"""Pure tests for official-schema selections, signed settlement math and kit stock."""
from collections import Counter
from decimal import Decimal
import unittest
from unittest.mock import patch
from graphql.client import Client, GraphQLError
from graphql.settlements import (account_rows, PAYOUT, BALANCE, DISPUTE, classification,
                                 complete_kits, validate_group, money_triplet, decimal_amount)
from test_graphql_client import response


def row(gross, fee, net, currency='USD'):
    """Create a synthetic financial row, preserving signed amounts."""
    return {key:{'amount':str(value),'currencyCode':currency} for key,value in
            zip(('amount','fee','net'),(gross,fee,net))}


class SettlementBundleTests(unittest.TestCase):
    def test_signed_payout(self):
        """The prompt's $820 example accounts for fees and actual deductions."""
        rows = [row(1000,30,970),row(-100,0,-100),row(-50,0,-50)]
        self.assertEqual(sum(money_triplet(x)[2] for x in rows),Decimal('820'))
        self.assertEqual(sum(money_triplet(x)[1] for x in rows),Decimal('30'))

    def test_fee_reversal(self):
        """A negative fee increases net rather than deducting another expense."""
        gross,fee,net,_ = money_triplet(row(0,-10,10))
        self.assertEqual(gross-fee,net)

    def test_nonfinite_rejected(self):
        """Financial source amount cannot be NaN or infinite."""
        for value in ('NaN','Inf','garbage'):
            with self.assertRaises(GraphQLError):
                decimal_amount({'amount':value})

    def test_currency_mismatch(self):
        """Different currency units are not aggregated."""
        data = row(100,2,98)
        data['fee']['currencyCode']='EUR'
        with self.assertRaises(GraphQLError):
            money_triplet(data)

    def test_documented_categories(self):
        """Actual 2026-10 enum values normalize conservatively."""
        for raw,kind in [('CHARGE','receipt'),('REFUND','refund'),('DISPUTE_WITHDRAWAL','dispute'),
                         ('DISPUTE_REVERSAL','dispute'),('CHARGEBACK_FEE','dispute_fee'),
                         ('RESERVED_FUNDS','reserve'),('TRANSFER','transfer'),('TRANSFER_FAILURE','unknown')]:
            self.assertEqual(classification(raw),kind)

    def test_unknown_type(self):
        """Unknown transaction kinds require review."""
        self.assertEqual(classification('SOME_OTHER_TYPE'),'unknown')

    def test_kit_availability(self):
        """One keyboard, one mouse and two cables yield twelve complete kits."""
        self.assertEqual(complete_kits([(20,1),(15,1),(24,2)]),12)
        self.assertEqual(complete_kits([(10,1),(8,1),(12,2)]),6)
        self.assertEqual(complete_kits([(4,1),(6,1),(12,2)]),4)

    def test_empty_or_invalid_kit(self):
        """Missing or nonpositive requirements are not a sellable bundle."""
        for values in ([],[(10,0)]):
            with self.assertRaises(GraphQLError):
                complete_kits(values)

    def test_kit_group_exact(self):
        """Two kits preserve actual component demand."""
        validate_group({'keyboard':1,'mouse':1,'cable':2},Counter(keyboard=2,mouse=2,cable=4),2)

    def test_group_mismatch(self):
        """A configurable or mismatched bundle is held for manual review."""
        with self.assertRaises(GraphQLError):
            validate_group({'keyboard':1,'mouse':1,'cable':2},Counter(keyboard=2,mouse=2,cable=3),2)

    @patch('graphql.client.requests.post')
    def test_payout_pagination(self,post):
        """Use the account connection and follow cursor through both pages."""
        def data(ref,more,cursor):
            return response(body={'data':{'shopifyPaymentsAccount':{'payouts':{
                'nodes':[{'id':ref}], 'pageInfo':{'hasNextPage':more,'endCursor':cursor}}}}})
        post.side_effect=[data('p1',True,'next'),data('p2',False,None)]
        client=Client('demo.myshopify.com','synthetic')
        self.assertEqual([r['id'] for r in account_rows(client,'payouts',PAYOUT,'issued_at:>=2026-01-01')],['p1','p2'])
        self.assertEqual(post.call_args.kwargs['json']['variables']['after'],'next')
        self.assertIn('externalTraceId',post.call_args.kwargs['json']['query'])

    @patch('graphql.client.requests.post')
    def test_inaccessible_account(self,post):
        """Missing Shopify Payments access fails visibly; it is not an empty result."""
        post.return_value=response(body={'data':{'shopifyPaymentsAccount':None}})
        with self.assertRaises(GraphQLError):
            list(account_rows(Client('demo.myshopify.com','synthetic'),'balanceTransactions',BALANCE))
