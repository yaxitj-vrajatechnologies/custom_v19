"""Regression checks for exact refund and return allocations, without Odoo runtime."""
import unittest
from graphql import inbound as phase3, validation
from graphql.client import GraphQLError


class AllocationTests(unittest.TestCase):
    def test_shipping_partial_then_remaining(self):
        """Two partial credits cannot exceed the original gross shipping price."""
        self.assertEqual(validation.shipping_credit_ratio('12', '0', '3', '.01'), .25)
        self.assertEqual(validation.shipping_credit_ratio('12', '3', '9', '.01'), .75)
        with self.assertRaises(GraphQLError):
            validation.shipping_credit_ratio('12', '3', '9.01', '.01')

    def test_shipping_invalid(self):
        """An invalid refund amount or source charge requires operator review."""
        for value in [0, -1, 'NaN', 'Infinity', None, 'invalid']:
            with self.subTest(value=value), self.assertRaises(GraphQLError):
                validation.shipping_credit_ratio(10, 0, value, .01)

    def test_multiple_partial_returns(self):
        """Partial returns reserve the remaining delivered stock, including pending receipts."""
        self.assertEqual(validation.refund_line_quantity(2, 10, 0, 1), 2)
        self.assertEqual(validation.refund_line_quantity(3, 10, 2, 1), 3)
        with self.assertRaises(GraphQLError):
            validation.refund_line_quantity(6, 10, 5, 1)

    def test_fulfillment_mapping(self):
        """Prefer exact fulfillment-line ID rather than a shared product/SKU."""
        mapping = validation.select_return_fulfillments([
            {'id': 'F1', 'status': 'SUCCESS', 'lines': [{'id': 'FL1'}]},
            {'id': 'F2', 'status': 'SUCCESS', 'lines': [{'id': 'FL2'}]},
            {'id': 'F3', 'status': 'CANCELLED', 'lines': [{'id': 'FL3'}]}])
        self.assertEqual(mapping, {'FL1': 'F1', 'FL2': 'F2'})

    def test_conflicting_fulfillment_mapping(self):
        """Ambiguous fulfillment references must not automatically create reverse transfers."""
        with self.assertRaises(GraphQLError):
            validation.select_return_fulfillments([
                {'id': 'F1', 'status': 'SUCCESS', 'lines': [{'id': 'L'}]},
                {'id': 'F2', 'status': 'SUCCESS', 'lines': [{'id': 'L'}]}])

    def test_nonfinite_payment_amount(self):
        """Nonfinite values must not reach native accounting."""
        for amount in ('NaN', 'Infinity', '-Infinity'):
            with self.subTest(amount=amount), self.assertRaises(GraphQLError):
                phase3.payment_amount({'amountSet': {'shopMoney': {'currencyCode': 'USD', 'amount': amount}}}, 'USD')

    def test_rounding_boundary(self):
        """Do not ignore a full cent or one normal unit above eligibility."""
        with self.assertRaises(GraphQLError):
            validation.shipping_credit_ratio('20.00', '19.99', '.02', '.01')
        with self.assertRaises(GraphQLError):
            validation.refund_line_quantity('1', '10', '10', '1')
