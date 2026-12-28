"""Mocked transport and deterministic retry policy regression tests."""
import unittest
from unittest.mock import patch
import requests
from graphql.client import Client, GraphQLError, retry_after_seconds, trace_mutations
from graphql.retry import classify, delay_seconds
from test_graphql_client import response


class RetryPolicyTests(unittest.TestCase):
    def test_fixed_interval(self):
        """Fixed delay remains constant across all attempts."""
        self.assertEqual(delay_seconds(5, 5, 60, 2, 'fixed'), 300)

    def test_exponential_cap(self):
        """Backoff doubles and stops at the configured ceiling."""
        self.assertEqual([delay_seconds(n, 5, 60, 2, 'exponential') for n in range(1, 7)],
                         [300, 600, 1200, 2400, 3600, 3600])

    def test_jitter_and_remote_minimum(self):
        """Jitter is bounded; Shopify's minimum can exceed the local cap."""
        self.assertEqual(delay_seconds(1, 5, 60, 2, 'fixed', True, random_value=.5), 330)
        self.assertEqual(delay_seconds(5, 5, 60, 2, 'exponential', True, 7200, 1), 7200)

    def test_categories(self):
        """Unknown business errors require manual correction."""
        self.assertEqual(classify(GraphQLError('network', 'connectivity')), 'connectivity')
        self.assertEqual(classify(GraphQLError('mapping')), 'manual')
        self.assertEqual(classify(GraphQLError('mapping'), outbound=True), 'uncertain')
        self.assertEqual(classify(ValueError('validation')), 'manual')
        error = type('Contention', (Exception,), {'pgcode': '40001'})()
        self.assertEqual(classify(error), 'contention')

    def test_retry_after(self):
        """Accept numbers and reject nonfinite or invalid server delays."""
        self.assertEqual(retry_after_seconds('120', 2), 120)
        self.assertEqual(retry_after_seconds('inf', 2), 2)
        self.assertEqual(retry_after_seconds('bad', 2), 2)

    @patch('graphql.client.requests.post')
    @patch('graphql.client.time.sleep')
    def test_throttle_no_long_wait(self, sleep, post):
        """Pass long retry-after to the scheduler without blocking the worker."""
        post.return_value = response(429, headers={'Retry-After': '120'})
        with self.assertRaises(GraphQLError) as ctx:
            Client('demo.myshopify.com', 'token').execute('query { shop { id } }')
        self.assertEqual(ctx.exception.retry_category, 'throttle')
        self.assertEqual(ctx.exception.retry_after, 120)
        sleep.assert_not_called()

    @patch('graphql.client.requests.post', side_effect=requests.Timeout)
    def test_mutation_uncertain(self, post):
        """Do not resubmit a mutation that may already have succeeded."""
        with trace_mutations() as trace, self.assertRaises(GraphQLError) as ctx:
            Client('demo.myshopify.com', 'token').execute('mutation { example }', mutation=True)
        self.assertTrue(trace['sent'])
        self.assertEqual(ctx.exception.retry_category, 'uncertain')
        self.assertEqual(post.call_count, 1)

    @patch('graphql.client.requests.post')
    def test_read_trace(self, post):
        """Read-only requests do not mark remote mutations."""
        post.return_value = response(body={'data': {'shop': {'id': '1'}}})
        with trace_mutations() as trace:
            Client('demo.myshopify.com', 'token').execute('query { shop { id } }')
        self.assertFalse(trace['sent'])
